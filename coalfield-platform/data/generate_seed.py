#!/usr/bin/env python3
"""
Synthetic seed-data generator for the CoalWatch coalfield monitoring prototype.

Stdlib only — no dependencies, runs anywhere Python 3.9+ is available.
Emits db/02_seed.sql, which docker-entrypoint-initdb.d applies after the schema.

DETERMINISTIC BY DESIGN. The seed is fixed so that every regeneration produces
identical data. You rehearse a demo against specific mines, specific anomalies
and specific overlaps — those must not move between the dry run and the room.

Written with encoding="utf-8" explicitly. Path.write_text() defaults to the
platform locale encoding, which on Windows is cp1252 — the em-dashes in this
file then land in the SQL as invalid UTF-8 and PostgreSQL aborts the whole
seed with "invalid byte sequence for encoding UTF8". Do not remove the kwarg.

All data is SYNTHETIC. District centroids are real Telangana coordinates and
the geology is plausible for the Godavari Valley; every mine, company,
boundary, production figure, grade and rupee is fabricated. Grade prices are
indicative and are not a notified price schedule.
"""

import math
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20260806
rng = random.Random(SEED)

OUT = Path(__file__).resolve().parent.parent / "db" / "02_seed.sql"

TODAY = date(2026, 8, 6)

# --------------------------------------------------------------------------
# Reference data
# --------------------------------------------------------------------------

# Real approximate district centroids across the three states. The mining
# geography is real; everything hanging off it is fabricated.
STATES = [
    ("Telangana",      "TG", "Department of Mines & Geology, Telangana",       17.95, 79.20),
    ("Odisha",         "OD", "Directorate of Mines, Odisha",                   20.55, 84.80),
    ("Andhra Pradesh", "AP", "Department of Mines & Geology, Andhra Pradesh",  15.35, 79.10),
]

# (district, code, state index 1-based, lat, lon)
DISTRICTS = [
    # --- Telangana: Godavari valley coal, plus limestone and dimension stone
    ("Bhadradri Kothagudem",   "TG-KGM", 1, 17.5487, 80.6186),
    ("Khammam",                "TG-KMM", 1, 17.2473, 80.1514),
    ("Peddapalli",             "TG-PDL", 1, 18.6139, 79.3803),
    ("Mancherial",             "TG-MNC", 1, 18.8700, 79.4400),
    ("Komaram Bheem Asifabad", "TG-KBA", 1, 19.3594, 79.2836),
    ("Jayashankar Bhupalpally","TG-JSB", 1, 18.4386, 79.8500),
    ("Adilabad",               "TG-ADB", 1, 19.6640, 78.5320),
    ("Nalgonda",               "TG-NLG", 1, 17.0575, 79.2684),
    ("Rangareddy",             "TG-RGR", 1, 17.2000, 78.3000),
    # --- Odisha: the richest mineral state in the country
    ("Angul",                  "OD-ANG", 2, 20.8400, 85.1000),   # Talcher coal
    ("Jharsuguda",             "OD-JSG", 2, 21.8600, 84.0300),   # Ib Valley coal
    ("Sundargarh",             "OD-SUN", 2, 22.1200, 84.0300),
    ("Keonjhar",               "OD-KEO", 2, 21.6300, 85.5800),   # Joda-Barbil iron
    ("Koraput",                "OD-KOR", 2, 18.8100, 82.7100),   # Panchpatmali bauxite
    ("Jajpur",                 "OD-JAJ", 2, 20.8500, 86.3300),   # Sukinda chromite
    ("Sambalpur",              "OD-SAM", 2, 21.4700, 83.9700),
    # --- Andhra Pradesh: barytes, cement-grade limestone, quartz
    ("YSR Kadapa",             "AP-KDP", 3, 14.4670, 78.8240),   # Mangampet barytes
    ("Kurnool",                "AP-KNL", 3, 15.8281, 78.0373),
    ("Ananthapuramu",          "AP-ATP", 3, 14.6819, 77.6006),
    ("Prakasam",               "AP-PKM", 3, 15.3485, 79.5600),
    ("SPS Nellore",            "AP-NLR", 3, 14.4426, 79.9865),
    ("Guntur",                 "AP-GNT", 3, 16.3067, 80.4365),
]

# Minerals, each carrying the constants the analytics used to hard-code for
# coal: density, how its grade is measured, how royalty is charged, and the
# stripping ratio at which opencast working stops paying.
#
# (name, category, unit, density, quality_label, quality_unit,
#  royalty_basis, royalty_pct, royalty_rate, cess_per_unit,
#  rec_oc, rec_ug, min_workable_m, sr_viable, sr_marginal)
MINERALS = [
    ("Coal",              "Major Mineral", "tonne", 1.35, "GCV",   "kcal/kg",
     "ad_valorem", 14.0, None, 400.0, 0.90, 0.45, 1.5, 12.0, 18.0),
    ("Iron Ore",          "Major Mineral", "tonne", 2.90, "Fe",    "%",
     "ad_valorem", 15.0, None, 0.0,   0.92, 0.55, 3.0,  4.0,  6.5),
    ("Bauxite",           "Major Mineral", "tonne", 2.40, "Al2O3", "%",
     "ad_valorem", 12.5, None, 0.0,   0.90, 0.50, 2.5,  2.5,  4.5),
    ("Chromite",          "Major Mineral", "tonne", 3.20, "Cr2O3", "%",
     "ad_valorem", 15.0, None, 0.0,   0.88, 0.50, 2.0,  5.0,  8.0),
    ("Manganese Ore",     "Major Mineral", "tonne", 3.00, "Mn",    "%",
     "ad_valorem",  5.0, None, 0.0,   0.88, 0.50, 2.0,  5.5,  8.5),
    ("Barytes",           "Major Mineral", "tonne", 4.20, "SG",    "",
     "ad_valorem",  6.5, None, 0.0,   0.90, 0.50, 2.0,  3.5,  6.0),
    ("Limestone",         "Major Mineral", "tonne", 2.60, "CaO",   "%",
     "per_unit",   None, 80.0, 0.0,   0.93, 0.50, 3.0,  1.8,  3.5),
    ("Dolomite",          "Major Mineral", "tonne", 2.80, "MgO",   "%",
     "per_unit",   None, 90.0, 0.0,   0.92, 0.50, 3.0,  2.0,  3.8),
    ("Quartz",            "Minor Mineral", "tonne", 2.65, "SiO2",  "%",
     "per_unit",   None, 200.0, 0.0,  0.90, 0.45, 1.5,  2.2,  4.0),
    ("Laterite",          "Minor Mineral", "tonne", 2.00, "Fe",    "%",
     "per_unit",   None, 65.0, 0.0,   0.92, 0.45, 1.5,  1.5,  3.0),
]

# Grade bands per mineral. Coal's are the real G-series by calorific value;
# the ore bands follow the way those ores are genuinely traded (Fe%, Al2O3%,
# Cr2O3%, specific gravity). Prices are SYNTHETIC throughout.
# mineral name -> [(code, quality_min, quality_max, basic_price)]
GRADE_BANDS = {
    "Coal": [
        ("G8",  4901, 5200, 2350.0), ("G9",  4601, 4900, 2050.0),
        ("G10", 4301, 4600, 1800.0), ("G11", 4001, 4300, 1560.0),
        ("G12", 3701, 4000, 1340.0), ("G13", 3401, 3700, 1150.0),
        ("G14", 3101, 3400,  980.0),
    ],
    "Iron Ore": [
        ("Fe-65+",   65.0, 72.0, 6400.0), ("Fe-62",    62.0, 65.0, 5200.0),
        ("Fe-58",    58.0, 62.0, 3900.0), ("Fe-55",    55.0, 58.0, 2700.0),
    ],
    "Bauxite": [
        ("Al-50+", 50.0, 60.0, 2100.0), ("Al-45",  45.0, 50.0, 1650.0),
        ("Al-40",  40.0, 45.0, 1180.0),
    ],
    "Chromite": [
        ("Cr-52+", 52.0, 60.0, 14500.0), ("Cr-46", 46.0, 52.0, 11200.0),
        ("Cr-40",  40.0, 46.0,  7800.0),
    ],
    "Manganese Ore": [
        ("Mn-46+", 46.0, 56.0, 9200.0), ("Mn-40", 40.0, 46.0, 6800.0),
        ("Mn-35",  35.0, 40.0, 4500.0),
    ],
    "Barytes": [
        ("SG-4.2+", 4.20, 4.50, 4300.0), ("SG-4.0", 4.00, 4.20, 3400.0),
        ("SG-3.9",  3.85, 4.00, 2500.0),
    ],
    "Limestone": [
        ("CaO-45+", 45.0, 55.0, 620.0), ("CaO-42", 42.0, 45.0, 480.0),
        ("CaO-38",  38.0, 42.0, 340.0),
    ],
    "Dolomite": [
        ("MgO-19+", 19.0, 22.0, 700.0), ("MgO-17", 17.0, 19.0, 540.0),
    ],
    "Quartz": [
        ("SiO2-99+", 99.0, 100.0, 1400.0), ("SiO2-97", 97.0, 99.0, 900.0),
    ],
    "Laterite": [
        ("Lat-A", 30.0, 45.0, 320.0), ("Lat-B", 20.0, 30.0, 210.0),
    ],
}

# Mining fields: where each mineral is actually worked. state index, mineral,
# the districts it spans, and the operational areas within it.
# (field name, basin, field_type, state idx, mineral, [district codes], [(area, code)])
FIELDS = [
    ("Godavari Valley Coalfield", "Pranhita-Godavari Basin", "Coalfield", 1, "Coal",
     ["TG-KGM", "TG-KMM", "TG-PDL", "TG-MNC", "TG-KBA", "TG-JSB", "TG-ADB"],
     [("Kothagudem", "KTG"), ("Yellandu", "YLD"), ("Manuguru", "MNG"),
      ("Bhupalpally", "BPL"), ("Ramagundam", "RGD"), ("Mandamarri", "MDM"),
      ("Bellampalli", "BPM"), ("Srirampur", "SRP")]),
    ("Nalgonda Limestone Belt", "Cuddapah Basin", "Limestone Belt", 1, "Limestone",
     ["TG-NLG", "TG-RGR"], [("Nalgonda West", "NLW"), ("Chityal", "CHT")]),
    ("Talcher Coalfield", "Mahanadi Basin", "Coalfield", 2, "Coal",
     ["OD-ANG", "OD-SAM"],
     [("Talcher North", "TLN"), ("Talcher South", "TLS"), ("Bharatpur", "BHP")]),
    ("Ib Valley Coalfield", "Mahanadi Basin", "Coalfield", 2, "Coal",
     ["OD-JSG", "OD-SUN"], [("Lakhanpur", "LKP"), ("Basundhara", "BSD")]),
    ("Joda-Barbil Iron Ore Belt", "Iron Ore Group", "Iron Ore Belt", 2, "Iron Ore",
     ["OD-KEO", "OD-SUN"], [("Joda East", "JDE"), ("Barbil", "BRB"), ("Koira", "KOI")]),
    ("Panchpatmali Bauxite Plateau", "Eastern Ghats", "Bauxite Plateau", 2, "Bauxite",
     ["OD-KOR"], [("Panchpatmali", "PCP")]),
    ("Sukinda Chromite Valley", "Sukinda Ultramafic Belt", "Chromite Belt", 2, "Chromite",
     ["OD-JAJ"], [("Sukinda", "SKD")]),
    ("Bonai Manganese Belt", "Iron Ore Group", "Manganese Belt", 2, "Manganese Ore",
     ["OD-SUN"], [("Bonai", "BON")]),
    ("Mangampet Barytes Deposit", "Cuddapah Basin", "Barytes Deposit", 3, "Barytes",
     ["AP-KDP"], [("Mangampet", "MGP")]),
    ("Kadapa-Kurnool Cement Belt", "Cuddapah Basin", "Limestone Belt", 3, "Limestone",
     ["AP-KDP", "AP-KNL", "AP-ATP"],
     [("Yerraguntla", "YRG"), ("Bethamcherla", "BTC"), ("Tadipatri", "TDP")]),
    ("Nellore Quartz Belt", "Nellore Schist Belt", "Quartz Belt", 3, "Quartz",
     ["AP-NLR", "AP-PKM"], [("Rapur", "RPR"), ("Podili", "PDL")]),
    ("Prakasam Dolomite Belt", "Cuddapah Basin", "Dolomite Belt", 3, "Dolomite",
     ["AP-PKM", "AP-GNT"], [("Marripudi", "MRP")]),
    ("Guntur Laterite Belt", "Coastal Plain", "Laterite Belt", 3, "Laterite",
     ["AP-GNT", "AP-NLR"], [("Bapatla", "BPT")]),
]

# DMF and NMET ride on royalty for every major mineral; the rate that royalty
# itself is charged at now comes from the mineral row, not from here.
DMF_PCT = 30.00
NMET_PCT = 2.00

# Invented operators. Deliberately not real companies.
COMPANIES = [
    ("Godavari Coalfields Corporation Ltd", "PSU"),
    ("Deccan Collieries Ltd",               "PSU"),
    ("Pranhita Coal & Energy Pvt Ltd",      "Private"),
    ("Kakatiya Mining Resources Ltd",       "Private"),
    ("Manjeera Carbon Pvt Ltd",             "Private"),
    ("Bhadra Power & Minerals Ltd",         "Captive"),
    ("Nagarjuna Thermal Resources Ltd",     "Captive"),
    ("Satavahana Coal Ventures LLP",        "JV"),
    ("Warangal Energy Minerals Pvt Ltd",    "Private"),
    ("Adilabad Coal Development Corp",      "PSU"),
    ("Godavari-Pranhita Mining JV",         "JV"),
    ("Telangana Carbon Industries Ltd",     "Private"),
]

SEAM_NAMES = ["King", "Queen", "Salarjung", "Ross", "Bhamini", "Balarama",
              "Top Seam", "Bottom Seam", "Seam-I", "Seam-II", "Seam-III", "Lower King"]

MANDAL_NAMES = ["Yellandu", "Kothagudem", "Manuguru", "Chennur", "Jaipur", "Bellampalli",
                "Mandamarri", "Kaghaznagar", "Srirampur", "Ramagundam", "Godavarikhani",
                "Bhupalpally", "Regonda", "Tandur", "Luxettipet", "Asifabad", "Sathupalli",
                "Palvancha"]
VILLAGE_NAMES = ["Rampur", "Laxmidevipally", "Venkatapur", "Ganeshpally", "Indaram",
                 "Kondapur", "Timmapur", "Malkapur", "Anantharam", "Cherlapally",
                 "Gundlapally", "Medipalli", "Shanthinagar", "Nagaram", "Peddampet"]

MINE_STATUSES = (["Producing"] * 66) + (["Developing"] * 12) + (["Suspended"] * 10) \
                + (["Closed"] * 8) + (["Abandoned"] * 4)

OC_METHODS = ["Shovel-Dumper", "Dragline + Shovel-Dumper", "Surface Miner"]
UG_METHODS = ["Bord & Pillar", "Longwall", "Blasting Gallery", "Continuous Miner"]

DESPATCH_MODES = ["Rail", "Road", "MGR", "Conveyor", "Ropeway"]
CONSUMERS = ["Power", "Cement", "Sponge Iron", "Washery", "Trader", "Captive"]
DESTINATIONS = ["Ramagundam TPS", "Paloncha TPS", "Bhadradri TPS", "Kakatiya TPS",
                "Cement Works, Tandur", "Sponge Iron Unit, Warangal",
                "Central Washery", "Rail Siding, Manuguru"]
LABS = ["CIMFR Regional Lab", "State Fuel Testing Lab", "Accredited Third-Party Lab"]

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"]

# --------------------------------------------------------------------------
# Volume knobs
# --------------------------------------------------------------------------

N_MINES = 140          # three states now, not one
VERSIONED_MINES = 12        # mines carrying a superseded boundary version
OVERLAP_PAIRS = 5           # planted mine-on-mine boundary conflicts
STRIPPING_ANOMALIES = 7     # planted stripping-ratio collapses
GRADE_SLIPPAGE_MINES = 8    # mines whose analysed GCV beats the declared band
DUMPS_OUTSIDE = 6           # OB dumps planted partly outside the lease
PITS_BEYOND = 6             # working pits planted beyond the sanctioned boundary
PITS_APPROACHING = 5      # inside the line, but closing on it
OVER_EXCAVATED = 5          # pits surveyed larger than the returns account for
DOC_MISMATCHES = 8          # mines whose paperwork contradicts the master record
# Density is per-mineral now; this remains only as the coal default used
# where a mine has no mineral context (there should be none left).
COAL_DENSITY = 1.35
N_MONTHS = 24

# Exploration — ground that is not yet a mine.
N_BLOCKS = 26
BLOCKS_ON_LEASE = 4         # prospects that partly duplicate already-granted ground

# Block archetypes drive whether a prospect is worth anything. Depth and net
# coal thickness are the two numbers that decide it; everything else is a
# constraint on top. (depth_lo, depth_hi, net_coal_lo, net_coal_hi, weight)
BLOCK_ARCHETYPES = [
    ("shallow-thick",    40,  110,  8.0, 22.0, 5),   # prime opencast
    ("shallow-moderate", 60,  150,  3.5,  9.0, 6),   # workable opencast
    ("deep-thick",      230,  430,  6.0, 16.0, 5),   # underground, worth it
    ("deep-moderate",   300,  520,  2.5,  6.5, 4),   # underground, marginal
    ("thin",             80,  320,  0.7,  2.4, 4),   # not worth mining
]

# Borehole grid spacing decides the resource confidence category, exactly as
# it does under the Indian coal resource code: you cannot claim Proved
# tonnage off a 1.5 km grid no matter how good the intercepts are.
BH_SPACINGS = [300, 500, 900, 1600]

# --------------------------------------------------------------------------
# Geometry helpers (pure stdlib — no shapely)
# --------------------------------------------------------------------------


def _seg_dist_m(px, py, ax, ay, bx, by):
    """Point-to-segment distance, all arguments already in metres."""
    dx, dy = bx - ax, by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def ring_gap_m(inner, outer, clat):
    """
    Shortest distance in metres from any vertex of `inner` to `outer`'s edge.

    Vertex-to-edge rather than edge-to-edge: for the star-shaped rings this
    file produces the nearest approach is always at a vertex of the inner
    ring, and the exact version costs a great deal more code for a number
    that would not differ.
    """
    mlat = 110574.0
    mlon = 111320.0 * math.cos(math.radians(clat))
    ins = [(x * mlon, y * mlat) for x, y in [(pt[0], pt[1]) for pt in inner]]
    out = [(x * mlon, y * mlat) for x, y in [(pt[0], pt[1]) for pt in outer]]
    best = float("inf")
    for px, py in ins:
        for i in range(len(out) - 1):
            d = _seg_dist_m(px, py, out[i][0], out[i][1],
                            out[i + 1][0], out[i + 1][1])
            if d < best:
                best = d
    return best


def point_in_ring(px, py, ring):
    """Ray casting. `ring` is closed; only x/y are read."""
    inside = False
    n = len(ring) - 1
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        if (y1 > py) != (y2 > py):
            xin = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < xin:
                inside = not inside
    return inside


def _ccw(ax, ay, bx, by, cx, cy):
    return (cy - ay) * (bx - ax) > (by - ay) * (cx - ax)


def rings_cross(a, b):
    """True if any edge of ring `a` crosses any edge of ring `b`."""
    for i in range(len(a) - 1):
        p1, p2 = a[i], a[i + 1]
        for j in range(len(b) - 1):
            q1, q2 = b[j], b[j + 1]
            if (_ccw(p1[0], p1[1], q1[0], q1[1], q2[0], q2[1])
                    != _ccw(p2[0], p2[1], q1[0], q1[1], q2[0], q2[1])
                    and _ccw(p1[0], p1[1], p2[0], p2[1], q1[0], q1[1])
                    != _ccw(p1[0], p1[1], p2[0], p2[1], q2[0], q2[1])):
                return True
    return False


def ring_inside(inner, outer):
    """
    Fully contained: every vertex inside AND no edge crossing.

    The vertex test alone is not containment. These boundary rings are
    deliberately non-convex - vertices sit anywhere from 0.72R to 1.28R - so a
    boundary edge can cut across a chord of the pit while every pit vertex
    still tests as inside. That is precisely what happened: an "approaching"
    pit was slid until its vertices were all inside, its edge crossed the
    boundary anyway, and it turned up as a seventh pit-beyond violation
    against six planted.
    """
    if not all(point_in_ring(pt[0], pt[1], outer) for pt in inner):
        return False
    return not rings_cross(inner, outer)


def m_to_deg(meters, lat):
    """Metres to (dlat, dlon) degrees at a given latitude."""
    dlat = meters / 110574.0
    dlon = meters / (111320.0 * math.cos(math.radians(lat)))
    return dlat, dlon


def make_ring(clat, clon, radius_m, n_vertices, r, z_base=None, jitter_frac=0.35,
              rad_lo=0.72, rad_hi=1.28):
    """
    Irregular but simple (non-self-intersecting) ring around a centroid.

    Vertices sit at evenly spaced angles with BOUNDED jitter. That guarantees
    strictly increasing angles that never wrap past 2*pi, so the ring is always
    star-shaped and therefore simple.

    (Sorting uniform random angles and then forcing a minimum separation looks
    equivalent but is not: pushing the last angle forward can carry it past
    2*pi, wrapping the ring and self-intersecting it. PostGIS then raises
    TopologyException on ST_Intersection — which is exactly the call every
    conflict-detection view here depends on.)
    """
    step = 2 * math.pi / n_vertices
    jitter = step * jitter_frac
    angles = [i * step + r.uniform(-jitter, jitter) for i in range(n_vertices)]

    pts = []
    for a in angles:
        rad = radius_m * r.uniform(rad_lo, rad_hi)
        dlat, dlon = m_to_deg(rad, clat)
        lat = clat + dlat * math.sin(a)
        lon = clon + dlon * math.cos(a)
        if z_base is None:
            pts.append((lon, lat))
        else:
            pts.append((lon, lat, z_base + r.uniform(-14, 14)))
    pts.append(pts[0])  # close the ring
    return pts


def ring_area_ha(pts, clat):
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


def wkt_polygon(pts):
    body = ", ".join(f"{p[0]:.7f} {p[1]:.7f}" for p in pts)
    return f"POLYGON (({body}))"


def wkt_multipoint_z(pts):
    body = ", ".join(f"({x:.7f} {y:.7f} {z:.2f})" for x, y, z in pts)
    return f"MULTIPOINT Z ({body})"


def geom(wkt):
    return f"ST_SetSRID(ST_GeomFromText('{wkt}'), 4326)"


def q(s):
    """Quote a SQL string literal."""
    return "'" + str(s).replace("'", "''") + "'"


def grade_for_quality(grade_ids, grade_row, value):
    """
    The grade id whose band contains `value`, within ONE mineral's bands.

    Bands must never be searched across minerals: a specific gravity of 4.1
    would otherwise fall inside a coal calorific band and price barytes as
    though it were coal.
    """
    for gid in grade_ids:
        _code, lo, hi, _price, _mid = grade_row[gid]
        if lo <= value <= hi:
            return gid
    return grade_ids[-1]


def quality_range(grade_ids, grade_row):
    """Full quality span across one mineral's bands."""
    lo = min(grade_row[g][1] for g in grade_ids)
    hi = max(grade_row[g][2] for g in grade_ids)
    return lo, hi


def month_range(n):
    """n consecutive months ending with the month before TODAY."""
    out = []
    y, mo = TODAY.year, TODAY.month
    for _ in range(n):
        mo -= 1
        if mo == 0:
            mo = 12
            y -= 1
        out.append((y, mo))
    return list(reversed(out))


MONTHS = month_range(N_MONTHS)

def document_text(cat, M, capacity, area_ha, grade, n_seams, valid_until, r):
    """
    Body text for one document, as pages.

    Written the way these files are actually written - the figures embedded in
    prose rather than in fields, numbers grouped Indian-style, dates in
    DD.MM.YYYY - because that is what the extractor has to cope with. Text
    laid out conveniently for a regex would prove nothing.
    """
    vd = valid_until.strftime("%d.%m.%Y") if valid_until else "31.12.2035"
    mineral_l = M["mineral"].lower()
    q_label = mineral_by_name[M["mineral"]][4]
    gd = M["grant"].strftime("%d.%m.%Y")
    ed = M["expiry"].strftime("%d.%m.%Y")
    area_s = f"{area_ha:,.2f}"
    cap_s = f"{capacity:.3f}"
    mine = M["mine_name"]
    code = M["mine_code"]
    holder = "the lessee"

    if cat == "Mining Lease Deed":
        return [
            f"MINING LEASE DEED. This deed of mining lease is executed in respect of "
            f"{mine} ({code}) situated in {M['block_name']}. The lease is granted "
            f"over an area of {area_s} ha for the extraction of {mineral_l}. The lease "
            f"commences on {gd} and expires on {ed}. The lessee shall work the "
            f"demised premises in accordance with the approved mining plan and shall "
            f"not extend operations beyond the sanctioned boundary.",
            f"The lessee shall pay royalty at the rate notified from time to time on "
            f"{mineral_l} of grade {grade[0]} despatched from the said mine, together with "
            f"contributions to the District Mineral Foundation and the National "
            f"Mineral Exploration Trust as prescribed. Records of production and "
            f"despatch shall be maintained and produced for inspection on demand.",
        ]

    if cat == "Approved Mining Plan":
        return [
            f"APPROVED MINING PLAN for {mine} ({code}). The plan provides for a "
            f"capacity of {cap_s} million tonnes per annum by the "
            f"{M['method'].lower()} method over an area of {area_s} hectares. "
            f"{n_seams} workable seams have been established within the lease hold.",
            f"Overburden shall be deposited only within the areas earmarked for the "
            f"purpose in the approved plan. External dumps shall not encroach upon "
            f"land outside the lease boundary. The plan shall be reviewed at the end "
            f"of every five year period or upon any material change in the scheme of "
            f"working, whichever is earlier.",
        ]

    if cat == "Environmental Clearance":
        return [
            f"ENVIRONMENTAL CLEARANCE. Clearance is accorded for {mine} ({code}) for "
            f"a capacity of {cap_s} MTPA over an area of {area_s} hectares, subject "
            f"to the conditions set out below. This clearance is valid until {vd}.",
            f"1. The project proponent shall not exceed the sanctioned capacity of "
            f"{cap_s} MTPA under any circumstances. 2. Ambient air quality shall be "
            f"monitored at not fewer than four locations. 3. Garland drains and "
            f"settling ponds shall be provided around all overburden dumps. "
            f"4. Plantation shall be raised on backfilled area progressively. "
            f"5. Six-monthly compliance reports shall be submitted.",
        ]

    if cat == "Consent to Operate":
        return [
            f"CONSENT TO OPERATE is hereby granted to {mine} ({code}) for the "
            f"operation of a coal mine of {cap_s} MTPA capacity. This consent shall "
            f"remain valid till {vd} unless revoked earlier. The occupier shall "
            f"comply with all conditions stipulated in the environmental clearance."
        ]

    if cat == "Forest Clearance":
        div = round(area_ha * r.uniform(0.18, 0.42), 2)
        return [
            f"FOREST CLEARANCE. Approval is conveyed under the Forest (Conservation) "
            f"Act for diversion of {div:,.2f} hectares of forest land in favour of "
            f"{mine} ({code}), vide proposal no. FP/TG/CMIN/{40000 + M['id']}/2021. "
            f"The approval is valid until {vd}.",
            f"Compensatory afforestation shall be raised over an equivalent extent of "
            f"non-forest land at the cost of the user agency. No tree shall be felled "
            f"until the compensatory afforestation scheme has been transferred to the "
            f"Forest Department. Working outside the diverted area is prohibited.",
        ]

    if cat == "DGPS Survey Report":
        return [
            f"DGPS SURVEY REPORT for {code}. The lease boundary was surveyed using "
            f"dual-frequency receivers with observations reduced to the national "
            f"datum. The computed extent of the lease is {area_s} hectares against a "
            f"recorded area of {M['area_ha']:,.2f} hectares. Corner pillars were "
            f"verified and found in position."
        ]

    if cat == "Mine Closure Plan":
        return [
            f"MINE CLOSURE PLAN for {mine} ({code}). Progressive closure shall be "
            f"carried out over an area of {area_s} hectares. Voids shall be backfilled "
            f"to the extent practicable and the remaining void converted to a water "
            f"body with fenced approaches. Financial assurance has been furnished."
        ]

    return [
        f"PERMISSION under the Mines Act in respect of {mine} ({code}) for working by "
        f"the {M['method'].lower()} method. This permission is valid up to {vd} "
        f"and is subject to the conditions of the relevant regulations."
    ]


# --------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------

out = []
w = out.append

w("-- =====================================================================")
w("-- SYNTHETIC seed data — CoalWatch coalfield monitoring prototype")
w(f"-- Generated deterministically with seed {SEED}. Do not hand-edit.")
w("-- Regenerate with: python data/generate_seed.py")
w("-- =====================================================================")
w("")
w("SET client_min_messages TO WARNING;")
w("")

# --- states ----------------------------------------------------------------
w("-- states and their regulators")
for i, (name, code, auth, lat, lon) in enumerate(STATES, start=1):
    w(f"INSERT INTO mine_master.state (id, name, code, authority, centroid) VALUES "
      f"({i}, {q(name)}, {q(code)}, {q(auth)}, "
      f"{geom(f'POINT({lon:.6f} {lat:.6f})')});")
w(f"SELECT setval('mine_master.state_id_seq', {len(STATES)});")
w("")

# --- districts -------------------------------------------------------------
w("-- districts (real, across all three states)")
district_by_code = {}
for i, (name, code, st, lat, lon) in enumerate(DISTRICTS, start=1):
    district_by_code[code] = i
    w(f"INSERT INTO mine_master.district (id, state_id, name, code, centroid) VALUES "
      f"({i}, {st}, {q(name)}, {q(code)}, {geom(f'POINT({lon:.6f} {lat:.6f})')});")
w(f"SELECT setval('mine_master.district_id_seq', {len(DISTRICTS)});")
w("")

DISTRICT_POS = {code: (lat, lon) for (_n, code, _s, lat, lon) in DISTRICTS}

# --- mandals / villages ----------------------------------------------------
w("-- mandals")
mandal_id = 0
mandals_by_district = {}
for d_id in range(1, len(DISTRICTS) + 1):
    mandals_by_district[d_id] = []
    for name in rng.sample(MANDAL_NAMES, 3):
        mandal_id += 1
        mandals_by_district[d_id].append(mandal_id)
        w(f"INSERT INTO mine_master.mandal (id, district_id, name) VALUES "
          f"({mandal_id}, {d_id}, {q(name)});")
w(f"SELECT setval('mine_master.mandal_id_seq', {mandal_id});")
w("")

w("-- villages")
village_id = 0
villages_by_mandal = {}
village_name_by_id = {}
for m_id in range(1, mandal_id + 1):
    villages_by_mandal[m_id] = []
    for name in rng.sample(VILLAGE_NAMES, 3):
        village_id += 1
        pop = rng.randrange(600, 9000, 50)
        villages_by_mandal[m_id].append(village_id)
        village_name_by_id[village_id] = name
        w(f"INSERT INTO mine_master.village (id, mandal_id, name, population) VALUES "
          f"({village_id}, {m_id}, {q(name)}, {pop});")
w(f"SELECT setval('mine_master.village_id_seq', {village_id});")
w("")

# --- minerals and their grade bands ----------------------------------------
w("-- minerals: each carries its own density, grade unit and royalty basis")
mineral_id_by_name = {}
mineral_by_name = {}
for i, m in enumerate(MINERALS, start=1):
    (name, cat, unit, dens, qlabel, qunit, rbasis, rpct, rrate, cess,
     rec_oc, rec_ug, minw, srv, srm) = m
    mineral_id_by_name[name] = i
    mineral_by_name[name] = m
    w(f"INSERT INTO mine_master.mineral "
      f"(id, name, category, unit, density_t_per_m3, quality_unit, quality_label, "
      f"royalty_basis, royalty_pct, royalty_rate, dmf_pct, nmet_pct, cess_per_unit, "
      f"recovery_opencast, recovery_underground, min_workable_m, sr_viable, sr_marginal) "
      f"VALUES ({i}, {q(name)}, {q(cat)}, {q(unit)}, {dens}, {q(qunit)}, {q(qlabel)}, "
      f"{q(rbasis)}, {rpct if rpct is not None else 'NULL'}, "
      f"{rrate if rrate is not None else 'NULL'}, {DMF_PCT}, {NMET_PCT}, {cess}, "
      f"{rec_oc}, {rec_ug}, {minw}, {srv}, {srm});")
w(f"SELECT setval('mine_master.mineral_id_seq', {len(MINERALS)});")
w("")

w("-- grade bands (band definitions follow how each ore is really traded;")
w("-- basic prices are SYNTHETIC)")
grade_id = 0
grades_by_mineral = {}
grade_row = {}
for name, bands in GRADE_BANDS.items():
    mid = mineral_id_by_name[name]
    grades_by_mineral[mid] = []
    for (code, qmin, qmax, price) in bands:
        grade_id += 1
        grades_by_mineral[mid].append(grade_id)
        grade_row[grade_id] = (code, qmin, qmax, price, mid)
        w(f"INSERT INTO mine_master.mineral_grade "
          f"(id, mineral_id, code, quality_min, quality_max, basic_price) VALUES "
          f"({grade_id}, {mid}, {q(code)}, {qmin}, {qmax}, {price});")
w(f"SELECT setval('mine_master.mineral_grade_id_seq', {grade_id});")
w("")

# --- mining fields and operational areas -----------------------------------
w("-- mining fields and their operational areas")
field_rows = []
area_id = 0
for fi, (fname, basin, ftype, st, mineral, dcodes, areas) in enumerate(FIELDS, start=1):
    w(f"INSERT INTO mine_master.mining_field (id, state_id, name, basin, field_type) "
      f"VALUES ({fi}, {st}, {q(fname)}, {q(basin)}, {q(ftype)});")
    area_ids = []
    for (aname, acode) in areas:
        area_id += 1
        area_ids.append((area_id, aname, acode))
        hq = district_by_code[dcodes[0]]
        w(f"INSERT INTO mine_master.area (id, mining_field_id, name, code, hq_district_id) "
          f"VALUES ({area_id}, {fi}, {q(aname)}, {q(acode)}, {hq});")
    field_rows.append({
        "id": fi, "name": fname, "type": ftype, "state": st,
        "mineral": mineral, "mineral_id": mineral_id_by_name[mineral],
        "districts": [district_by_code[c] for c in dcodes],
        "district_codes": dcodes, "areas": area_ids,
    })
w(f"SELECT setval('mine_master.mining_field_id_seq', {len(FIELDS)});")
w(f"SELECT setval('mine_master.area_id_seq', {area_id});")
w("")

# --- companies -------------------------------------------------------------
w("-- operators (invented; not real companies)")
for i, (name, ctype) in enumerate(COMPANIES, start=1):
    phone = f"9{rng.randint(100000000, 999999999)}"
    w(f"INSERT INTO mine_master.company (id, name, company_type, contact_person, phone, email) "
      f"VALUES ({i}, {q(name)}, {q(ctype)}, {q('Authorised Signatory')}, {q(phone)}, "
      f"{q(f'operations{i}@example.in')});")
w(f"SELECT setval('mine_master.company_id_seq', {len(COMPANIES)});")
w("")

# --- mines -----------------------------------------------------------------
mines = []

# How many mines each field carries. Coal dominates because it does in
# reality; a platform that gave Panchpatmali as many mines as the Godavari
# valley would look balanced and be wrong.
FIELD_WEIGHT = {
    "Coalfield": 5, "Iron Ore Belt": 4, "Limestone Belt": 3,
    "Bauxite Plateau": 2, "Chromite Belt": 2, "Manganese Belt": 2,
    "Barytes Deposit": 2, "Quartz Belt": 2, "Dolomite Belt": 2,
    "Laterite Belt": 2,
}
field_pool = []
for f in field_rows:
    field_pool.extend([f] * FIELD_WEIGHT.get(f["type"], 2))

# Naming conventions differ by what is being mined. Coal works inclines and
# opencast blocks; iron and chromite work quarries and pits; limestone works
# quarries feeding a cement plant. Using coal's naming everywhere would give
# a barytes mine a name no geologist would write.
NAME_STYLE = {
    "Coal":          {"oc": "{code} OC-{roman}",  "ug": "{code}-{n} Incline"},
    "Iron Ore":      {"oc": "{code} Iron Mine {n}", "ug": "{code}-{n} Decline"},
    "Bauxite":       {"oc": "{code} Bauxite Block {roman}", "ug": "{code}-{n} Adit"},
    "Chromite":      {"oc": "{code} Chrome Quarry {n}", "ug": "{code}-{n} Shaft"},
    "Manganese Ore": {"oc": "{code} Mn Quarry {n}", "ug": "{code}-{n} Adit"},
    "Barytes":       {"oc": "{code} Barytes Pit {n}", "ug": "{code}-{n} Adit"},
    "Limestone":     {"oc": "{code} Limestone Quarry {n}", "ug": "{code}-{n} Adit"},
    "Dolomite":      {"oc": "{code} Dolomite Quarry {n}", "ug": "{code}-{n} Adit"},
    "Quartz":        {"oc": "{code} Quartz Quarry {n}", "ug": "{code}-{n} Adit"},
    "Laterite":      {"oc": "{code} Laterite Quarry {n}", "ug": "{code}-{n} Adit"},
}

# Rated capacity band per mineral, in the mineral's own unit (Mt or Mcum per
# annum). A 12 MTPA coal mine and a 12 MTPA barytes mine are not the same
# animal - Mangampet is the largest barytes deposit on earth and works at a
# fraction of a coal mine's throughput.
CAPACITY_MTPA = {
    "Coal":          (1.2, 12.0),
    "Iron Ore":      (0.8,  9.0),
    "Bauxite":       (0.5,  6.0),
    "Chromite":      (0.2,  2.5),
    "Manganese Ore": (0.1,  1.2),
    "Barytes":       (0.15, 1.6),
    "Limestone":     (0.6,  7.5),
    "Dolomite":      (0.2,  2.0),
    "Quartz":        (0.05, 0.6),
    "Laterite":      (0.1,  1.0),
}

# Underground share. Coal and chromite go deep; limestone and laterite almost
# never do.
UG_SHARE = {
    "Coal": 0.42, "Chromite": 0.30, "Manganese Ore": 0.25, "Iron Ore": 0.10,
    "Bauxite": 0.05, "Barytes": 0.15, "Limestone": 0.02, "Dolomite": 0.02,
    "Quartz": 0.05, "Laterite": 0.0,
}

name_counter = {}

for mid in range(1, N_MINES + 1):
    F = rng.choice(field_pool)
    mineral = F["mineral"]
    MIN = mineral_by_name[mineral]
    dens = MIN[3]
    sr_viable = MIN[13]

    area_id_, aname, acode = rng.choice(F["areas"])
    d_id = rng.choice(F["districts"])
    dcode = [c for c, i in district_by_code.items() if i == d_id][0]
    alat, alon = DISTRICT_POS[dcode]

    key = (acode, mineral)
    name_counter[key] = name_counter.get(key, 0) + 1
    n = name_counter[key]
    style = NAME_STYLE.get(mineral, NAME_STYLE["Limestone"])

    cap_lo, cap_hi = CAPACITY_MTPA[mineral]
    roll = rng.random()
    ug_share = UG_SHARE.get(mineral, 0.1)
    if roll < ug_share:
        mine_type = "Underground"
        method = rng.choice(UG_METHODS) if mineral == "Coal" else rng.choice(
            ["Bord & Pillar", "Sublevel Stoping", "Cut & Fill"])
        mine_name = style["ug"].format(code=acode, n=n,
                                       roman=ROMAN[(n - 1) % len(ROMAN)])
        capacity = round(rng.uniform(cap_lo * 0.3, cap_hi * 0.35), 3)
        area_ha = round(rng.uniform(300, 1500), 2)
        base_sr = None
        peak_ob = None
    elif roll < ug_share + 0.06:
        mine_type = "Mixed"
        method = "Shovel-Dumper + Bord & Pillar"
        mine_name = style["oc"].format(code=acode, n=n,
                                       roman=ROMAN[(n - 1) % len(ROMAN)]) + " Complex"
        capacity = round(rng.uniform(cap_lo * 0.7, cap_hi * 0.5), 3)
        area_ha = round(rng.uniform(500, 1900), 2)
        # Stripping ratio is a property of the deposit, so it is anchored to
        # the mineral's own viability threshold rather than to a coal number.
        base_sr = round(sr_viable * rng.uniform(0.35, 0.62), 2)
        peak_ob = round(capacity * base_sr, 3)
    else:
        mine_type = "Opencast"
        method = rng.choice(OC_METHODS) if mineral == "Coal" else rng.choice(
            ["Shovel-Dumper", "Excavator-Tipper", "Bench Quarrying"])
        mine_name = style["oc"].format(code=acode, n=n,
                                       roman=ROMAN[(n - 1) % len(ROMAN)])
        capacity = round(rng.uniform(cap_lo, cap_hi), 3)
        area_ha = round(rng.uniform(420, 2400), 2)
        base_sr = round(sr_viable * rng.uniform(0.45, 0.85), 2)
        peak_ob = round(capacity * base_sr, 3)

    status = rng.choice(MINE_STATUSES)
    # How much of rated capacity this mine actually produces. Drawn once, here,
    # because the pit depth and the monthly returns must be sized from the SAME
    # figure - sizing the pit from rated capacity while the returns show a
    # fraction of it made every suspended mine look over-excavated by 6x.
    if status == "Developing":
        out_factor = rng.uniform(0.15, 0.40)
    elif status == "Suspended":
        out_factor = rng.uniform(0.03, 0.18)
    else:
        out_factor = 1.0
    grant = TODAY - timedelta(days=rng.randint(900, 8000))
    expiry = grant + timedelta(days=rng.choice([7305, 10957, 14610]))   # 20/30/40 yr

    m_id_ = rng.choice(mandals_by_district[d_id])
    v_id = rng.choice(villages_by_mandal[m_id_])

    # Place the mine so it does NOT touch any already-placed one.
    #
    # Scattering at random inside the area produced 59 overlapping pairs out of
    # 96 mines, which is both geologically silly and demo-destroying: if most
    # mines overlap something, "boundary conflict" stops being a signal and the
    # five deliberate conflicts vanish into the noise. Rejection-sample instead,
    # then plant the conflicts on purpose below.
    radius = rng.uniform(700, 2300)
    clat = clon = None
    for attempt in range(400):
        shrink = 1.0 if attempt < 250 else 0.7      # give up gracefully, don't loop forever
        rad = radius * shrink
        off_lat, off_lon = m_to_deg(rng.uniform(-18000, 18000), alat)
        cand_lat = alat + off_lat * rng.uniform(-1, 1)
        cand_lon = alon + off_lon * rng.uniform(-1, 1)
        ok = True
        for other in mines:
            # separation in metres, compared against both radii plus a margin
            dlat_m = (cand_lat - other["clat"]) * 110574.0
            dlon_m = (cand_lon - other["clon"]) * 111320.0 * math.cos(math.radians(cand_lat))
            sep = math.hypot(dlat_m, dlon_m)
            if sep < (rad + other["radius"]) * 1.60:
                ok = False
                break
        if ok:
            clat, clon, radius = cand_lat, cand_lon, rad
            break
    if clat is None:                                 # extremely unlikely; keep it deterministic
        off_lat, off_lon = m_to_deg(rng.uniform(-18000, 18000), alat)
        clat = alat + off_lat * rng.uniform(-1, 1)
        clon = alon + off_lon * rng.uniform(-1, 1)
        radius *= 0.5

    mines.append({
        "id": mid,
        "system_id": f"CW-{mid:06d}",
        "mine_code": f"{acode}/{'OC' if mine_type != 'Underground' else 'UG'}/{mid:04d}",
        "mine_name": mine_name,
        "block_name": f"{village_name_by_id[v_id]} Block",
        "company_id": rng.randint(1, len(COMPANIES)),
        "area_id": area_id_,
        "area_code": acode,
        "field_id": F["id"],
        "mineral": mineral,
        "mineral_id": F["mineral_id"],
        "density": dens,
        "state_id": F["state"],
        "district_id": d_id,
        "mandal_id": m_id_,
        "village_id": v_id,
        "mine_type": mine_type,
        "method": method,
        "area_ha": area_ha,
        "capacity": capacity,
        "peak_ob": peak_ob,
        "base_sr": base_sr,
        "grant": grant,
        "expiry": expiry,
        "status": status,
        "out_factor": out_factor,
        "clat": clat,
        "clon": clon,
        "radius": radius,
    })

# Plant deliberate mine-on-mine overlaps for the conflict-detection demo.
# Move the partner's centroid to ~45% of the radius so intersection is certain.
overlap_ids = []
for a_idx in rng.sample(range(0, N_MINES - 1, 2), OVERLAP_PAIRS):
    a, b = mines[a_idx], mines[a_idx + 1]
    # A boundary dispute is a sliver of contested ground between two adjacent
    # leases. Offsetting two full-size mines by 45% of the radius produced
    # overlaps around 1,000 ha — which reads as corrupt data, not a dispute,
    # and invites the wrong question in the room. Shrink the pair and separate
    # them by 70% of their combined radii: guaranteed to intersect (the ring
    # jitter floor is 0.72) but only in a lens of a few tens of hectares.
    a["radius"] = rng.uniform(600, 950)
    b["radius"] = a["radius"] * rng.uniform(0.85, 1.10)
    sep = (a["radius"] + b["radius"]) * 0.70
    ang = rng.uniform(0, 2 * math.pi)
    dlat, dlon = m_to_deg(sep, a["clat"])
    b["clat"] = a["clat"] + dlat * math.sin(ang)
    b["clon"] = a["clon"] + dlon * math.cos(ang)
    # Move the partner into A's FIELD, not just A's district. Copying the
    # district alone left a chromite mine sitting in Andhra Pradesh and iron
    # ore in Telangana — a mineral in a state that does not have it, produced
    # by the conflict-planting rather than by the geology.
    b["area_id"] = a["area_id"]
    b["area_code"] = a["area_code"]
    b["district_id"] = a["district_id"]
    b["field_id"] = a["field_id"]
    b["mineral"] = a["mineral"]
    b["mineral_id"] = a["mineral_id"]
    b["density"] = a["density"]
    b["state_id"] = a["state_id"]
    # The mandal and the village have to move too, and missing them was the
    # same mistake one level down: b kept the mandal of the district it just
    # left, so four mines ended up recorded in a mandal a thousand kilometres
    # from their own district — BPT/OC/0064 in Jajpur, Odisha, with its mandal
    # in Guntur. Taking a's is right rather than merely consistent: b is
    # placed under a kilometre from a, so a's mandal and village are the ones
    # it is actually in.
    b["mandal_id"] = a["mandal_id"]
    b["village_id"] = a["village_id"]
    overlap_ids.append((a["id"], b["id"]))

w("-- mines")
for M in mines:
    M["surface_rl"] = rng.uniform(90, 320)
    pts = make_ring(M["clat"], M["clon"], M["radius"], rng.randint(7, 12), rng,
                    z_base=M["surface_rl"])
    M["pts"] = pts
    M["computed_ha"] = round(ring_area_ha(pts, M["clat"]), 2)

    # The recorded lease area comes off the deed; the computed area comes off
    # the survey. They should be close but not identical — the consolidated
    # panel shows both side by side, and an unrelated random figure there looks
    # like a data-quality failure rather than ordinary survey tolerance.
    M["area_ha"] = round(M["computed_ha"] * rng.uniform(0.965, 1.035), 2)
    # Rated capacity tracks the actual footprint, at coal-like yields per ha.
    per_ha = (2100 if M["mine_type"] != "Underground" else 700) * (M["density"] / 1.35)
    M["capacity"] = round(max(0.15, M["computed_ha"] * per_ha
                              * rng.uniform(0.75, 1.3) / 1_000_000), 3)
    if M["base_sr"]:
        M["peak_ob"] = round(M["capacity"] * M["base_sr"], 3)

    ob_sql = "NULL" if M["peak_ob"] is None else str(M["peak_ob"])
    w(f"INSERT INTO mine_master.mine "
      f"(id, system_id, mine_code, mine_name, block_name, company_id, area_id, district_id, "
      f"mandal_id, village_id, mineral_id, mine_type, mining_method, lease_area_ha, "
      f"rated_capacity_mtpa, peak_ob_capacity_mcum, grant_date, expiry_date, status) VALUES "
      f"({M['id']}, {q(M['system_id'])}, {q(M['mine_code'])}, {q(M['mine_name'])}, "
      f"{q(M['block_name'])}, {M['company_id']}, {M['area_id']}, {M['district_id']}, "
      f"{M['mandal_id']}, {M['village_id']}, {M['mineral_id']}, {q(M['mine_type'])}, {q(M['method'])}, "
      f"{M['area_ha']}, {M['capacity']}, {ob_sql}, "
      f"{q(M['grant'])}, {q(M['expiry'])}, {q(M['status'])});")
w(f"SELECT setval('mine_master.mine_id_seq', {N_MINES});")
w("")

# --- mine grades (MANY per mine) -------------------------------------------
w("-- grades worked per mine (a mine works several seams of differing grade)")
for M in mines:
    pool = grades_by_mineral[M["mineral_id"]]
    n_grades = min(len(pool), rng.choice([1, 2, 2, 3]))
    gids = sorted(rng.sample(pool, n_grades))
    primary = rng.choice(gids)
    M["primary_grade"] = primary
    M["grades"] = gids
    if n_grades == 1:
        shares = [100.0]
    elif n_grades == 2:
        s = round(rng.uniform(55, 80), 2)
        shares = [s, round(100 - s, 2)]
    else:
        s1 = round(rng.uniform(45, 65), 2)
        s2 = round(rng.uniform(15, (100 - s1) - 10), 2)
        shares = [s1, s2, round(100 - s1 - s2, 2)]
    # largest share goes to the primary grade
    shares.sort(reverse=True)
    ordered = [primary] + [g for g in gids if g != primary]
    for gid, share in zip(ordered, shares):
        w(f"INSERT INTO mine_master.mine_grade (mine_id, grade_id, is_primary, share_pct) "
          f"VALUES ({M['id']}, {gid}, {str(gid == primary).lower()}, {share});")
w("")

# --- boundaries (with version history on a subset) -------------------------
w("-- mine boundaries (versioned, non-destructive)")
versioned = set(rng.sample([M["id"] for M in mines], VERSIONED_MINES))
bid = 0
for M in mines:
    if M["id"] in versioned:
        # v1: superseded — an earlier survey, retained forever
        bid += 1
        old_pts = make_ring(M["clat"], M["clon"], M["radius"] * 1.06,
                            len(M["pts"]) - 1, rng, z_base=240)
        w(f"INSERT INTO spatial.mine_boundary "
          f"(id, mine_id, geom, version, is_current, source, survey_date, accuracy_m, "
          f"quality, valid_from, valid_to) VALUES "
          f"({bid}, {M['id']}, {geom(wkt_polygon_z(old_pts))}, 1, false, "
          f"{q('digitised')}, {q(M['grant'] + timedelta(days=45))}, 2.50, {q('Medium')}, "
          f"{q(M['grant'])}, {q(TODAY - timedelta(days=rng.randint(90, 500)))});")
        version = 2
    else:
        version = 1

    bid += 1
    src = rng.choice(["DGPS", "ETS", "departmental"])
    qual = "High" if src in ("DGPS", "ETS") else rng.choice(["Medium", "Low"])
    acc = round(rng.uniform(0.15, 0.9), 2) if src == "DGPS" else round(rng.uniform(0.5, 3.5), 2)
    w(f"INSERT INTO spatial.mine_boundary "
      f"(id, mine_id, geom, version, is_current, source, survey_date, accuracy_m, "
      f"quality, valid_from) VALUES "
      f"({bid}, {M['id']}, {geom(wkt_polygon_z(M['pts']))}, {version}, true, "
      f"{q(src)}, {q(M['grant'] + timedelta(days=rng.randint(30, 400)))}, {acc}, {q(qual)}, "
      f"{q(M['grant'])});")
w(f"SELECT setval('spatial.mine_boundary_id_seq', {bid});")
w("")

# --- working pits ----------------------------------------------------------
# The boundary is what was sanctioned; the pit is what was actually dug.
w("-- surveyed working pit footprints (sanctioned vs actual)")
# Pits are surveyed on PRODUCING mines only. A suspended mine has a stale pit
# and a near-zero return, and the volumetric reconciliation between them is
# noise: the minimum-depth clamp alone made a 3%-output mine look 8x
# over-excavated. Restricting the population is more honest than tuning a
# threshold until the false positives go away.
pit_mines = [M for M in mines
             if M["mine_type"] in ("Opencast", "Mixed")
             and M["status"] == "Producing"]
beyond_ids = set(m["id"] for m in rng.sample(pit_mines, min(PITS_BEYOND, len(pit_mines))))
# Pits that are still inside the line but running out of room. Without these
# the expansion forecast only ever reports "already breached" or "decades
# away", and the band that actually prompts an inspection - a pit two years
# from its own boundary - never fires. The pit is OFFSET toward the boundary,
# never enlarged: area drives the derived depth, and resizing it would push
# the depth through the volumetric reconciliation's floor and manufacture a
# false over-excavation, which is exactly how that check broke before.
approaching = [m for m in pit_mines if m["id"] not in beyond_ids]
approach_ids = set(m["id"] for m in
                   rng.sample(approaching, min(PITS_APPROACHING, len(approaching))))
approach_notes = []
over_ids = set(m["id"] for m in
               rng.sample(pit_mines, min(OVER_EXCAVATED, len(pit_mines))))
pit_id = 0
pit_notes = []
over_notes = []
for M in pit_mines:
    pit_id += 1
    if M["id"] in beyond_ids:
        # OFFSET, not enlarged. The boundary ring spans 0.72R-1.28R, and a pit
        # of radius 0.5R centred at 1.0R reaches 1.0R + 0.72*0.5R = 1.36R at
        # worst, so a vertex is always outside, while its inner edge at
        # 1.0R - 0.64R = 0.36R is always inside. Growing the radius instead
        # gave a pit 4.5x the normal area, whose derived depth then fell under
        # the minimum-depth clamp and made the volumetric check flag it.
        ang = rng.uniform(0, 2 * math.pi)
        dlat, dlon = m_to_deg(M["radius"] * 1.0, M["clat"])
        pts = make_ring(M["clat"] + dlat * math.sin(ang),
                        M["clon"] + dlon * math.cos(ang),
                        M["radius"] * 0.50, 9, rng, z_base=None)
        pit_notes.append((M["id"], M["mine_code"], M["mine_name"]))
    elif M["id"] in approach_ids:
        # Slide the pit toward the boundary until the gap is the one we want,
        # measuring it rather than guessing an offset. A fixed fraction of R
        # was tried first and left every pit 120 m clear, because R varies
        # with lease size and the boundary vertices are jittered - so the
        # band that actually prompts an inspection never fired.
        #
        # The pit is only translated. Its area and shape are untouched, and
        # area is what the depth is derived from, so the volumetric
        # reconciliation sees exactly the pit it would have seen anyway.
        target = rng.uniform(15.0, 85.0)
        ang = rng.uniform(0, 2 * math.pi)
        base = make_ring(M["clat"], M["clon"], M["radius"] * 0.45, 9, rng,
                         z_base=None)
        pts = base
        step = M["radius"] * 0.02
        moved = 0.0
        while moved < M["radius"] * 0.60:
            dlat, dlon = m_to_deg(moved + step, M["clat"])
            trial = [(x + dlon * math.cos(ang), y + dlat * math.sin(ang))
                     for x, y in base]
            if not ring_inside(trial, M["pts"]):
                break                      # one more step would breach it
            pts = trial
            moved += step
            if ring_gap_m(trial, M["pts"], M["clat"]) <= target:
                break
        approach_notes.append((M["id"], M["mine_code"],
                               round(ring_gap_m(pts, M["pts"], M["clat"]), 1)))
    else:
        pts = make_ring(M["clat"], M["clon"], M["radius"] * 0.45, 9, rng, z_base=None)

    # Depth is not arbitrary: it is set so the surveyed void MATCHES what the
    # returns will account for over the period on record. Everything taken out
    # was either overburden or coal, so
    #     void = OB removed + coal tonnes / density
    # A pit dug to a random depth would make the reconciliation meaningless -
    # every mine would flag, and a check that flags everything flags nothing.
    months_yr = N_MONTHS / 12.0
    eff_capacity = M["capacity"] * M["out_factor"]
    exp_ob_mcum = eff_capacity * months_yr * (M["base_sr"] or 0.0)
    exp_coal_mcum = eff_capacity * months_yr / M["density"]
    exp_total_mcum = max(0.05, exp_ob_mcum + exp_coal_mcum)

    pit_area_m2 = max(1.0, ring_area_ha(pts, M["clat"]) * 10000.0)
    depth = exp_total_mcum * 1e6 / pit_area_m2
    depth *= rng.uniform(0.88, 1.12)            # ordinary survey/return variance

    if M["id"] in over_ids:
        factor = rng.uniform(1.55, 2.15)        # void the returns cannot explain
        depth *= factor
        over_notes.append((M["id"], M["mine_code"], round(factor, 2)))

    # A 5 m floor was fine for coal and wrong for laterite: a small quarry
    # working 0.3 MTPA over a normal-sized footprint computes to 2-3 m, gets
    # clamped up, and the volumetric check then reports a void the returns
    # cannot explain. Shallow quarries are real; the clamp only exists to stop
    # a degenerate zero.
    depth = max(2.0, min(320.0, depth))
    surface = M["surface_rl"]
    # Floor RLs vary about the mean depth; max_depth is the deepest point.
    floors = [surface - depth * rng.uniform(0.82, 1.18) for _ in pts]
    pts_z = [(x, y, round(fl, 2)) for (x, y), fl in zip(pts, floors)]
    mean_depth = surface - (sum(floors) / len(floors))
    max_depth = surface - min(floors)

    current_date = TODAY - timedelta(days=rng.randint(20, 180))
    w(f"INSERT INTO spatial.working_pit "
      f"(id, mine_id, geom, survey_date, source, surface_rl_m, mean_depth_m, max_depth_m) "
      f"VALUES ({pit_id}, {M['id']}, {geom(wkt_polygon_z(pts_z))}, "
      f"{q(current_date)}, "
      f"{q(rng.choice(['DGPS', 'drone', 'satellite']))}, "
      f"{round(surface, 2)}, {round(mean_depth, 2)}, {round(max_depth, 2)});")

    # ---- earlier surveys of the same pit ---------------------------------
    # Everything downstream already takes DISTINCT ON (mine_id) ORDER BY
    # survey_date DESC, so adding history cannot disturb a single existing
    # number. The current survey above stays exactly as it was; these are
    # strictly older rows.
    #
    # Growth is derived, not invented. A mine working at a steady rate removes
    # volume linearly in time, so at a fraction phi of the pit's life the void
    # is phi of today's. That volume has to be split between getting wider and
    # getting deeper: area goes as phi**0.6 and depth as phi**0.4, whose
    # product is phi exactly. Picking the two exponents independently would
    # have let the reconstructed volume drift away from the linear rate the
    # whole point is to measure.
    n_hist = rng.randint(2, 4)
    life_years = rng.uniform(4.0, 11.0)
    cx = sum(x for x, _ in pts) / len(pts)
    cy = sum(y for _, y in pts) / len(pts)
    for k in range(1, n_hist + 1):
        # Evenly spaced back through the pit's life, with survey slippage:
        # nobody flies a drone on the anniversary.
        phi = 1.0 - (k / (n_hist + 1.0))
        days_back = int(365.25 * life_years * (1.0 - phi)) + rng.randint(-40, 40)
        d_hist = current_date - timedelta(days=max(30, days_back))
        # Survey error. Without it every historical volume sits exactly on the
        # production line, the measured growth rate comes back perfect, and
        # the platform would be demonstrating arithmetic rather than
        # measurement. It is also why trajectory() averages across the whole
        # record instead of differencing the last pair -- that reasoning only
        # means anything if the data it is applied to actually scatters.
        # Kept small enough that a pit never appears to shrink.
        area_f = phi ** 0.6 * rng.uniform(0.97, 1.03)
        depth_f = phi ** 0.4 * rng.uniform(0.97, 1.03)
        scale = area_f ** 0.5                      # linear scale for a ring
        hist_pts = [(cx + (x - cx) * scale, cy + (y - cy) * scale)
                    for x, y in pts]
        hist_floors = [surface - (surface - fl) * depth_f for fl in floors]
        hist_z = [(x, y, round(fl, 2))
                  for (x, y), fl in zip(hist_pts, hist_floors)]
        h_mean = surface - (sum(hist_floors) / len(hist_floors))
        h_max = surface - min(hist_floors)
        pit_id += 1
        w(f"INSERT INTO spatial.working_pit "
          f"(id, mine_id, geom, survey_date, source, surface_rl_m, "
          f"mean_depth_m, max_depth_m) "
          f"VALUES ({pit_id}, {M['id']}, {geom(wkt_polygon_z(hist_z))}, "
          f"{q(d_hist)}, "
          f"{q(rng.choice(['DGPS', 'drone', 'satellite', 'total station']))}, "
          f"{round(surface, 2)}, {round(h_mean, 2)}, {round(h_max, 2)});")
w(f"SELECT setval('spatial.working_pit_id_seq', {max(pit_id, 1)});")
w("")

# --- coal seams ------------------------------------------------------------
w("-- coal seams")
seam_id = 0
for M in mines:
    for k in range(rng.randint(2, 4)):
        seam_id += 1
        dlat, dlon = m_to_deg(M["radius"] * rng.uniform(-0.25, 0.25), M["clat"])
        pts = make_ring(M["clat"] + dlat, M["clon"] + dlon,
                        M["radius"] * rng.uniform(0.55, 0.9), 8, rng)
        gid = rng.choice(M["grades"])
        depth = rng.uniform(35, 180) if M["mine_type"] != "Underground" else rng.uniform(90, 480)
        w(f"INSERT INTO spatial.ore_seam "
          f"(id, mine_id, seam_name, grade_id, geom, thickness_m, depth_m, gradient_deg, workable) "
          f"VALUES ({seam_id}, {M['id']}, {q(rng.choice(SEAM_NAMES))}, {gid}, "
          f"{geom(wkt_polygon(pts))}, {round(rng.uniform(1.2, 14.5), 2)}, "
          f"{round(depth, 2)}, {round(rng.uniform(2, 22), 2)}, "
          f"{str(rng.random() > 0.12).lower()});")
w(f"SELECT setval('spatial.ore_seam_id_seq', {seam_id});")
w("")

# --- overburden dumps ------------------------------------------------------
# External dumps creeping outside the sanctioned lease are common, expensive,
# and invisible to any system that is not spatial.
w("-- overburden dumps")
dump_mines = [M for M in mines if M["mine_type"] in ("Opencast", "Mixed")]
outside_ids = set(m["id"] for m in rng.sample(dump_mines, min(DUMPS_OUTSIDE, len(dump_mines))))
dump_id = 0
dump_notes = []
for M in dump_mines:
    n_dumps = rng.randint(1, 3)
    for k in range(n_dumps):
        dump_id += 1
        push_out = (M["id"] in outside_ids and k == 0)
        if push_out:
            # centred at 1.15R with radius 0.30R -> spans 0.85R..1.45R,
            # against a boundary reaching at most 1.28R.
            ang = rng.uniform(0, 2 * math.pi)
            dlat, dlon = m_to_deg(M["radius"] * 1.15, M["clat"])
            pts = make_ring(M["clat"] + dlat * math.sin(ang),
                            M["clon"] + dlon * math.cos(ang),
                            M["radius"] * 0.30, 8, rng)
            dtype = "External"
            dump_notes.append((M["id"], M["mine_code"], M["mine_name"]))
        else:
            ang = rng.uniform(0, 2 * math.pi)
            dlat, dlon = m_to_deg(M["radius"] * 0.15, M["clat"])
            pts = make_ring(M["clat"] + dlat * math.sin(ang),
                            M["clon"] + dlon * math.cos(ang),
                            M["radius"] * 0.18, 8, rng)
            dtype = rng.choice(["Internal", "Backfilled", "External"])
        dump_name = "{}-Dump-{}".format(M["area_code"], k + 1)
        w(f"INSERT INTO spatial.ob_dump "
          f"(id, mine_id, dump_name, geom, dump_type, volume_mcum, height_m, slope_deg, "
          f"stability, reclaimed, surveyed_on) VALUES "
          f"({dump_id}, {M['id']}, {q(dump_name)}, "
          f"{geom(wkt_polygon(pts))}, {q(dtype)}, {round(rng.uniform(0.8, 42.0), 3)}, "
          f"{round(rng.uniform(18, 92), 2)}, {round(rng.uniform(22, 38), 2)}, "
          f"{q(rng.choice(['Stable', 'Stable', 'Monitored', 'At Risk']))}, "
          f"{str(rng.random() < 0.22).lower()}, "
          f"{q(TODAY - timedelta(days=rng.randint(30, 400)))});")
w(f"SELECT setval('spatial.ob_dump_id_seq', {dump_id});")
w("")

# --- subsidence zones ------------------------------------------------------
w("-- subsidence zones over underground workings")
ug_mines = [M for M in mines if M["mine_type"] in ("Underground", "Mixed")]
subs_id = 0
subs_hosts = []
for M in ug_mines:
    if rng.random() < 0.55:
        subs_id += 1
        dlat, dlon = m_to_deg(M["radius"] * rng.uniform(-0.2, 0.2), M["clat"])
        slat, slon = M["clat"] + dlat, M["clon"] + dlon
        pts = make_ring(slat, slon, M["radius"] * rng.uniform(0.6, 0.95), 9, rng)
        risk = rng.choice(["Low", "Moderate", "Moderate", "High"])
        subs_hosts.append((M, slat, slon, M["radius"] * 0.75, subs_id, risk))
        w(f"INSERT INTO spatial.subsidence_zone "
          f"(id, mine_id, geom, max_subsidence_m, risk_level, monitored_since, last_survey) "
          f"VALUES ({subs_id}, {M['id']}, {geom(wkt_polygon(pts))}, "
          f"{round(rng.uniform(0.05, 2.4), 3)}, {q(risk)}, "
          f"{q(TODAY - timedelta(days=rng.randint(400, 2200)))}, "
          f"{q(TODAY - timedelta(days=rng.randint(20, 200)))});")
w(f"SELECT setval('spatial.subsidence_zone_id_seq', {max(subs_id, 1)});")
w("")

# --- prospect block placement ----------------------------------------------
# Placed BEFORE the reference layers so some forest, eco-sensitive zones and
# villages can be seated on top of them: a prospect with no constraints on it
# is not a test of anything, and in the Godavari valley there is no such thing.
blocks = []
weighted_archetypes = []
for a in BLOCK_ARCHETYPES:
    weighted_archetypes.extend([a] * a[5])       # a[5] is the weight

on_lease = set(rng.sample(range(N_BLOCKS), BLOCKS_ON_LEASE))
for bid_ in range(N_BLOCKS):
    # A prospect belongs to a field, and therefore to a mineral. Undeveloped
    # ground in the Sukinda valley is chromite ground; it is not a coal
    # prospect that happens to be nearby.
    BF = rng.choice(field_pool)
    b_area_id, aname, acode = rng.choice(BF["areas"])
    b_district = rng.choice(BF["districts"])
    b_dcode = [c for c, i in district_by_code.items() if i == b_district][0]
    alat, alon = DISTRICT_POS[b_dcode]
    arch = rng.choice(weighted_archetypes)
    radius = rng.uniform(900, 2600)

    clat = clon = None
    if bid_ in on_lease:
        # Deliberately sits partly on ground already granted — a real and
        # expensive finding when a prospect is worked up in ignorance of it.
        host = rng.choice(mines)
        dlat, dlon = m_to_deg((host["radius"] + radius) * 0.72, host["clat"])
        ang = rng.uniform(0, 2 * math.pi)
        clat = host["clat"] + dlat * math.sin(ang)
        clon = host["clon"] + dlon * math.cos(ang)
        b_area_id = host["area_id"]
        acode = host["area_code"]
        b_district = host["district_id"]
        BF = next(f for f in field_rows if f["id"] == host["field_id"])
    else:
        for attempt in range(300):
            off_lat, off_lon = m_to_deg(rng.uniform(-26000, 26000), alat)
            cand_lat = alat + off_lat * rng.uniform(-1, 1)
            cand_lon = alon + off_lon * rng.uniform(-1, 1)
            ok = True
            for other in mines:
                dlat_m = (cand_lat - other["clat"]) * 110574.0
                dlon_m = ((cand_lon - other["clon"]) * 111320.0
                          * math.cos(math.radians(cand_lat)))
                if math.hypot(dlat_m, dlon_m) < (radius + other["radius"]) * 1.30:
                    ok = False
                    break
            if ok:
                for ob in blocks:                       # and clear of each other
                    dlat_m = (cand_lat - ob["clat"]) * 110574.0
                    dlon_m = ((cand_lon - ob["clon"]) * 111320.0
                              * math.cos(math.radians(cand_lat)))
                    if math.hypot(dlat_m, dlon_m) < (radius + ob["radius"]) * 1.20:
                        ok = False
                        break
            if ok:
                clat, clon = cand_lat, cand_lon
                break
        if clat is None:
            off_lat, off_lon = m_to_deg(rng.uniform(-26000, 26000), alat)
            clat = alat + off_lat * rng.uniform(-1, 1)
            clon = alon + off_lon * rng.uniform(-1, 1)
            radius *= 0.5

    pts = make_ring(clat, clon, radius, rng.randint(7, 11), rng,
                    rad_lo=0.82, rad_hi=1.18)
    blocks.append({
        "id": bid_ + 1,
        "code": f"{acode}-PB-{bid_ + 1:02d}",
        "name": f"{rng.choice(VILLAGE_NAMES)} Prospect",
        "area_id": b_area_id,
        "district_id": b_district,
        "mineral": BF["mineral"],
        "mineral_id": BF["mineral_id"],
        "clat": clat, "clon": clon, "radius": radius,
        "pts": pts,
        "arch": arch,
        "spacing": rng.choice(BH_SPACINGS),
        "on_lease": bid_ in on_lease,
    })

# --- reference layers ------------------------------------------------------
# Deliberately seat some of these on top of mines so buffer, proximity and
# encroachment analysis has something real to find during the demo.
w("-- reference layers (forest, eco-sensitive, water bodies, habitation, railway)")
rid = 0
forest_hosts = rng.sample(mines, 14)
forest_geoms = {}
for i, M in enumerate(forest_hosts):
    rid += 1
    dlat, dlon = m_to_deg(M["radius"] * 0.80, M["clat"])
    flat, flon = M["clat"] + dlat, M["clon"] + dlon * 0.5
    pts = make_ring(flat, flon, M["radius"] * 0.62, 9, rng,
                    rad_lo=0.85, rad_hi=1.15)
    forest_geoms[M["id"]] = (flat, flon, M["radius"] * 0.62)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('forest')}, {q(f'Reserved Forest Block {i + 1}')}, "
      f"{geom(wkt_polygon(pts))}, {q('Forest Dept (synthetic)')}, false);")

eco_hosts = rng.sample(mines, 7)
for i, M in enumerate(eco_hosts):
    rid += 1
    dlat, dlon = m_to_deg(M["radius"] * 0.95, M["clat"])
    pts = make_ring(M["clat"] - dlat, M["clon"], M["radius"] * 0.55, 8, rng,
                    rad_lo=0.85, rad_hi=1.15)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('eco_sensitive')}, {q(f'Eco-Sensitive Zone {i + 1}')}, "
      f"{geom(wkt_polygon(pts))}, {q('MoEFCC (synthetic)')}, true);")

water_hosts = rng.sample(mines, 9)
for i, M in enumerate(water_hosts):
    rid += 1
    dlat, dlon = m_to_deg(M["radius"] * 1.05, M["clat"])
    pts = make_ring(M["clat"], M["clon"] + dlon, M["radius"] * 0.5, 7, rng,
                    rad_lo=0.85, rad_hi=1.15)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('water_body')}, {q(f'Tank / Stream Reserve {i + 1}')}, "
      f"{geom(wkt_polygon(pts))}, {q('Irrigation Dept (synthetic)')}, false);")

# Habitation. Planted inside subsidence zones so the public-safety view has
# real geometry to report rather than an empty table.
hab_notes = []
n_hab = 0
for (M, slat, slon, srad, sid, risk) in subs_hosts:
    n_hab += 1
    rid += 1
    inside = n_hab <= 4
    if inside:
        dlat, dlon = m_to_deg(srad * 0.25, slat)
        hlat, hlon = slat + dlat * rng.uniform(-0.5, 0.5), slon + dlon * rng.uniform(-0.5, 0.5)
        hab_notes.append((M["id"], M["mine_code"], risk))
    else:
        dlat, dlon = m_to_deg(srad * 2.6, slat)
        hlat, hlon = slat + dlat, slon + dlon * 0.4
    pts = make_ring(hlat, hlon, srad * 0.28, 7, rng)
    pop = rng.randrange(700, 12000, 100)
    vname = village_name_by_id[M["village_id"]]
    w(f"INSERT INTO spatial.reference_layer "
      f"(id, layer_type, name, geom, source, is_sensitive, attributes) VALUES "
      f"({rid}, {q('habitation')}, {q(f'{vname} (habitation)')}, "
      f"{geom(wkt_polygon(pts))}, {q('Revenue Dept (synthetic)')}, false, "
      f"'{{\"population\": {pop}}}'::jsonb);")
# Constraints seated on prospect blocks. Without these every prospect scores
# as freely mineable, which is the one answer that is never true.
for i, B in enumerate(rng.sample(blocks, 9)):
    rid += 1
    dlat, dlon = m_to_deg(B["radius"] * 0.55, B["clat"])
    ang = rng.uniform(0, 2 * math.pi)
    pts = make_ring(B["clat"] + dlat * math.sin(ang), B["clon"] + dlon * math.cos(ang),
                    B["radius"] * rng.uniform(0.5, 0.85), 9, rng,
                    rad_lo=0.85, rad_hi=1.15)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('forest')}, {q(f'Protected Forest {i + 1}')}, "
      f"{geom(wkt_polygon(pts))}, {q('Forest Dept (synthetic)')}, false);")

for i, B in enumerate(rng.sample(blocks, 5)):
    rid += 1
    dlat, dlon = m_to_deg(B["radius"] * 0.6, B["clat"])
    ang = rng.uniform(0, 2 * math.pi)
    pts = make_ring(B["clat"] + dlat * math.sin(ang), B["clon"] + dlon * math.cos(ang),
                    B["radius"] * rng.uniform(0.35, 0.6), 8, rng,
                    rad_lo=0.85, rad_hi=1.15)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('eco_sensitive')}, {q(f'Wildlife Corridor {i + 1}')}, "
      f"{geom(wkt_polygon(pts))}, {q('MoEFCC (synthetic)')}, true);")

for i, B in enumerate(rng.sample(blocks, 7)):
    rid += 1
    dlat, dlon = m_to_deg(B["radius"] * 0.5, B["clat"])
    ang = rng.uniform(0, 2 * math.pi)
    pts = make_ring(B["clat"] + dlat * math.sin(ang), B["clon"] + dlon * math.cos(ang),
                    B["radius"] * rng.uniform(0.16, 0.3), 7, rng,
                    rad_lo=0.85, rad_hi=1.15)
    pop = rng.randrange(500, 7000, 50)
    w(f"INSERT INTO spatial.reference_layer "
      f"(id, layer_type, name, geom, source, is_sensitive, attributes) VALUES "
      f"({rid}, {q('habitation')}, {q(rng.choice(VILLAGE_NAMES) + ' (habitation)')}, "
      f"{geom(wkt_polygon(pts))}, {q('Revenue Dept (synthetic)')}, false, "
      f"'{{\"population\": {pop}}}'::jsonb);")

for i, B in enumerate(rng.sample(blocks, 5)):
    rid += 1
    dlat, dlon = m_to_deg(B["radius"] * 0.7, B["clat"])
    ang = rng.uniform(0, 2 * math.pi)
    pts = make_ring(B["clat"] + dlat * math.sin(ang), B["clon"] + dlon * math.cos(ang),
                    B["radius"] * rng.uniform(0.2, 0.4), 7, rng,
                    rad_lo=0.85, rad_hi=1.15)
    w(f"INSERT INTO spatial.reference_layer (id, layer_type, name, geom, source, is_sensitive) "
      f"VALUES ({rid}, {q('water_body')}, {q(f'Stream Reserve {i + 20}')}, "
      f"{geom(wkt_polygon(pts))}, {q('Irrigation Dept (synthetic)')}, false);")

w(f"SELECT setval('spatial.reference_layer_id_seq', {rid});")
w("")

# --- forest diversion ------------------------------------------------------
# Stage-II covers only part of the forest land inside the lease for most of
# these, and a few have nothing on record at all. Both show up in
# spatial.v_forest_violation with the undiverted area computed in hectares.
w("-- Forest (Conservation) Act diversion orders")
fdiv_id = 0
fdiv_notes = []
forest_host_ids = [M["id"] for M in forest_hosts]
no_diversion = set(rng.sample(forest_host_ids, 4))
for M in forest_hosts:
    if M["id"] in no_diversion:
        fdiv_notes.append((M["id"], M["mine_code"], "no Stage-II on record"))
        continue
    flat, flon, frad = forest_geoms[M["id"]]
    # diversion polygon deliberately smaller than the forest-in-lease area
    fdiv_id += 1
    pts = make_ring((M["clat"] + flat) / 2, (M["clon"] + flon) / 2,
                    M["radius"] * 0.30, 8, rng, rad_lo=0.9, rad_hi=1.1)
    div_ha = round(ring_area_ha(pts, M["clat"]), 2)
    stage = "Stage-II" if rng.random() < 0.8 else "Stage-I"
    if stage == "Stage-II":
        fdiv_notes.append((M["id"], M["mine_code"], f"Stage-II covers {div_ha} ha only"))
    else:
        fdiv_notes.append((M["id"], M["mine_code"], "Stage-I only, Stage-II pending"))
    proposal_no = "FP/TG/CMIN/{}/2021".format(40000 + M["id"])
    w(f"INSERT INTO spatial.forest_diversion "
      f"(id, mine_id, proposal_no, geom, stage, diverted_ha, approved_on, ca_land_ha) VALUES "
      f"({fdiv_id}, {M['id']}, {q(proposal_no)}, "
      f"{geom(wkt_polygon(pts))}, {q(stage)}, {div_ha}, "
      f"{q(TODAY - timedelta(days=rng.randint(700, 3000)))}, {round(div_ha * 1.0, 2)});")
w(f"SELECT setval('spatial.forest_diversion_id_seq', {max(fdiv_id, 1)});")
w("")

# --- exploration: prospect blocks and boreholes -----------------------------
w("-- prospect blocks (delineated, not yet leased)")
for B in blocks:
    gids_b = grades_by_mineral[B["mineral_id"]]
    qlo, qhi = quality_range(gids_b, grade_row)
    span = qhi - qlo
    B["base_quality"] = qlo + span * rng.uniform(0.18, 0.85)
    B["grade_ids"] = gids_b
    w(f"INSERT INTO exploration.prospect_block "
      f"(id, block_code, name, geom, mineral_id, area_id, district_id, "
      f"delineated_on, source) VALUES "
      f"({B['id']}, {q(B['code'])}, {q(B['name'])}, {geom(wkt_polygon(B['pts']))}, "
      f"{B['mineral_id']}, {B['area_id']}, {B['district_id']}, "
      f"{q(TODAY - timedelta(days=rng.randint(300, 4000)))}, "
      f"{q(rng.choice(['GSI', 'CMPDI', 'State DGM']))});")
w(f"SELECT setval('exploration.prospect_block_id_seq', {len(blocks)});")
w("")

w("-- exploration boreholes and seam intercepts")
bh_id = 0
bs_id = 0
block_stats = []
for B in blocks:
    name, d_lo, d_hi, c_lo, c_hi, _wt = B["arch"]
    step = B["spacing"]
    lim = B["radius"] * 0.75
    grid = []
    n = max(1, int(lim // step))
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            x, y = i * step, j * step
            if math.hypot(x, y) <= lim:
                grid.append((x, y))
    # Cap the row count by thinning the grid uniformly. The confidence category
    # is derived downstream from where the boreholes ACTUALLY are, never from
    # the spacing we intended, so thinning stays honest.
    if len(grid) > 34:
        stride = math.ceil(len(grid) / 34)
        grid = grid[::stride]
    if not grid:
        grid = [(0.0, 0.0)]

    ore_bh = 0
    for k, (gx, gy) in enumerate(grid):
        bh_id += 1
        jx = gx + rng.uniform(-step * 0.12, step * 0.12)
        jy = gy + rng.uniform(-step * 0.12, step * 0.12)
        dlat, dlon = m_to_deg(1.0, B["clat"])
        blat = B["clat"] + jy * dlat
        blon = B["clon"] + jx * dlon

        bh_code = "{}-BH{:03d}".format(B["code"], k + 1)
        barren = rng.random() < 0.12
        first_depth = rng.uniform(d_lo, d_hi)
        if barren:
            total_depth = round(first_depth * rng.uniform(1.05, 1.4), 2)
            w(f"INSERT INTO exploration.borehole "
              f"(id, bh_code, block_id, geom, collar_rl_m, total_depth_m, drilled_on, "
              f"agency, mineralised) VALUES "
              f"({bh_id}, {q(bh_code)}, "
              f"{B['id']}, {geom(f'POINT({blon:.7f} {blat:.7f})')}, "
              f"{round(rng.uniform(90, 320), 2)}, {total_depth}, "
              f"{q(TODAY - timedelta(days=rng.randint(200, 3600)))}, "
              f"{q(rng.choice(['GSI', 'CMPDI', 'State DGM']))}, false);")
            continue

        ore_bh += 1
        n_seams = rng.randint(1, 4)
        net_coal = rng.uniform(c_lo, c_hi)
        # split the net thickness across the seams, thickest on top
        parts = sorted([rng.random() for _ in range(n_seams)], reverse=True)
        tot = sum(parts) or 1.0
        thicknesses = [max(0.4, round(net_coal * p / tot, 2)) for p in parts]

        seams = []
        depth = first_depth
        for si, th in enumerate(thicknesses):
            seams.append((SEAM_NAMES[(bh_id + si) % len(SEAM_NAMES)], round(depth, 2),
                          round(depth + th, 2), th))
            depth += th + rng.uniform(8, 60)          # parting
        total_depth = round(depth + rng.uniform(10, 60), 2)

        w(f"INSERT INTO exploration.borehole "
          f"(id, bh_code, block_id, geom, collar_rl_m, total_depth_m, drilled_on, "
          f"agency, mineralised) VALUES "
          f"({bh_id}, {q(bh_code)}, "
          f"{B['id']}, {geom(f'POINT({blon:.7f} {blat:.7f})')}, "
          f"{round(rng.uniform(90, 320), 2)}, {total_depth}, "
          f"{q(TODAY - timedelta(days=rng.randint(200, 3600)))}, "
          f"{q(rng.choice(['GSI', 'CMPDI', 'State DGM']))}, true);")

        for (sname, fr, to, th) in seams:
            bs_id += 1
            gids_b = B["grade_ids"]
            qlo_b, qhi_b = quality_range(gids_b, grade_row)
            jitter = (qhi_b - qlo_b) * 0.09
            gcv = max(qlo_b, min(qhi_b, B["base_quality"] + rng.uniform(-jitter, jitter)))
            gcv = round(gcv, 2)
            gid = grade_for_quality(gids_b, grade_row, gcv)
            workable = th >= 0.6
            w(f"INSERT INTO exploration.borehole_seam "
              f"(id, borehole_id, seam_name, from_depth_m, to_depth_m, thickness_m, "
              f"gcv, grade_id, workable) VALUES "
              f"({bs_id}, {bh_id}, {q(sname)}, {fr}, {to}, {th}, {gcv}, {gid}, "
              f"{str(workable).lower()});")

    block_stats.append((B["code"], name, len(grid), ore_bh, B["spacing"],
                        B["on_lease"]))
w(f"SELECT setval('exploration.borehole_id_seq', {max(bh_id, 1)});")
w(f"SELECT setval('exploration.borehole_seam_id_seq', {max(bs_id, 1)});")
w("")

# --- DGPS surveys ----------------------------------------------------------
w("-- DGPS survey point sets")
sid = 0
for M in mines:
    if rng.random() < 0.5:
        sid += 1
        pts = [(x, y, z) for x, y, z in M["pts"][:-1]]
        w(f"INSERT INTO spatial.dgps_survey (id, mine_id, surveyed_on, geom, accuracy_m, surveyor) "
          f"VALUES ({sid}, {M['id']}, {q(TODAY - timedelta(days=rng.randint(30, 900)))}, "
          f"{geom(wkt_multipoint_z(pts))}, {round(rng.uniform(0.05, 0.4), 3)}, "
          f"{q('Survey Wing')});")
w(f"SELECT setval('spatial.dgps_survey_id_seq', {max(sid, 1)});")
w("")

# --- production, despatch, grade analysis ---------------------------------
# Coal and overburden are reported together because their ratio is a physical
# property of the pit. The planted anomalies collapse that ratio: the reported
# coal is not supported by the rock actually moved.
w("-- monthly production returns, despatches and third-party grade analyses")

active = [M for M in mines if M["status"] in ("Producing", "Developing", "Suspended")]
oc_active = [M for M in active if M["mine_type"] in ("Opencast", "Mixed")]
strip_anomaly_ids = set(m["id"] for m in
                        rng.sample(oc_active, min(STRIPPING_ANOMALIES, len(oc_active))))
# Only mines whose declared grade is not already the top band can slip upward —
# sampling without that filter silently plants fewer cases than it reports.
slippage_pool = [
    M for M in active
    if M["status"] == "Producing"
    and grades_by_mineral[M["mineral_id"]].index(M["primary_grade"]) > 0]
slippage_ids = set(m["id"] for m in
                   rng.sample(slippage_pool, min(GRADE_SLIPPAGE_MINES, len(slippage_pool))))

prod_id = 0
desp_id = 0
ga_id = 0
strip_notes = []
slip_notes = []

for M in active:
    monthly_base = M["capacity"] * 1_000_000 / 12.0 * M["out_factor"]

    anomaly_month = rng.randint(13, 22) if M["id"] in strip_anomaly_ids else None
    slip_months = set(rng.sample(range(6, N_MONTHS), 5)) if M["id"] in slippage_ids else set()
    stock = monthly_base * rng.uniform(0.10, 0.35)

    for idx, (y, mo) in enumerate(MONTHS):
        start = date(y, mo, 1)
        nxt = date(y + (mo // 12), (mo % 12) + 1, 1)
        end = nxt - timedelta(days=1)

        # Monsoon dip — coal output really does fall Jul-Sep in the Godavari valley.
        seasonal = 1.0 - 0.22 * math.exp(-((mo - 8) ** 2) / 3.0)
        coal = monthly_base * seasonal * rng.uniform(0.80, 1.16)

        if M["base_sr"]:
            sr = M["base_sr"] * rng.uniform(0.90, 1.12)
            if anomaly_month is not None and idx == anomaly_month:
                # coal reported far beyond what the moved overburden supports
                inflate = rng.uniform(2.4, 3.6)
                coal *= inflate
                strip_notes.append((M["id"], M["mine_code"], M["mine_name"],
                                    start.isoformat(), round(inflate, 2)))
            ob = coal * sr
            if anomaly_month is not None and idx == anomaly_month:
                ob = ob / inflate      # OB stays at its normal level
        else:
            ob = 0.0

        washed = round(coal * rng.uniform(0.55, 0.78), 2) if rng.random() < 0.35 else None
        despatched = coal * rng.uniform(0.88, 1.06)
        stock = max(0.0, stock + coal - despatched)

        prod_id += 1
        washed_sql = "NULL" if washed is None else str(washed)
        w(f"INSERT INTO operations.production_period "
          f"(id, mine_id, period_start, period_end, rom_tonne, ob_removed_cum, "
          f"beneficiated_tonne, closing_stock_t, working_days, entry_mode) VALUES "
          f"({prod_id}, {M['id']}, {q(start)}, {q(end)}, {round(coal, 2)}, {round(ob, 2)}, "
          f"{washed_sql}, {round(stock, 2)}, {rng.randint(22, 31)}, "
          f"{q(rng.choice(['form', 'bulk_upload', 'api']))});")

        # two despatch consignments per month
        if M["status"] != "Developing":
            split = rng.uniform(0.45, 0.65)
            for part in (split, 1 - split):
                desp_id += 1
                d_date = start + timedelta(days=rng.randint(3, 26))
                d_grade = rng.choice(M["grades"])
                d_mode = rng.choice(DESPATCH_MODES)
                d_dest = rng.choice(DESTINATIONS)
                d_cons = rng.choice(CONSUMERS)
                w(f"INSERT INTO operations.despatch "
                  f"(id, mine_id, despatch_date, quantity_t, grade_id, mode, destination, "
                  f"consumer_type, permit_no) VALUES "
                  f"({desp_id}, {M['id']}, {q(d_date)}, {round(despatched * part, 2)}, "
                  f"{d_grade}, {q(d_mode)}, {q(d_dest)}, {q(d_cons)}, "
                  f"{q('PMT-%07d' % desp_id)});")

        # third-party grade sampling
        if M["status"] == "Producing":
            ga_id += 1
            dg = M["primary_grade"]
            gids_m = grades_by_mineral[M["mineral_id"]]
            pos = gids_m.index(dg)
            _c, lo, hi, _p, _mid = grade_row[dg]
            # Bands are listed best-first per mineral, so the NEXT better band
            # is the previous entry. Slipping means the assay lands there.
            if idx in slip_months and pos > 0:
                up = grade_row[gids_m[pos - 1]]
                gcv = round(rng.uniform(up[1], up[2]), 2)
                slip_notes.append((M["id"], M["mine_code"], _c, up[0]))
            else:
                gcv = round(rng.uniform(lo, hi), 2)
            s_date = start + timedelta(days=rng.randint(5, 25))
            s_lab = rng.choice(LABS)
            w(f"INSERT INTO operations.grade_analysis "
              f"(id, mine_id, sampled_on, declared_grade_id, assayed_value, sample_ref, lab) "
              f"VALUES ({ga_id}, {M['id']}, {q(s_date)}, {dg}, {gcv}, "
              f"{q('SMP-%07d' % ga_id)}, {q(s_lab)});")

w(f"SELECT setval('operations.production_period_id_seq', {prod_id});")
w(f"SELECT setval('operations.despatch_id_seq', {max(desp_id, 1)});")
w(f"SELECT setval('operations.grade_analysis_id_seq', {max(ga_id, 1)});")
w("")

# --- safety incidents ------------------------------------------------------
w("-- DGMS-reportable safety incidents")
w(f"""
INSERT INTO operations.safety_incident
    (mine_id, occurred_on, category, severity, description, dgms_ref, closed)
SELECT m.id,
       DATE '{TODAY.isoformat()}' - ((m.id * 7) % 900)::int,
       CASE (m.id % 5)
         WHEN 0 THEN 'Roof Fall'
         WHEN 1 THEN 'Dump Slide'
         WHEN 2 THEN 'HEMM'
         WHEN 3 THEN 'Inundation'
         ELSE 'Fire' END,
       CASE WHEN m.id % 11 = 0 THEN 'Fatal'
            WHEN m.id % 4 = 0 THEN 'Serious'
            ELSE 'Reportable' END,
       'Synthetic incident record for demonstration',
       'DGMS/' || LPAD(m.id::text, 5, '0') || '/2025',
       (m.id % 3 <> 0)
FROM mine_master.mine m
WHERE m.id % 6 = 0;
""")
w("")

# --- royalty demands (AD VALOREM) + payments -------------------------------
# Coal royalty is a percentage of the notified price of the declared grade,
# plus DMF and NMET as percentages of royalty, plus a flat per-tonne cess.
# A flat rate-per-tonne model cannot represent this, and cannot represent
# grade slippage either.
w("-- quarterly royalty demands, charged the way each mineral actually is:")
w("-- ad valorem on the notified price of the declared band, or a flat rate")
w("-- per unit. DMF and NMET ride on royalty; the per-unit cess is coal-only.")
w("""
INSERT INTO revenue.royalty_demand
    (mine_id, period_start, period_end, quantity_t, grade_id, basic_price, royalty_pct,
     royalty_amount, dmf_amount, nmet_amount, cess_amount, total_due, due_date)
SELECT
    p.mine_id,
    date_trunc('quarter', p.period_start)::date,
    (date_trunc('quarter', p.period_start) + interval '3 months - 1 day')::date,
    SUM(p.rom_tonne),
    mg.grade_id,
    cg.basic_price,
    COALESCE(mn.royalty_pct, 0),
    -- royalty
    ROUND(CASE WHEN mn.royalty_basis = 'ad_valorem'
               THEN SUM(p.rom_tonne) * cg.basic_price * mn.royalty_pct / 100.0
               ELSE SUM(p.rom_tonne) * mn.royalty_rate END, 2),
    -- DMF, a percentage of royalty
    ROUND(CASE WHEN mn.royalty_basis = 'ad_valorem'
               THEN SUM(p.rom_tonne) * cg.basic_price * mn.royalty_pct / 100.0
               ELSE SUM(p.rom_tonne) * mn.royalty_rate END
          * mn.dmf_pct / 100.0, 2),
    -- NMET, likewise
    ROUND(CASE WHEN mn.royalty_basis = 'ad_valorem'
               THEN SUM(p.rom_tonne) * cg.basic_price * mn.royalty_pct / 100.0
               ELSE SUM(p.rom_tonne) * mn.royalty_rate END
          * mn.nmet_pct / 100.0, 2),
    ROUND(SUM(p.rom_tonne) * mn.cess_per_unit, 2),
    ROUND(
        (CASE WHEN mn.royalty_basis = 'ad_valorem'
              THEN SUM(p.rom_tonne) * cg.basic_price * mn.royalty_pct / 100.0
              ELSE SUM(p.rom_tonne) * mn.royalty_rate END)
        * (1 + mn.dmf_pct / 100.0 + mn.nmet_pct / 100.0)
        + SUM(p.rom_tonne) * mn.cess_per_unit, 2),
    (date_trunc('quarter', p.period_start) + interval '4 months')::date
FROM operations.production_period p
JOIN mine_master.mine m        ON m.id = p.mine_id
JOIN mine_master.mineral mn    ON mn.id = m.mineral_id
JOIN mine_master.mine_grade mg ON mg.mine_id = p.mine_id AND mg.is_primary
JOIN mine_master.mineral_grade cg ON cg.id = mg.grade_id
GROUP BY p.mine_id, date_trunc('quarter', p.period_start), mg.grade_id,
         cg.basic_price, mn.royalty_basis, mn.royalty_pct, mn.royalty_rate,
         mn.dmf_pct, mn.nmet_pct, mn.cess_per_unit
ORDER BY p.mine_id, date_trunc('quarter', p.period_start);
""")

w("""
-- Deterministic payment allocation: hash-bucketed so reruns are identical.
-- ~64% paid in full, ~19% partial, ~17% with no payment row at all.
INSERT INTO revenue.payment (demand_id, paid_amount, paid_on, txn_ref)
SELECT
    d.id,
    CASE WHEN bucket < 64 THEN d.total_due
         ELSE ROUND(d.total_due * 0.42, 2) END,
    d.due_date - ((bucket % 25))::int,
    'TXN-' || LPAD(d.id::text, 8, '0')
FROM (
    SELECT d.*, (('x' || substr(md5(d.id::text), 1, 8))::bit(32)::bigint % 100) AS bucket
    FROM revenue.royalty_demand d
) d
WHERE bucket < 83;
""")
w("")

# --- penalties -------------------------------------------------------------
w("-- penalties on a subset")
w(f"""
INSERT INTO revenue.penalty (mine_id, reason, amount, levied_on, paid)
SELECT m.id,
       CASE (m.id % 4)
         WHEN 0 THEN 'Production in excess of rated capacity'
         WHEN 1 THEN 'Overburden dump beyond sanctioned lease boundary'
         WHEN 2 THEN 'Delayed submission of monthly return'
         ELSE 'Grade declared below third-party analysis' END,
       ROUND((85000 + (m.id % 23) * 17500)::numeric, 2),
       DATE '{TODAY.isoformat()}' - ((m.id % 120))::int,
       (m.id % 4 = 0)
FROM mine_master.mine m
WHERE m.id % 7 = 0;
""")
w("")

# --- documents -------------------------------------------------------------
w("-- documents, their page text, and the fields a reader would pull from them")
DOC_CATEGORIES = [
    "Mining Lease Deed", "Approved Mining Plan", "Environmental Clearance",
    "Consent to Operate", "Forest Clearance", "DGPS Survey Report",
    "Mine Closure Plan", "DGMS Permission",
]
DATED = {"Environmental Clearance", "Consent to Operate", "Forest Clearance"}

# Mines whose paperwork disagrees with the master record. This is the point of
# holding document text at all: a file that contradicts the database is a
# finding, and nobody knows it exists until the two are compared.
mismatch_ids = set(rng.sample([M["id"] for M in mines], DOC_MISMATCHES))
mismatch_notes = []

doc_id = 0
page_id = 0
for M in mines:
    grade = grade_row[M["primary_grade"]]   # (code, qmin, qmax, price, mineral_id)
    n_seams = rng.randint(2, 4)

    # The figures the documents will state. Normally they match the master
    # record; for the planted mines they do not.
    doc_capacity = M["capacity"]
    doc_area = M["area_ha"]
    if M["id"] in mismatch_ids:
        which = rng.choice(["capacity", "area"])
        if which == "capacity":
            doc_capacity = round(M["capacity"] * rng.uniform(0.62, 0.80), 3)
            mismatch_notes.append((M["id"], M["mine_code"], "capacity",
                                   doc_capacity, M["capacity"]))
        else:
            doc_area = round(M["area_ha"] * rng.uniform(1.08, 1.22), 2)
            mismatch_notes.append((M["id"], M["mine_code"], "area",
                                   doc_area, M["area_ha"]))

    for cat in DOC_CATEGORIES:
        if (M["id"] + len(cat)) % 3 == 0:
            continue
        doc_id += 1
        valid_until = (M["grant"] + timedelta(days=2000 + (M["id"] % 900))
                       if cat in DATED else None)

        # Scanned older files have not all been through OCR yet. Roughly a
        # sixth are still waiting, and they contribute no searchable text.
        roll = rng.random()
        if roll < 0.45:
            ocr_status, engine, pages = "text_layer", None, rng.randint(1, 4)
        elif roll < 0.84:
            ocr_status, engine, pages = "ocr_complete", "PaddleOCR", rng.randint(2, 6)
        else:
            ocr_status, engine, pages = "ocr_required", None, rng.randint(2, 8)

        w(f"INSERT INTO documents.document "
          f"(id, mine_id, category, title, object_key, version, status, valid_until, "
          f"page_count, ocr_status, ocr_engine) VALUES "
          f"({doc_id}, {M['id']}, {q(cat)}, {q(cat + ' - ' + M['mine_code'])}, "
          f"{q('mines/' + M['system_id'] + '/' + cat.lower().replace(' ', '_') + '_v1.pdf')}, "
          f"1, {q('approved')}, "
          f"{q(valid_until) if valid_until else 'NULL'}, {pages}, "
          f"{q(ocr_status)}, {q(engine) if engine else 'NULL'});")

        if ocr_status == "ocr_required":
            # No text. The page rows still exist - the repository knows the
            # pages are there, it just cannot read them yet.
            for pno in range(1, pages + 1):
                page_id += 1
                w(f"INSERT INTO documents.document_page (id, document_id, page_no, text) "
                  f"VALUES ({page_id}, {doc_id}, {pno}, NULL);")
            continue

        body = document_text(cat, M, doc_capacity, doc_area, grade, n_seams,
                             valid_until, rng)
        for pno, text in enumerate(body, start=1):
            page_id += 1
            conf = round(rng.uniform(88.0, 99.4), 2) if ocr_status == "ocr_complete" else None
            w(f"INSERT INTO documents.document_page "
              f"(id, document_id, page_no, text, ocr_confidence) VALUES "
              f"({page_id}, {doc_id}, {pno}, {q(text)}, "
              f"{conf if conf is not None else 'NULL'});")

w(f"SELECT setval('documents.document_id_seq', {doc_id});")
w(f"SELECT setval('documents.document_page_id_seq', {max(page_id, 1)});")
w("")

# --- governance ------------------------------------------------------------
w("-- roles and demo users (RBAC demonstration)")
ROLES = [
    ("view_only",        "Read-only access to portal and dashboards"),
    ("data_entry",       "Production, despatch and grade data entry"),
    ("approver",         "Approves documents and spatial updates"),
    ("field_officer",    "Field inspection, jurisdiction-scoped"),
    ("area_officer",     "Area-level oversight and approvals"),
    ("executive",        "State-wide dashboards and MIS"),
    ("administrator",    "User, role and layer administration"),
    ("audit_officer",    "Audit log review and export"),
]
for i, (name, desc) in enumerate(ROLES, start=1):
    w(f"INSERT INTO governance.app_role (id, name, description) VALUES "
      f"({i}, {q(name)}, {q(desc)});")
w(f"SELECT setval('governance.app_role_id_seq', {len(ROLES)});")

DEMO_USERS = [
    ("field.officer", "K. Ramesh (Field Officer)",       4, 3,    5),
    ("area.officer",  "S. Anitha (Area Officer)",        5, 3,    5),
    ("executive",     "Dr. P. Venkat (Director)",        6, None, None),
    ("admin",         "System Administrator",            7, None, None),
    ("auditor",       "Audit Officer",                   8, None, None),
]
for i, (u, fn, r, d, a) in enumerate(DEMO_USERS, start=1):
    dv = "NULL" if d is None else str(d)
    av = "NULL" if a is None else str(a)
    w(f"INSERT INTO governance.app_user (id, username, full_name, role_id, district_id, area_id) "
      f"VALUES ({i}, {q(u)}, {q(fn)}, {r}, {dv}, {av});")
w(f"SELECT setval('governance.app_user_id_seq', {len(DEMO_USERS)});")
w("")

w("ANALYZE;")
w("")

# --- demo cheat sheet, embedded in the SQL as comments ---------------------
w("-- =====================================================================")
w("-- DEMO CHEAT SHEET (deterministic - these will not move between runs)")
w("-- =====================================================================")
w("-- Planted mine-on-mine boundary overlaps:")
for a, b in overlap_ids:
    w(f"--   mine {a} <-> mine {b}")
w("-- Planted stripping-ratio collapses (mine, code, month, coal inflated by):")
for mid_, code, name, mth, f in sorted(strip_notes):
    w(f"--   {mid_:>4}  {code:<18} {mth}  x{f}")
w("-- Planted grade slippage (mine, code, declared -> analysed):")
seen = set()
for mid_, code, dgc, agc in sorted(slip_notes):
    if mid_ in seen:
        continue
    seen.add(mid_)
    w(f"--   {mid_:>4}  {code:<18} {dgc} -> {agc}")
w("-- Planted OB dumps outside the sanctioned lease:")
for mid_, code, name in sorted(dump_notes):
    w(f"--   {mid_:>4}  {code:<18} {name}")
w("-- Planted document/master mismatches:")
for mid_, code, what, dv, mv in sorted(mismatch_notes):
    w(f"--   {mid_:>4}  {code:<18} {what}: document {dv} vs master {mv}")
w("-- Planted over-excavation (surveyed void exceeds the returns):")
for mid_, code, f in sorted(over_notes):
    w(f"--   {mid_:>4}  {code:<18} void x{f} of accounted")
w("-- Planted pits beyond the sanctioned boundary:")
for mid_, code, name in sorted(pit_notes):
    w(f"--   {mid_:>4}  {code:<18} {name}")
w("-- Forest diversion status on forest-hosting mines:")
for mid_, code, note in sorted(fdiv_notes):
    w(f"--   {mid_:>4}  {code:<18} {note}")
w("-- Prospect blocks (archetype, boreholes, coal-bearing, grid spacing):")
for code, arch, nbh, ncoal, sp, onlease in sorted(block_stats):
    flag = "  PARTLY ON AN EXISTING LEASE" if onlease else ""
    w(f"--   {code:<14} {arch:<17} {nbh:>3} BH ({ncoal} coal-bearing) @ ~{sp} m{flag}")
w("-- Subsidence zones with habitation inside:")
for mid_, code, risk in sorted(hab_notes):
    w(f"--   {mid_:>4}  {code:<18} risk {risk}")
w("--")
w("-- Verify: SELECT * FROM spatial.v_mine_overlap ORDER BY overlap_ha DESC;")
w("--         SELECT * FROM spatial.v_stripping_anomaly ORDER BY ratio_of_median;")
w("--         SELECT * FROM revenue.v_grade_slippage ORDER BY price_gap_per_t DESC;")
w("--         SELECT * FROM spatial.v_dump_outside_lease ORDER BY outside_ha DESC;")
w("--         SELECT * FROM spatial.v_forest_violation ORDER BY undiverted_ha DESC;")
w("--         SELECT * FROM spatial.v_pit_beyond_boundary ORDER BY beyond_ha DESC;")
w("--         SELECT * FROM spatial.v_subsidence_exposure ORDER BY population DESC;")

OUT.parent.mkdir(parents=True, exist_ok=True)
# encoding= is load-bearing: see the module docstring.
OUT.write_text("\n".join(out) + "\n", encoding="utf-8")

print(f"wrote {OUT}")
print(f"  mines                    : {N_MINES}")
print(f"  boundaries               : {bid} ({VERSIONED_MINES} with version history)")
print(f"  working pits             : {pit_id}")
print(f"  coal seams               : {seam_id}")
print(f"  OB dumps                 : {dump_id}")
print(f"  subsidence zones         : {subs_id}")
print(f"  reference layers         : {rid}")
print(f"  forest diversion orders  : {fdiv_id}")
print(f"  production periods       : {prod_id}")
print(f"  despatch consignments    : {desp_id}")
print(f"  grade analyses           : {ga_id}")
print(f"  DGPS surveys             : {sid}")
print()
print(f"  planted boundary overlaps: {len(overlap_ids)} -> {overlap_ids}")
print(f"  planted stripping spikes : {len(strip_notes)}")
for mid_, code, name, mth, f in sorted(strip_notes):
    print(f"      mine {mid_:>4}  {code:<18} {mth}  coal x{f} on unchanged OB")
print(f"  planted grade slippage   : {len(set(s[0] for s in slip_notes))} mines")
print(f"  planted dumps outside    : {len(dump_notes)}")
print(f"  planted pits beyond      : {len(pit_notes)}")
print(f"  planted over-excavation  : {len(over_notes)}")
print(f"  documents                : {doc_id}  ({page_id} pages)")
print(f"  planted doc mismatches   : {len(mismatch_notes)}")
print(f"  habitation in subsidence : {len(hab_notes)}")
print()
print(f"  prospect blocks          : {len(blocks)}"
      f"  ({sum(1 for b in blocks if b['on_lease'])} partly on an existing lease)")
print(f"  exploration boreholes    : {bh_id}")
print(f"  seam intercepts          : {bs_id}")
arch_counts = {}
for _c, arch, *_ in block_stats:
    arch_counts[arch] = arch_counts.get(arch, 0) + 1
for a, n in sorted(arch_counts.items()):
    print(f"      {a:<18} {n}")
