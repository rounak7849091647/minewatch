#!/usr/bin/env python3
"""
Synthetic seed-data generator for the DMG Telangana Web-GIS prototype.

Stdlib only — no dependencies, runs anywhere Python 3.9+ is available.
Emits db/02_seed.sql, which docker-entrypoint-initdb.d applies after the schema.

DETERMINISTIC BY DESIGN. The seed is fixed so that every regeneration produces
byte-identical data. You rehearse a demo against specific leases, specific
anomalies and specific overlaps — those must not move between the dry run and
the TEC session.

All data is SYNTHETIC. District centroids are real; everything hanging off them
(leases, boundaries, production, royalty, leaseholders) is fabricated for
demonstration. Royalty rates are indicative and are not the statutory schedule.
"""

import math
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20260805
rng = random.Random(SEED)

OUT = Path(__file__).resolve().parent.parent / "db" / "02_seed.sql"

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------

# Real approximate district centroids (lat, lon) — Telangana
DISTRICTS = [
    ("Hyderabad",    "HYD", 17.3850, 78.4867),
    ("Rangareddy",   "RGR", 17.2000, 78.3000),
    ("Karimnagar",   "KRM", 18.4386, 79.1288),
    ("Warangal",     "WGL", 17.9689, 79.5941),
    ("Nalgonda",     "NLG", 17.0575, 79.2684),
    ("Khammam",      "KMM", 17.2473, 80.1514),
    ("Adilabad",     "ADB", 19.6640, 78.5320),
    ("Mahbubnagar",  "MBN", 16.7488, 77.9854),
    ("Nizamabad",    "NZB", 18.6725, 78.0941),
    ("Medak",        "MDK", 18.0457, 78.2635),
]

# (name, category, unit, indicative royalty rate)
MINERALS = [
    ("Limestone",        "Major Mineral", "tonne",   80.00),
    ("Coal",             "Major Mineral", "tonne",  400.00),
    ("Manganese Ore",    "Major Mineral", "tonne", 1100.00),
    ("Barytes",          "Major Mineral", "tonne",  400.00),
    ("Dolomite",         "Major Mineral", "tonne",  130.00),
    ("Quartz",           "Minor Mineral", "tonne",  200.00),
    ("Feldspar",         "Minor Mineral", "tonne",  180.00),
    ("Granite (Black)",  "Minor Mineral", "cum",   2400.00),
    ("Granite (Colour)", "Minor Mineral", "cum",   3200.00),
    ("Road Metal",       "Minor Mineral", "cum",     90.00),
    ("Sand",             "Minor Mineral", "cum",     60.00),
    ("Laterite",         "Minor Mineral", "tonne",   65.00),
]

MINE_TYPES = ["Open Cast", "Quarry", "Underground"]
STATUSES = (["Active"] * 74) + (["Inactive"] * 12) + (["Closed"] * 9) + (["Abandoned"] * 5)

FIRM_PREFIX = ["Sri", "Sree", "Deccan", "Godavari", "Kakatiya", "Telangana", "Nagarjuna",
               "Bhadra", "Manjeera", "Krishna", "Singareni", "Warangal", "Osman", "Rachakonda"]
FIRM_MID = ["Minerals", "Granites", "Stone", "Aggregates", "Mining", "Quarries",
            "Rock Products", "Infra", "Earth Movers", "Mineral Resources"]
FIRM_SUFFIX = ["Pvt Ltd", "& Co", "Industries", "Enterprises", "Corporation", "LLP"]

MANDAL_NAMES = ["Chityal", "Bhongir", "Ibrahimpatnam", "Shadnagar", "Kodad", "Sathupalli",
                "Jagtial", "Peddapalli", "Mancherial", "Bhupalpally", "Narsampet", "Devarakonda",
                "Utnoor", "Nirmal", "Bodhan", "Sangareddy", "Zaheerabad", "Wanaparthy"]
VILLAGE_NAMES = ["Rampur", "Lakshmipur", "Venkatapur", "Ganeshpally", "Ellareddy", "Kondapur",
                 "Timmapur", "Mallareddy", "Anantharam", "Cherlapally", "Gundlapally", "Yellandu"]

TODAY = date(2026, 8, 5)

# --------------------------------------------------------------------------
# Geometry helpers (pure stdlib — no shapely)
# --------------------------------------------------------------------------

def m_to_deg(meters, lat):
    """Metres to (dlat, dlon) degrees at a given latitude."""
    dlat = meters / 110574.0
    dlon = meters / (111320.0 * math.cos(math.radians(lat)))
    return dlat, dlon


def make_polygon(clat, clon, radius_m, n_vertices, r, z_base):
    """
    Irregular but simple (non-self-intersecting) polygon around a centroid.

    Vertices sit at evenly spaced angles with BOUNDED jitter. That guarantees
    strictly increasing angles that never wrap past 2*pi, so the ring is always
    star-shaped and therefore simple.

    (Sorting uniform random angles and then forcing a minimum separation looks
    equivalent but is not: pushing the last angle forward can carry it past
    2*pi, wrapping the ring and self-intersecting it. PostGIS then throws
    TopologyException on ST_Intersection — which is exactly the conflict-
    detection call the demo is built around.)
    """
    step = 2 * math.pi / n_vertices
    jitter = step * 0.35
    angles = [i * step + r.uniform(-jitter, jitter) for i in range(n_vertices)]

    pts = []
    for a in angles:
        rad = radius_m * r.uniform(0.72, 1.28)
        dlat, dlon = m_to_deg(rad, clat)
        lat = clat + dlat * math.sin(a)
        lon = clon + dlon * math.cos(a)
        z = z_base + r.uniform(-12, 12)
        pts.append((lon, lat, z))
    pts.append(pts[0])  # close the ring
    return pts


def polygon_area_ha(pts, clat):
    """Shoelace area in hectares, via a local planar approximation."""
    mlat = 110574.0
    mlon = 111320.0 * math.cos(math.radians(clat))
    acc = 0.0
    for i in range(len(pts) - 1):
        x1, y1 = pts[i][0] * mlon, pts[i][1] * mlat
        x2, y2 = pts[i + 1][0] * mlon, pts[i + 1][1] * mlat
        acc += x1 * y2 - x2 * y1
    return abs(acc) / 2.0 / 10000.0


def wkt_polygon_z(pts):
    body = ", ".join(f"{x:.7f} {y:.7f} {z:.2f}" for x, y, z in pts)
    return f"POLYGON Z (({body}))"


def wkt_multipoint_z(pts):
    body = ", ".join(f"({x:.7f} {y:.7f} {z:.2f})" for x, y, z in pts)
    return f"MULTIPOINT Z ({body})"


def geom(wkt):
    return f"ST_SetSRID(ST_GeomFromText('{wkt}'), 4326)"


def q(s):
    """Quote a SQL string literal."""
    return "'" + str(s).replace("'", "''") + "'"


# --------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------

N_LEASES = 220
OVERLAP_PAIRS = 6          # planted lease-on-lease conflicts
ANOMALY_LEASES = 9         # planted production anomalies
VERSIONED_LEASES = 15      # leases with a superseded boundary version

out = []
w = out.append

w("-- =====================================================================")
w("-- SYNTHETIC seed data — DMG Telangana Web-GIS prototype")
w(f"-- Generated deterministically with seed {SEED}. Do not hand-edit.")
w("-- Regenerate with: python3 data/generate_seed.py")
w("-- =====================================================================")
w("")
w("SET client_min_messages TO WARNING;")
w("")

# --- districts -------------------------------------------------------------
w("-- districts")
for i, (name, code, lat, lon) in enumerate(DISTRICTS, start=1):
    w(f"INSERT INTO lease_master.district (id, name, code, centroid) VALUES "
      f"({i}, {q(name)}, {q(code)}, {geom(f'POINT({lon:.6f} {lat:.6f})')});")
w("SELECT setval('lease_master.district_id_seq', "
  f"{len(DISTRICTS)});")
w("")

# --- mandals / villages ----------------------------------------------------
w("-- mandals")
mandal_id = 0
mandals_by_district = {}
for d_id in range(1, len(DISTRICTS) + 1):
    mandals_by_district[d_id] = []
    for name in rng.sample(MANDAL_NAMES, 3):
        mandal_id += 1
        mandals_by_district[d_id].append(mandal_id)
        w(f"INSERT INTO lease_master.mandal (id, district_id, name) VALUES "
          f"({mandal_id}, {d_id}, {q(name)});")
w(f"SELECT setval('lease_master.mandal_id_seq', {mandal_id});")
w("")

w("-- villages")
village_id = 0
villages_by_mandal = {}
for m_id in range(1, mandal_id + 1):
    villages_by_mandal[m_id] = []
    for name in rng.sample(VILLAGE_NAMES, 3):
        village_id += 1
        villages_by_mandal[m_id].append(village_id)
        w(f"INSERT INTO lease_master.village (id, mandal_id, name) VALUES "
          f"({village_id}, {m_id}, {q(name)});")
w(f"SELECT setval('lease_master.village_id_seq', {village_id});")
w("")

# --- minerals --------------------------------------------------------------
w("-- minerals (SYNTHETIC royalty rates — not the statutory schedule)")
for i, (name, cat, unit, rate) in enumerate(MINERALS, start=1):
    w(f"INSERT INTO lease_master.mineral (id, name, category, unit, royalty_rate) VALUES "
      f"({i}, {q(name)}, {q(cat)}, {q(unit)}, {rate});")
w(f"SELECT setval('lease_master.mineral_id_seq', {len(MINERALS)});")
w("")

# --- leaseholders ----------------------------------------------------------
w("-- leaseholders")
N_HOLDERS = 140
holder_names = set()
while len(holder_names) < N_HOLDERS:
    holder_names.add(f"{rng.choice(FIRM_PREFIX)} {rng.choice(FIRM_MID)} {rng.choice(FIRM_SUFFIX)}")
holder_names = sorted(holder_names)
for i, name in enumerate(holder_names, start=1):
    phone = f"9{rng.randint(100000000, 999999999)}"
    email = f"contact{i}@example.in"
    w(f"INSERT INTO lease_master.leaseholder (id, name, contact_person, phone, email) VALUES "
      f"({i}, {q(name)}, {q('Authorised Signatory')}, {q(phone)}, {q(email)});")
w(f"SELECT setval('lease_master.leaseholder_id_seq', {N_HOLDERS});")
w("")

# --- leases + boundaries ---------------------------------------------------
leases = []
for lid in range(1, N_LEASES + 1):
    d_idx = rng.randrange(len(DISTRICTS))
    dname, dcode, dlat, dlon = DISTRICTS[d_idx]
    d_id = d_idx + 1

    # scatter within ~35 km of the district centroid
    off_lat, off_lon = m_to_deg(rng.uniform(-35000, 35000), dlat)
    clat = dlat + off_lat * rng.uniform(-1, 1)
    clon = dlon + off_lon * rng.uniform(-1, 1)

    m_idx = rng.randrange(len(MINERALS))
    mineral = MINERALS[m_idx]
    mine_type = rng.choice(MINE_TYPES) if mineral[0] != "Coal" else rng.choice(["Open Cast", "Underground"])
    status = rng.choice(STATUSES)

    grant = TODAY - timedelta(days=rng.randint(400, 4200))
    expiry = grant + timedelta(days=rng.choice([1826, 3652, 7305]))  # 5/10/20 yr

    m_id = rng.choice(mandals_by_district[d_id])
    v_id = rng.choice(villages_by_mandal[m_id])

    leases.append({
        "id": lid,
        "system_id": f"TG-DMG-{lid:06d}",
        "lease_no": f"{dcode}/{mineral[0][:3].upper()}/{2000 + (lid % 26)}/{lid:04d}",
        "mine_name": f"{rng.choice(FIRM_PREFIX)} {mineral[0].split(' ')[0]} Mine {lid}",
        "mineral_id": m_idx + 1,
        "mineral": mineral,
        "holder_id": rng.randint(1, N_HOLDERS),
        "district_id": d_id,
        "mandal_id": m_id,
        "village_id": v_id,
        "mine_type": mine_type,
        "grant": grant,
        "expiry": expiry,
        "status": status,
        "clat": clat,
        "clon": clon,
        "radius": rng.uniform(220, 900),
    })

# Plant deliberate lease-on-lease overlaps for the conflict-detection demo.
# Move the partner's centroid to ~45% of the radius so intersection is certain.
overlap_ids = []
candidates = rng.sample(range(0, N_LEASES - 1, 2), OVERLAP_PAIRS)
for a_idx in candidates:
    a, b = leases[a_idx], leases[a_idx + 1]
    dlat, dlon = m_to_deg(a["radius"] * 0.45, a["clat"])
    b["clat"] = a["clat"] + dlat
    b["clon"] = a["clon"] + dlon * 0.4
    b["radius"] = a["radius"] * rng.uniform(0.8, 1.1)
    b["district_id"] = a["district_id"]
    overlap_ids.append((a["id"], b["id"]))

w("-- leases")
for L in leases:
    pts = make_polygon(L["clat"], L["clon"], L["radius"], rng.randint(6, 11), rng, rng.uniform(180, 620))
    L["pts"] = pts
    L["area_ha"] = round(polygon_area_ha(pts, L["clat"]), 2)
    # approved annual capacity, loosely proportional to area
    per_ha = 900 if L["mineral"][2] == "tonne" else 320
    L["capacity"] = round(L["area_ha"] * per_ha * rng.uniform(0.75, 1.35), 2)

    w(f"INSERT INTO lease_master.lease "
      f"(id, system_id, lease_no, mine_name, mineral_id, leaseholder_id, district_id, "
      f"mandal_id, village_id, mine_type, area_ha, approved_capacity, grant_date, expiry_date, status) "
      f"VALUES ({L['id']}, {q(L['system_id'])}, {q(L['lease_no'])}, {q(L['mine_name'])}, "
      f"{L['mineral_id']}, {L['holder_id']}, {L['district_id']}, {L['mandal_id']}, {L['village_id']}, "
      f"{q(L['mine_type'])}, {L['area_ha']}, {L['capacity']}, "
      f"{q(L['grant'])}, {q(L['expiry'])}, {q(L['status'])});")
w(f"SELECT setval('lease_master.lease_id_seq', {N_LEASES});")
w("")

# --- boundaries (with version history on a subset) -------------------------
w("-- lease boundaries (versioned, non-destructive)")
versioned = set(rng.sample([L["id"] for L in leases], VERSIONED_LEASES))
bid = 0
for L in leases:
    if L["id"] in versioned:
        # v1: superseded — a slightly different survey, retained forever
        bid += 1
        old_pts = make_polygon(L["clat"], L["clon"], L["radius"] * 1.07,
                               len(L["pts"]) - 1, rng, 300)
        w(f"INSERT INTO spatial.lease_boundary "
          f"(id, lease_id, geom, version, is_current, source, survey_date, accuracy_m, quality, valid_from, valid_to) "
          f"VALUES ({bid}, {L['id']}, {geom(wkt_polygon_z(old_pts))}, 1, false, "
          f"{q('digitised')}, {q(L['grant'] + timedelta(days=30))}, 2.50, {q('Medium')}, "
          f"{q(L['grant'])}, {q(TODAY - timedelta(days=rng.randint(60, 400)))});")
        version = 2
    else:
        version = 1

    bid += 1
    src = rng.choice(["DGPS", "ETS", "departmental"])
    qual = "High" if src in ("DGPS", "ETS") else rng.choice(["Medium", "Low"])
    acc = round(rng.uniform(0.15, 0.9), 2) if src == "DGPS" else round(rng.uniform(0.5, 3.5), 2)
    w(f"INSERT INTO spatial.lease_boundary "
      f"(id, lease_id, geom, version, is_current, source, survey_date, accuracy_m, quality, valid_from) "
      f"VALUES ({bid}, {L['id']}, {geom(wkt_polygon_z(L['pts']))}, {version}, true, "
      f"{q(src)}, {q(L['grant'] + timedelta(days=rng.randint(20, 300)))}, {acc}, {q(qual)}, "
      f"{q(L['grant'])});")
w(f"SELECT setval('spatial.lease_boundary_id_seq', {bid});")
w("")

# --- DGPS surveys ----------------------------------------------------------
w("-- DGPS survey point sets")
sid = 0
for L in leases:
    if rng.random() < 0.45:
        sid += 1
        pts = [(x, y, z) for x, y, z in L["pts"][:-1]]
        w(f"INSERT INTO spatial.dgps_survey (id, lease_id, surveyed_on, geom, accuracy_m, surveyor) "
          f"VALUES ({sid}, {L['id']}, {q(TODAY - timedelta(days=rng.randint(30, 900)))}, "
          f"{geom(wkt_multipoint_z(pts))}, {round(rng.uniform(0.05, 0.4), 3)}, "
          f"{q('Dept. Survey Wing')});")
w(f"SELECT setval('spatial.dgps_survey_id_seq', {max(sid, 1)});")
w("")

# --- reference layers ------------------------------------------------------
# Deliberately seat some of these on top of leases so buffer / proximity /
# encroachment analysis has something real to find during the demo.
w("-- reference layers (forest, eco-sensitive, water bodies)")
rid = 0
forest_hosts = rng.sample(leases, 10)
for i, L in enumerate(forest_hosts):
    rid += 1
    dlat, dlon = m_to_deg(L["radius"] * 0.8, L["clat"])
    pts = make_polygon(L["clat"] + dlat, L["clon"] + dlon * 0.5,
                       L["radius"] * 2.4, 9, rng, 300)
    body = ", ".join(f"{x:.7f} {y:.7f}" for x, y, _ in pts)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('forest')}, {q(f'Reserved Forest Block {i + 1}')}, "
      f"{geom(f'POLYGON(({body}))')}, {q('Forest Dept (synthetic)')}, false);")

eco_hosts = rng.sample(leases, 6)
for i, L in enumerate(eco_hosts):
    rid += 1
    dlat, dlon = m_to_deg(L["radius"] * 1.1, L["clat"])
    pts = make_polygon(L["clat"] - dlat, L["clon"], L["radius"] * 2.0, 8, rng, 300)
    body = ", ".join(f"{x:.7f} {y:.7f}" for x, y, _ in pts)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('eco_sensitive')}, {q(f'Eco-Sensitive Zone {i + 1}')}, "
      f"{geom(f'POLYGON(({body}))')}, {q('MoEFCC (synthetic)')}, true);")

water_hosts = rng.sample(leases, 8)
for i, L in enumerate(water_hosts):
    rid += 1
    dlat, dlon = m_to_deg(L["radius"] * 1.4, L["clat"])
    pts = make_polygon(L["clat"], L["clon"] + dlon, L["radius"] * 1.3, 7, rng, 300)
    body = ", ".join(f"{x:.7f} {y:.7f}" for x, y, _ in pts)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('water_body')}, {q(f'Tank / Water Body {i + 1}')}, "
      f"{geom(f'POLYGON(({body}))')}, {q('Irrigation Dept (synthetic)')}, false);")
w(f"SELECT setval('spatial.reference_layer_id_seq', {rid});")
w("")

# --- production (24 months) with planted anomalies -------------------------
w("-- production: 24 monthly periods per active lease, with planted anomalies")
anomaly_leases = set(rng.sample([L["id"] for L in leases if L["status"] == "Active"],
                                ANOMALY_LEASES))
anomaly_notes = []
pid = 0
for L in leases:
    if L["status"] in ("Closed", "Abandoned"):
        continue
    monthly_base = L["capacity"] / 12.0
    anomaly_month = rng.randint(14, 22) if L["id"] in anomaly_leases else None

    for m in range(24):
        start = date(2024, 9, 1) + timedelta(days=0)
        # walk month by month
        y = 2024 + (8 + m) // 12
        mo = ((8 + m) % 12) + 1
        start = date(y, mo, 1)
        nxt = date(y + (mo // 12), (mo % 12) + 1, 1)
        end = nxt - timedelta(days=1)
        if start > TODAY:
            continue

        seasonal = 1.0 + 0.18 * math.sin((m / 12.0) * 2 * math.pi)   # monsoon dip
        qty = monthly_base * seasonal * rng.uniform(0.72, 1.18)
        if L["status"] == "Inactive":
            qty *= rng.uniform(0.05, 0.25)

        if anomaly_month is not None and m == anomaly_month:
            factor = rng.uniform(3.1, 4.6)
            qty *= factor
            anomaly_notes.append((L["id"], L["lease_no"], start.isoformat(), round(factor, 2)))

        pid += 1
        w(f"INSERT INTO operations.production_period "
          f"(id, lease_id, period_start, period_end, quantity, unit, entry_mode) VALUES "
          f"({pid}, {L['id']}, {q(start)}, {q(end)}, {round(qty, 2)}, "
          f"{q(L['mineral'][2])}, {q(rng.choice(['form', 'bulk_upload', 'api']))});")
w(f"SELECT setval('operations.production_period_id_seq', {pid});")
w("")

# --- royalty demands + payments -------------------------------------------
w("-- quarterly royalty demands with partial/absent payments (outstanding aging)")
w("""
INSERT INTO revenue.royalty_demand
    (lease_id, period_start, period_end, quantity, rate_applied,
     royalty_amount, dmf_amount, nmet_amount, total_due, due_date)
SELECT
    p.lease_id,
    date_trunc('quarter', p.period_start)::date,
    (date_trunc('quarter', p.period_start) + interval '3 months - 1 day')::date,
    SUM(p.quantity),
    m.royalty_rate,
    ROUND(SUM(p.quantity) * m.royalty_rate, 2),
    ROUND(SUM(p.quantity) * m.royalty_rate * 0.30, 2),
    ROUND(SUM(p.quantity) * m.royalty_rate * 0.02, 2),
    ROUND(SUM(p.quantity) * m.royalty_rate * 1.32, 2),
    (date_trunc('quarter', p.period_start) + interval '4 months')::date
FROM operations.production_period p
JOIN lease_master.lease l   ON l.id = p.lease_id
JOIN lease_master.mineral m ON m.id = l.mineral_id
GROUP BY p.lease_id, date_trunc('quarter', p.period_start), m.royalty_rate;
""")

# ~68% paid in full, ~16% partial, ~16% unpaid — deterministic via md5 bucketing
w("""
-- Deterministic payment allocation: hash-bucketed so reruns are identical.
INSERT INTO revenue.payment (demand_id, paid_amount, paid_on, txn_ref)
SELECT
    d.id,
    CASE WHEN bucket < 68 THEN d.total_due
         ELSE ROUND(d.total_due * 0.45, 2) END,
    d.due_date - ((bucket % 25))::int,
    'TXN-' || LPAD(d.id::text, 8, '0')
FROM (
    SELECT d.*, (('x' || substr(md5(d.id::text), 1, 8))::bit(32)::bigint % 100) AS bucket
    FROM revenue.royalty_demand d
) d
WHERE bucket < 84;   -- the remaining 16% have no payment row at all
""")
w("")

# --- penalties -------------------------------------------------------------
w("-- penalties on a subset")
w("""
INSERT INTO revenue.penalty (lease_id, reason, amount, levied_on, paid)
SELECT l.id,
       CASE (l.id % 3)
         WHEN 0 THEN 'Production in excess of approved capacity'
         WHEN 1 THEN 'Delayed submission of monthly return'
         ELSE 'Boundary deviation observed during inspection' END,
       ROUND((25000 + (l.id % 17) * 4500)::numeric, 2),
       DATE '2026-03-15' - ((l.id % 90))::int,
       (l.id % 4 = 0)
FROM lease_master.lease l
WHERE l.id % 9 = 0;
""")
w("")

# --- documents -------------------------------------------------------------
w("-- document metadata (binaries would live in MinIO)")
w("""
INSERT INTO documents.document (lease_id, category, title, object_key, version, status)
SELECT l.id, c.category,
       c.category || ' — ' || l.lease_no,
       'leases/' || l.system_id || '/' || lower(replace(c.category, ' ', '_')) || '_v1.pdf',
       1, 'approved'
FROM lease_master.lease l
CROSS JOIN (VALUES
    ('Lease Deed'), ('Mine Plan'), ('Environmental Clearance'),
    ('DGPS Survey Report'), ('Inspection Report')
) AS c(category)
WHERE l.id % 2 = 0;
""")
w("")

# --- governance ------------------------------------------------------------
w("-- roles and demo users (RBAC demonstration — three distinct views)")
ROLES = [
    ("view_only",       "Read-only access to portal and dashboards"),
    ("data_entry",      "Production and dispatch data entry"),
    ("approver",        "Approves documents and spatial updates"),
    ("field_officer",   "Field inspection, jurisdiction-scoped"),
    ("district_officer","District-level oversight and approvals"),
    ("executive",       "State-wide dashboards and MIS"),
    ("administrator",   "User, role and layer administration"),
    ("audit_officer",   "Audit log review and export"),
]
for i, (name, desc) in enumerate(ROLES, start=1):
    w(f"INSERT INTO governance.app_role (id, name, description) VALUES ({i}, {q(name)}, {q(desc)});")
w(f"SELECT setval('governance.app_role_id_seq', {len(ROLES)});")

DEMO_USERS = [
    ("field.officer",    "K. Ramesh (Field Officer)",     4, 5),
    ("district.officer", "S. Anitha (District Officer)",  5, 5),
    ("executive",        "Dr. P. Venkat (Director)",      6, None),
    ("admin",            "System Administrator",          7, None),
    ("auditor",          "Audit Officer",                 8, None),
]
for i, (u, fn, r, d) in enumerate(DEMO_USERS, start=1):
    dv = "NULL" if d is None else str(d)
    w(f"INSERT INTO governance.app_user (id, username, full_name, role_id, district_id) "
      f"VALUES ({i}, {q(u)}, {q(fn)}, {r}, {dv});")
w(f"SELECT setval('governance.app_user_id_seq', {len(DEMO_USERS)});")
w("")

w("ANALYZE;")
w("")

# --- demo cheat sheet, embedded in the SQL as comments ---------------------
w("-- =====================================================================")
w("-- DEMO CHEAT SHEET (deterministic — these will not move between runs)")
w("-- =====================================================================")
w("-- Planted lease-on-lease overlaps (conflict detection):")
for a, b in overlap_ids:
    w(f"--   lease {a} <-> lease {b}")
w("-- Planted production anomalies (lease_id, lease_no, month, spike factor):")
for lid, lno, mth, f in sorted(anomaly_notes):
    w(f"--   {lid:>4}  {lno:<28} {mth}  x{f}")
w("-- Verify overlaps:  SELECT * FROM spatial.v_lease_overlap ORDER BY overlap_ha DESC;")
w("-- Verify conflicts: SELECT * FROM spatial.v_protected_conflict WHERE intersects;")
w("-- Verify dues:      SELECT * FROM revenue.v_outstanding ORDER BY outstanding DESC LIMIT 20;")

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(out) + "\n")

print(f"wrote {OUT}")
print(f"  leases                : {N_LEASES}")
print(f"  boundaries            : {bid} ({VERSIONED_LEASES} with version history)")
print(f"  reference layers      : {rid}")
print(f"  production periods    : {pid}")
print(f"  DGPS surveys          : {sid}")
print(f"  planted overlaps      : {len(overlap_ids)} -> {overlap_ids}")
print(f"  planted anomalies     : {len(anomaly_notes)}")
for lid, lno, mth, f in sorted(anomaly_notes):
    print(f"      lease {lid:>4}  {lno:<28} {mth}  x{f}")
