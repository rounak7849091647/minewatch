#!/usr/bin/env python3
"""
CoalWatch preview server — runs the portal without Docker.

WHAT THIS IS. A standalone HTTP server that reads db/02_seed.sql directly,
computes the same analysis the PostGIS views compute, and serves the same API
contract as api/main.py. It also serves the built frontend, so the whole portal
runs from one process on one port with no database and no containers.

WHAT THIS IS NOT. It is not PostGIS, and running it proves nothing about
whether the real stack works. The schema, the views and the GeoServer
publication are still unverified until someone runs `docker compose up`. What
it does prove is the frontend, the API contract, the dataset, and every number
the demo puts on screen.

WHY THE NUMBERS SHOULD AGREE. Shapely and PostGIS are both thin wrappers over
GEOS, so ST_Intersection / ST_Difference / ST_Area here execute the same
predicates as they will in the database. Areas and distances are computed by
scaling degrees to metres about the local latitude rather than by a projected
CRS — accurate to well under a percent at these extents, but a reason to expect
hectare figures to differ from PostGIS in the third decimal, not a reason to
expect them to differ in the first.

    pip install shapely
    python data/preview_server.py --port 8000
    open http://localhost:8000
"""

import argparse
import hashlib
import json
import math
import mimetypes
import os
import re
import statistics
import sys
from datetime import date, datetime, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

try:
    from shapely import wkt as shapely_wkt
    from shapely.geometry import mapping
    from shapely.affinity import scale as shp_scale
    from shapely.ops import unary_union
    from shapely.geometry.base import BaseGeometry
    from shapely import STRtree
except ImportError:
    sys.exit("shapely is required:  pip install shapely")

ROOT = Path(__file__).resolve().parent.parent
SEED_SQL = ROOT / "db" / "02_seed.sql"
CHANGE_SQL = ROOT / "db" / "03_change_detection.sql"
DIST = ROOT / "web" / "dist"
# Drone orthophotos and purchased scenes, as Cloud-Optimized GeoTIFFs.
IMAGERY_DIR = ROOT / "data" / "imagery"

# The prospectivity verdict has exactly one definition, shared with the real
# API. Two implementations of a scoring rule drift, and the drift shows up in
# front of someone who is relying on the number.
sys.path.insert(0, str(ROOT / "api"))
import prospectivity as prosp  # noqa: E402
import extraction as extr  # noqa: E402
import ogc  # noqa: E402
import volumetry as vol  # noqa: E402
import notices  # noqa: E402
import worklist  # noqa: E402
import streetview  # noqa: E402
import grades as grade_rule  # noqa: E402
import watch  # noqa: E402
import cases as cases_mod  # noqa: E402
import objectstore  # noqa: E402
import intake  # noqa: E402
import returns as rtn  # noqa: E402
import royalty as royalty_rule  # noqa: E402
import exports as xp  # noqa: E402
import notify  # noqa: E402
import ocr  # noqa: E402
import case_store  # noqa: E402

TODAY = date(2026, 8, 6)

# The royalty constants that used to live here are gone, and their absence is
# the fix. They were coal's -- 14% ad valorem, 30% DMF, 2% NMET, 400/tonne
# cess -- and this file applied them to all ten minerals, four of which are
# charged a flat rate per tonne and nine of which owe no cess at all. Every
# rate now comes from mine_master.mineral, through api/royalty.py, which
# data/check_royalty.py holds to revenue.v_demand_basis on all 1107 seeded
# demands. A constant named for a quantity that varies per mineral is how
# this happened; there is nowhere left to put one.

# ==========================================================================
# SQL literal parsing
# ==========================================================================

INSERT_RE = re.compile(
    r"INSERT INTO (\w+\.\w+)\s*\(([^)]*?)\)\s*VALUES\s*\((.*?)\);",
    re.IGNORECASE | re.DOTALL)


def split_values(s):
    """Split a VALUES list on top-level commas, respecting quotes and parens."""
    out, buf, depth, in_str = [], [], 0, False
    i = 0
    while i < len(s):
        c = s[i]
        if in_str:
            if c == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    buf.append("''")
                    i += 2
                    continue
                in_str = False
            buf.append(c)
        else:
            if c == "'":
                in_str = True
                buf.append(c)
            elif c == "(":
                depth += 1
                buf.append(c)
            elif c == ")":
                depth -= 1
                buf.append(c)
            elif c == "," and depth == 0:
                out.append("".join(buf).strip())
                buf = []
            else:
                buf.append(c)
        i += 1
    if buf:
        out.append("".join(buf).strip())
    return out


GEOM_RE = re.compile(
    r"ST_SetSRID\(\s*ST_GeomFromText\('(.*?)'\)\s*,\s*\d+\s*\)",
    re.IGNORECASE | re.DOTALL)


def coerce(tok):
    tok = tok.strip()
    g = GEOM_RE.fullmatch(tok)
    if g:
        return shapely_wkt.loads(g.group(1))
    tok = re.sub(r"::\w+$", "", tok).strip()      # drop ::jsonb, ::int, ...
    if tok.upper() == "NULL":
        return None
    if tok.lower() == "true":
        return True
    if tok.lower() == "false":
        return False
    if tok.startswith("'") and tok.endswith("'"):
        return tok[1:-1].replace("''", "'")
    try:
        return int(tok)
    except ValueError:
        pass
    try:
        return float(tok)
    except ValueError:
        return tok


def load_seed():
    # Both files, in the order PostgreSQL applies them.
    sql = SEED_SQL.read_text(encoding="utf-8")
    if CHANGE_SQL.exists():
        sql += "\n" + CHANGE_SQL.read_text(encoding="utf-8")
    tables = {}
    for m in INSERT_RE.finditer(sql):
        table = m.group(1).lower()
        cols = [c.strip() for c in m.group(2).split(",")]
        vals = split_values(m.group(3))
        if len(vals) != len(cols):
            continue
        row = {c: coerce(v) for c, v in zip(cols, vals)}
        tables.setdefault(table, []).append(row)
    return tables


# ==========================================================================
# Metric helpers — degrees to metres about a local latitude
# ==========================================================================

MLAT = 110574.0


def mlon(lat):
    return 111320.0 * math.cos(math.radians(lat))


def to_m(geom, lat0):
    return shp_scale(geom, xfact=mlon(lat0), yfact=MLAT, origin=(0, 0, 0))


def from_m(geom, lat0):
    return shp_scale(geom, xfact=1.0 / mlon(lat0), yfact=1.0 / MLAT, origin=(0, 0, 0))


def lat_of(geom):
    return geom.centroid.y


def area_ha(geom, lat0=None):
    if geom is None or geom.is_empty:
        return 0.0
    lat0 = lat_of(geom) if lat0 is None else lat0
    return to_m(geom, lat0).area / 10000.0


def dist_m(a, b):
    lat0 = lat_of(a)
    return to_m(a, lat0).distance(to_m(b, lat0))


def polys_only(geom):
    """The ST_CollectionExtract(..., 3) guard: keep polygonal parts only."""
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom
    if geom.geom_type == "GeometryCollection":
        parts = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")]
        return unary_union(parts) if parts else None
    return None


def force2d(geom):
    if geom is None:
        return None
    if not geom.has_z:
        return geom
    return shapely_wkt.loads(shapely_wkt.dumps(geom, output_dimension=2))


def gj(geom):
    return mapping(geom) if isinstance(geom, BaseGeometry) else None


def r(v, n=2):
    return None if v is None else round(float(v), n)


_RELIEF_PATH = ROOT / "data" / "terrain_relief.json"

# --------------------------------------------------------------------------
# Measured terrain relief, for the uncertainty on a surveyed void.
# Produced by data/fetch_dem.py from Copernicus DEM GLO-30 over the real
# districts. Absent file means the uncertainty is simply not stated, never
# guessed at.
# --------------------------------------------------------------------------
_relief_cache = None


def _relief_for(district):
    global _relief_cache
    if _relief_cache is None:
        try:
            with open(_RELIEF_PATH, encoding="utf-8") as fh:
                _relief_cache = json.load(fh)
        except (OSError, ValueError):
            _relief_cache = {"districts": {}, "default_relief_m": None}
    d = _relief_cache.get("districts", {}).get(district)
    if d:
        return d["relief_median_m"], district
    return _relief_cache.get("default_relief_m"), None


def _now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso(v):
    return v.isoformat() if isinstance(v, date) else v


def as_date(v):
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


# ==========================================================================
# Model
# ==========================================================================

# Which states this deployment is for. Telangana and Odisha are the two the
# tender covers and the two the real imagery work now targets; Andhra Pradesh
# is in the seed and is held back until it is asked for.
#
# THIS IS A SCOPE, NOT A JURISDICTION. Jurisdiction is per officer and is
# enforced by the database (db/04_security.sql). This is a deployment-wide
# decision about which states exist at all, applied once to the seed so that
# every view, dashboard, analysis and export follows from it rather than each
# one remembering to filter. It is reported by /health, because data that is
# absent without saying so is indistinguishable from data that is missing.
STATES_IN_SCOPE = [s.strip() for s in os.environ.get(
    "MINEWATCH_STATES", "Telangana,Odisha").split(",") if s.strip()]


def scope_seed(t, states):
    """
    Drop every row belonging to a state this deployment does not carry.

    Applied to the raw seed tables before anything derives from them. The
    parent chains are spelled out rather than inferred: a table whose only
    link to a state is through two other tables (a document page, a borehole
    seam) is exactly the kind of row that survives a naive filter and then
    shows up in a search result for a mine nobody can open.
    """
    if not states:
        return t, {}

    keep_state = {s["id"] for s in t["mine_master.state"]
                  if s["name"] in states}
    missing = set(states) - {s["name"] for s in t["mine_master.state"]}
    keep_district = {d["id"] for d in t["mine_master.district"]
                     if d["state_id"] in keep_state}
    keep_mandal = {m["id"] for m in t["mine_master.mandal"]
                   if m["district_id"] in keep_district}
    keep_mine = {m["id"] for m in t["mine_master.mine"]
                 if m["district_id"] in keep_district}
    keep_block = {b["id"] for b in t.get("exploration.prospect_block", [])
                  if b["district_id"] in keep_district}
    keep_doc = {d["id"] for d in t.get("documents.document", [])
                if d["mine_id"] in keep_mine}
    keep_bh = {b["id"] for b in t.get("exploration.borehole", [])
               if b["block_id"] in keep_block}
    keep_field = {f["id"] for f in t.get("mine_master.mining_field", [])
                  if f.get("state_id") in keep_state}
    keep_area = {a["id"] for a in t.get("mine_master.area", [])
                 if a.get("mining_field_id") in keep_field}

    # An area's HQ district can be out of scope while the area itself is in
    # it. Blanking the reference is right; dropping the area would lose a
    # mining field's organisation because of where its office happens to sit.
    for a in t.get("mine_master.area", []):
        if a.get("hq_district_id") not in keep_district:
            a["hq_district_id"] = None

    # (table, column, allowed ids). Anything not named here and carrying a
    # mine_id or district_id is filtered generically below.
    chains = {
        "mine_master.state": ("id", keep_state),
        "mine_master.district": ("id", keep_district),
        "mine_master.mandal": ("id", keep_mandal),
        "mine_master.village": ("mandal_id", keep_mandal),
        "mine_master.mine": ("id", keep_mine),
        "mine_master.mining_field": ("id", keep_field),
        "mine_master.area": ("id", keep_area),
        "exploration.prospect_block": ("id", keep_block),
        "exploration.borehole": ("block_id", keep_block),
        "exploration.borehole_seam": ("borehole_id", keep_bh),
        "documents.document": ("id", keep_doc),
        "documents.document_page": ("document_id", keep_doc),
        "documents.extracted_field": ("document_id", keep_doc),
    }

    dropped = {}
    for name, rows in list(t.items()):
        if not rows:
            continue
        before = len(rows)
        if name in chains:
            col, allowed = chains[name]
            if col in rows[0]:
                rows = [r for r in rows if r.get(col) in allowed]
        elif "mine_id" in rows[0]:
            rows = [r for r in rows if r.get("mine_id") in keep_mine]
        elif "district_id" in rows[0]:
            rows = [r for r in rows if r.get("district_id") in keep_district]
        elif "state_id" in rows[0]:
            # mine_master.mining_field hangs off a state directly and off
            # nothing else. Leaving it unfiltered left Andhra Pradesh's coal
            # fields in the table, and /ref/areas then looked up a state that
            # had been dropped -- KeyError: 3. A filter that handles two
            # foreign keys and not the third is the dangling reference this
            # function exists to prevent.
            rows = [r for r in rows if r.get("state_id") in keep_state]
        else:
            # Reference layers, minerals, grades, companies, roles: not
            # state-specific, and a company with no mines left simply shows
            # zero rather than being deleted.
            continue
        if len(rows) != before:
            dropped[name] = before - len(rows)
        t[name] = rows

    # Anything still pointing at a row that was dropped. This is the failure
    # mode of the whole function: /ref/areas died with "KeyError: 3" because
    # mining_field carried a state_id the filter did not know about, and the
    # symptom was a 500 on one endpoint rather than anything at load. A
    # dangling reference is a defect in this filter, so it is raised here
    # where it can be read, not left for a request to trip over.
    parents = {
        "state_id": keep_state, "district_id": keep_district,
        "mandal_id": keep_mandal, "mine_id": keep_mine,
        "mining_field_id": keep_field, "area_id": keep_area,
        "block_id": keep_block, "borehole_id": keep_bh,
        "document_id": keep_doc,
    }
    dangling = {}
    for name, rows in t.items():
        for col, allowed in parents.items():
            if not rows or col not in rows[0]:
                continue
            bad = {r[col] for r in rows
                   if r.get(col) is not None and r[col] not in allowed}
            if bad:
                dangling[f"{name}.{col}"] = sorted(bad)[:5]
    if dangling:
        raise RuntimeError(
            "scope_seed left references to rows it dropped, which will "
            "surface as a KeyError on some endpoint: "
            + "; ".join(f"{k} -> {v}" for k, v in sorted(dangling.items())))

    report = {"states": list(states), "unknown_states": sorted(missing),
              "mines": len(keep_mine), "districts": len(keep_district),
              "rows_dropped": dict(sorted(dropped.items(),
                                          key=lambda kv: -kv[1]))}
    return t, report


class Model:
    def __init__(self):
        t = load_seed()
        t, self.scope = scope_seed(t, STATES_IN_SCOPE)
        self.t = t
        idx = lambda rows: {row["id"]: row for row in rows}

        self.states = idx(t["mine_master.state"])
        self.districts = idx(t["mine_master.district"])
        self.minerals = idx(t["mine_master.mineral"])
        self.fields = idx(t["mine_master.mining_field"])
        self.mandals = idx(t["mine_master.mandal"])
        self.villages = idx(t["mine_master.village"])

        self.areas = idx(t["mine_master.area"])
        self.grades = idx(t["mine_master.mineral_grade"])
        self.companies = idx(t["mine_master.company"])
        self.mines = idx(t["mine_master.mine"])
        self.mine_grades = t["mine_master.mine_grade"]

        for m in self.mines.values():
            m["grant_date"] = as_date(m["grant_date"])
            m["expiry_date"] = as_date(m["expiry_date"])

        # --- spatial -----------------------------------------------------
        self.boundaries = t["spatial.mine_boundary"]
        for b in self.boundaries:
            b["geom2d"] = force2d(b["geom"])
            b["survey_date"] = as_date(b.get("survey_date"))
        self.current_boundary = {b["mine_id"]: b for b in self.boundaries if b["is_current"]}

        self.pits = t["spatial.working_pit"]
        for p in self.pits:
            p["geom2d"] = force2d(p["geom"])
            p["survey_date"] = as_date(p["survey_date"])
        self.latest_pit = {}
        for p in sorted(self.pits, key=lambda x: (x["mine_id"], x["survey_date"] or date.min)):
            self.latest_pit[p["mine_id"]] = p

        self.seams = t["spatial.ore_seam"]
        self.dumps = t["spatial.ob_dump"]
        self.subsidence = t["spatial.subsidence_zone"]
        self.diversions = t["spatial.forest_diversion"]
        for d in self.diversions:
            d["approved_on"] = as_date(d["approved_on"])
        self.reference = t["spatial.reference_layer"]
        for rl in self.reference:
            a = rl.get("attributes")
            if isinstance(a, str):
                try:
                    rl["attributes"] = json.loads(a)
                except json.JSONDecodeError:
                    rl["attributes"] = None

        # --- operations ---------------------------------------------------
        self.production = t["operations.production_period"]
        for p in self.production:
            p["period_start"] = as_date(p["period_start"])
            p["period_end"] = as_date(p["period_end"])
        self.production.sort(key=lambda x: (x["mine_id"], x["period_start"]))
        self.prod_by_mine = {}
        for p in self.production:
            self.prod_by_mine.setdefault(p["mine_id"], []).append(p)

        self.despatch = t["operations.despatch"]
        for d in self.despatch:
            d["despatch_date"] = as_date(d["despatch_date"])

        self.grade_analysis = t["operations.grade_analysis"]
        for g in self.grade_analysis:
            g["sampled_on"] = as_date(g["sampled_on"])

        # --- exploration ---------------------------------------------------
        self.blocks = t.get("exploration.prospect_block", [])
        for b in self.blocks:
            b["delineated_on"] = as_date(b.get("delineated_on"))
        self.boreholes = t.get("exploration.borehole", [])
        for b in self.boreholes:
            b["drilled_on"] = as_date(b.get("drilled_on"))
        seams_by_bh = {}
        for s in t.get("exploration.borehole_seam", []):
            seams_by_bh.setdefault(s["borehole_id"], []).append(s)
        self.bh_seams = seams_by_bh
        # Per-borehole rollup, mirroring exploration.v_borehole_summary.
        for b in self.boreholes:
            ss = [s for s in seams_by_bh.get(b["id"], []) if s["workable"]]
            b["seams"] = ss
            b["net_thickness_m"] = sum(float(s["thickness_m"]) for s in ss)
            b["first_seam_depth_m"] = min((float(s["from_depth_m"]) for s in ss),
                                          default=None)
            tot = b["net_thickness_m"]
            b["weighted_quality"] = (sum(float(s["gcv"]) * float(s["thickness_m"])
                                     for s in ss) / tot) if tot else None

        # --- documents -------------------------------------------------------
        self.docs = t.get("documents.document", [])
        self.doc_pages = t.get("documents.document_page", [])
        self.pages_by_doc = {}
        for pg in self.doc_pages:
            self.pages_by_doc.setdefault(pg["document_id"], []).append(pg)
        self.docs_by_id = {d["id"]: d for d in self.docs}
        for d in self.docs:
            d["valid_until"] = as_date(d.get("valid_until"))
        self._extract_documents()

        # --- change detection ------------------------------------------------
        self.changes = t.get("spatial.change_detection", [])
        for c in self.changes:
            c["from_date"] = as_date(c.get("from_date"))
            c["to_date"] = as_date(c.get("to_date"))

        self.roles = idx(t["governance.app_role"])
        self.users = t["governance.app_user"]

        self.grades_by_mineral = {}
        for g in self.grades.values():
            self.grades_by_mineral.setdefault(g["mineral_id"], []).append(g)

        self.primary_grade = {}
        self.grades_by_mine = {}
        for mg in self.mine_grades:
            self.grades_by_mine.setdefault(mg["mine_id"], []).append(mg)
            if mg["is_primary"]:
                self.primary_grade[mg["mine_id"]] = mg["grade_id"]

        # Tables the seed derives with INSERT ... SELECT are recomputed here.
        self._derive_revenue()
        self.docs_by_mine = {}
        for d in self.docs:
            self.docs_by_mine.setdefault(d["mine_id"], []).append(d)
        self._derive_incidents()

        # Views.
        self._build_views()
        self._build_indexes()

    def _extract_documents(self):
        """
        Run api/extraction.py over every page that has text.

        In production this is an ingestion job writing documents.extracted_field
        once per document; here it runs at load because the corpus is small and
        it keeps the extraction code on the live path where it gets exercised.
        """
        self.fields_by_doc = {}
        for d in self.docs:
            out = []
            for pg in sorted(self.pages_by_doc.get(d["id"], []),
                             key=lambda x: x["page_no"]):
                if not pg.get("text"):
                    continue
                out.extend(extr.extract(pg["text"], pg["page_no"]))
            if out:
                self.fields_by_doc[d["id"]] = out

        # Compare what the paperwork says against what the master record holds.
        # A document that contradicts the database is a finding; until the two
        # are put side by side, nobody knows it exists.
        self.v_doc_discrepancy = []
        for d in self.docs:
            fields = self.fields_by_doc.get(d["id"])
            if not fields:
                continue
            m = self.mines.get(d["mine_id"])
            if not m:
                continue
            master = {
                "capacity_mtpa": float(m["rated_capacity_mtpa"]),
                "lease_area_ha": float(m["lease_area_ha"]),
            }
            for f in fields:
                mv = master.get(f["field_key"])
                cmp_ = extr.compare(f["field_key"], f["value_numeric"], mv)
                if not cmp_:
                    continue
                self.v_doc_discrepancy.append({
                    "document_id": d["id"], "mine_id": d["mine_id"],
                    "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                    "district": self.districts[m["district_id"]]["name"],
                    "category": d["category"], "page_no": f["page_no"],
                    "snippet": f["snippet"], **cmp_,
                })
        # Worst disagreement first, and only one row per mine+field: the same
        # figure repeated across five documents is one problem, not five.
        seen = set()
        uniq = []
        for x in sorted(self.v_doc_discrepancy,
                        key=lambda y: -y["difference_pct"]):
            k = (x["mine_id"], x["field_key"])
            if k in seen:
                continue
            seen.add(k)
            uniq.append(x)
        self.v_doc_discrepancy = uniq

    def _build_indexes(self):
        """
        Spatial indexes for the area sweep.

        Scanning one location tests every constraint linearly and nobody
        notices. Sweeping a district runs hundreds of cells, and the same
        linear scan turns a two-second answer into a two-minute one. An STRtree
        makes the constraint lookup proportional to what actually overlaps the
        cell rather than to how many constraints exist.
        """
        self.cons_items = []
        for mid, bnd in self.current_boundary.items():
            self.cons_items.append(("lease", bnd["geom2d"]))
        for rl in self.reference:
            if rl["layer_type"] in ("forest", "eco_sensitive", "water_body", "habitation"):
                g = rl["geom"]
                if rl["layer_type"] == "habitation":
                    lat0 = lat_of(g)
                    g = from_m(to_m(g, lat0).buffer(200.0), lat0)
                self.cons_items.append((rl["layer_type"], g))
        self.cons_tree = STRtree([g for _k, g in self.cons_items]) if self.cons_items else None

        self.bh_pts = [b["geom"] for b in self.boreholes]
        self.bh_tree = STRtree(self.bh_pts) if self.bh_pts else None

    # ---------------------------------------------------------------- derive

    def _derive_revenue(self):
        buckets = {}
        for p in self.production:
            qs = date(p["period_start"].year, ((p["period_start"].month - 1) // 3) * 3 + 1, 1)
            buckets.setdefault((p["mine_id"], qs), 0.0)
            buckets[(p["mine_id"], qs)] += float(p["rom_tonne"])

        self.demands = []
        # Deterministic id order. The seed's INSERT..SELECT relies on whatever
        # order the GROUP BY happens to emit, and payment allocation is bucketed
        # on md5(id) — so the paid/unpaid split is not actually reproducible in
        # the database today. Ordering here, and an ORDER BY in the generator,
        # is what makes it so.
        for i, ((mine_id, qs), qty) in enumerate(sorted(buckets.items()), start=1):
            gid = self.primary_grade.get(mine_id)
            if gid is None:
                continue
            price = float(self.grades[gid]["basic_price"])
            # Per MINERAL, not per coal. This used to charge all ten minerals
            # 14% ad valorem plus coal's flat 400/tonne cess; four of them are
            # charged a flat rate per tonne and none of the other nine owes
            # the cess, so every non-coal figure this server showed was wrong
            # -- limestone by 4.6 times, and the register as a whole by about
            # 80%. Coal matched exactly, which is why it went unseen.
            #
            # api/royalty.py is the one Python implementation, and
            # data/check_royalty.py holds it to revenue.v_demand_basis across
            # every seeded demand.
            mn = self.minerals[self.mines[mine_id]["mineral_id"]]
            money = royalty_rule.demand(
                quantity_t=qty, basic_price=price,
                royalty_basis=mn["royalty_basis"],
                royalty_pct=mn["royalty_pct"], royalty_rate=mn["royalty_rate"],
                dmf_pct=mn["dmf_pct"], nmet_pct=mn["nmet_pct"],
                cess_per_unit=mn["cess_per_unit"])
            _qs, qe, due = royalty_rule.quarter_bounds(qs)
            self.demands.append({
                "id": i, "mine_id": mine_id, "period_start": qs, "period_end": qe,
                "quantity_t": float(money["quantity_t"]), "grade_id": gid,
                "basic_price": price,
                "royalty_pct": float(money["royalty_pct"]),
                "royalty_amount": float(money["royalty_amount"]),
                "dmf_amount": float(money["dmf_amount"]),
                "nmet_amount": float(money["nmet_amount"]),
                "cess_amount": float(money["cess_amount"]),
                "total_due": float(money["total_due"]), "due_date": due,
            })

        # Replicates ('x'||substr(md5(id),1,8))::bit(32)::bigint % 100 —
        # PostgreSQL reads bit(32) as SIGNED, and its % truncates toward zero,
        # so the bucket can be negative. Reproduced rather than tidied up,
        # because the point is to match the database.
        self.payments = []
        pid = 0
        for d in self.demands:
            h = int(hashlib.md5(str(d["id"]).encode()).hexdigest()[:8], 16)
            if h >= 2 ** 31:
                h -= 2 ** 32
            bucket = math.fmod(h, 100)
            bucket = int(bucket)
            if bucket >= 83:
                continue
            pid += 1
            amount = d["total_due"] if bucket < 64 else round(d["total_due"] * 0.42, 2)
            self.payments.append({
                "id": pid, "demand_id": d["id"], "paid_amount": amount,
                "paid_on": d["due_date"] - timedelta(days=abs(bucket) % 25),
                "txn_ref": "TXN-%08d" % d["id"],
            })

        paid_by_demand = {}
        for p in self.payments:
            paid_by_demand[p["demand_id"]] = paid_by_demand.get(p["demand_id"], 0.0) + p["paid_amount"]

        self.outstanding = {}
        for d in self.demands:
            o = self.outstanding.setdefault(d["mine_id"], {
                "total_demanded": 0.0, "total_paid": 0.0, "oldest_unpaid_due": None})
            paid = paid_by_demand.get(d["id"], 0.0)
            o["total_demanded"] += d["total_due"]
            o["total_paid"] += paid
            if paid < d["total_due"]:
                if o["oldest_unpaid_due"] is None or d["due_date"] < o["oldest_unpaid_due"]:
                    o["oldest_unpaid_due"] = d["due_date"]
        for mid, o in self.outstanding.items():
            o["outstanding"] = round(o["total_demanded"] - o["total_paid"], 2)
            o["total_demanded"] = round(o["total_demanded"], 2)
            o["total_paid"] = round(o["total_paid"], 2)

        reasons = ["Production in excess of rated capacity",
                   "Overburden dump beyond sanctioned lease boundary",
                   "Delayed submission of monthly return",
                   "Grade declared below third-party analysis"]
        self.penalties = []
        for mid in sorted(self.mines):
            if mid % 7:
                continue
            self.penalties.append({
                "mine_id": mid, "reason": reasons[mid % 4],
                "amount": round(85000 + (mid % 23) * 17500, 2),
                "levied_on": TODAY - timedelta(days=mid % 120),
                "paid": (mid % 4 == 0),
            })

    def _derive_incidents(self):
        cats = ["Roof Fall", "Dump Slide", "HEMM", "Inundation", "Fire"]
        self.incidents = []
        for mid in sorted(self.mines):
            if mid % 6:
                continue
            sev = "Fatal" if mid % 11 == 0 else ("Serious" if mid % 4 == 0 else "Reportable")
            self.incidents.append({
                "mine_id": mid,
                "occurred_on": TODAY - timedelta(days=(mid * 7) % 900),
                "category": cats[mid % 5], "severity": sev,
                "dgms_ref": "DGMS/%05d/2025" % mid, "closed": (mid % 3 != 0),
            })
        self.incidents_by_mine = {}
        for i in self.incidents:
            self.incidents_by_mine.setdefault(i["mine_id"], []).append(i)

    # ----------------------------------------------------------------- views

    def _build_views(self):
        self.v_overlap = []
        ids = sorted(self.current_boundary)
        for i, a_id in enumerate(ids):
            ga = self.current_boundary[a_id]["geom2d"]
            for b_id in ids[i + 1:]:
                gb = self.current_boundary[b_id]["geom2d"]
                if not ga.intersects(gb):
                    continue
                inter = polys_only(ga.intersection(gb))
                if inter is None or inter.is_empty:
                    continue
                ma, mb = self.mines[a_id], self.mines[b_id]
                self.v_overlap.append({
                    "mine_a_id": a_id, "mine_b_id": b_id,
                    "mine_a_code": ma["mine_code"], "mine_b_code": mb["mine_code"],
                    "mine_a": ma["mine_name"], "mine_b": mb["mine_name"],
                    "overlap_ha": r(area_ha(inter), 4), "geom": inter,
                })

        prot_types = {"forest", "eco_sensitive", "water_body", "habitation"}
        self.v_protected = []
        for mid, b in self.current_boundary.items():
            gb = b["geom2d"]
            m = self.mines[mid]
            for rl in self.reference:
                if rl["layer_type"] not in prot_types:
                    continue
                d = dist_m(gb, rl["geom"])
                if d > 1500:
                    continue
                inter = polys_only(gb.intersection(rl["geom"])) if gb.intersects(rl["geom"]) else None
                self.v_protected.append({
                    "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                    "layer_type": rl["layer_type"], "reference_name": rl["name"],
                    "intersects": bool(inter is not None and not inter.is_empty),
                    "distance_m": r(d, 1),
                    "encroach_ha": r(area_ha(inter), 4) if inter is not None else 0.0,
                })

        div_by_mine = {}
        for d in self.diversions:
            if d["stage"] == "Stage-II":
                div_by_mine.setdefault(d["mine_id"], []).append(d["geom"])

        self.v_forest = []
        for mid, b in self.current_boundary.items():
            gb = b["geom2d"]
            parts = [polys_only(gb.intersection(rl["geom"]))
                     for rl in self.reference
                     if rl["layer_type"] == "forest" and gb.intersects(rl["geom"])]
            parts = [p for p in parts if p is not None and not p.is_empty]
            if not parts:
                continue
            forest_in = unary_union(parts)
            div = div_by_mine.get(mid)
            div_geom = unary_union(div) if div else None
            viol = polys_only(forest_in.difference(div_geom)) if div_geom else forest_in
            m = self.mines[mid]
            self.v_forest.append({
                "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "forest_in_lease_ha": r(area_ha(forest_in), 3),
                "diverted_ha": r(area_ha(div_geom), 3) if div_geom else 0.0,
                "undiverted_ha": r(area_ha(viol), 3) if viol else 0.0,
                "no_diversion_on_record": div_geom is None,
                "geom": viol,
            })

        self.v_dump_outside = []
        for d in self.dumps:
            b = self.current_boundary.get(d["mine_id"])
            if not b:
                continue
            gb = b["geom2d"]
            if d["geom"].within(gb):
                continue
            outside = polys_only(d["geom"].difference(gb))
            if outside is None or outside.is_empty:
                continue
            m = self.mines[d["mine_id"]]
            self.v_dump_outside.append({
                "dump_id": d["id"], "mine_id": d["mine_id"],
                "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "dump_name": d["dump_name"], "dump_type": d["dump_type"],
                "volume_mcum": d["volume_mcum"], "stability": d["stability"],
                "dump_ha": r(area_ha(d["geom"]), 3),
                "outside_ha": r(area_ha(outside), 3), "geom": outside,
            })

        self.v_pit_beyond = []
        for mid, p in self.latest_pit.items():
            b = self.current_boundary.get(mid)
            if not b:
                continue
            beyond = polys_only(p["geom2d"].difference(b["geom2d"]))
            if beyond is None or beyond.is_empty:
                continue
            m = self.mines[mid]
            self.v_pit_beyond.append({
                "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "survey_date": p["survey_date"], "source": p["source"],
                "pit_ha": r(area_ha(p["geom2d"]), 3),
                "beyond_ha": r(area_ha(beyond), 3), "geom": beyond,
            })

        habs = [rl for rl in self.reference if rl["layer_type"] == "habitation"]
        self.v_subsidence = []
        for s in self.subsidence:
            m = self.mines[s["mine_id"]]
            for h in habs:
                if not s["geom"].intersects(h["geom"]):
                    continue
                inter = polys_only(s["geom"].intersection(h["geom"]))
                if inter is None or inter.is_empty:
                    continue
                pop = (h.get("attributes") or {}).get("population", 0)
                self.v_subsidence.append({
                    "zone_id": s["id"], "mine_id": s["mine_id"],
                    "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                    "risk_level": s["risk_level"],
                    "max_subsidence_m": s["max_subsidence_m"],
                    "habitation": h["name"], "population": pop,
                    "exposed_ha": r(area_ha(inter), 3),
                })

        # stripping-ratio collapse
        self.v_stripping = []
        for mid, rows in self.prod_by_mine.items():
            m = self.mines[mid]
            if m["mine_type"] not in ("Opencast", "Mixed"):
                continue
            srs = [(p, float(p["ob_removed_cum"]) / float(p["rom_tonne"]))
                   for p in rows
                   if float(p["rom_tonne"]) > 0 and float(p["ob_removed_cum"]) > 0]
            if len(srs) < 6:
                continue
            med = statistics.median([s for _, s in srs])
            if med <= 0:
                continue
            for p, sr in srs:
                if sr >= med * 0.55:
                    continue
                implied = float(p["ob_removed_cum"]) / med
                self.v_stripping.append({
                    "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                    "district": self.districts[m["district_id"]]["name"],
                    "period_start": p["period_start"],
                    "stripping_ratio": r(sr), "median_ratio": r(med),
                    "ratio_of_median": r(sr / med),
                    "rom_tonne": r(float(p["rom_tonne"])),
                    "ob_removed_cum": r(float(p["ob_removed_cum"])),
                    "implied_output_t": r(implied),
                    "unexplained_output_t": r(float(p["rom_tonne"]) - implied),
                })
        self.v_stripping.sort(key=lambda x: x["ratio_of_median"])

        # Volumetric reconciliation: the surveyed void against what the monthly
        # returns account for. Independent of the stripping check because the
        # survey is not produced by the mine office.
        totals = {}
        for p_ in self.production:
            t = totals.setdefault(p_["mine_id"], [0.0, 0.0])
            t[0] += float(p_["ob_removed_cum"])
            t[1] += float(p_["rom_tonne"])
        self.v_volumetric = []
        for mid, pit in self.latest_pit.items():
            md = pit.get("mean_depth_m")
            if md is None or mid not in totals:
                continue
            ob, coal = totals[mid]
            if ob <= 0:
                continue
            m = self.mines[mid]
            lat0 = lat_of(pit["geom2d"])
            area_m2 = to_m(pit["geom2d"], lat0).area
            surveyed = area_m2 * float(md)
            # Density from THIS mine's mineral. Reading it before `m` was
            # assigned silently picked up the previous iteration's leaked
            # variable, so every mine after the first was reconciled against
            # the wrong mineral's density — no crash, just wrong answers.
            dens = float(self.minerals[m["mineral_id"]]["density_t_per_m3"])
            material_void = coal / dens
            accounted = ob + material_void
            self.v_volumetric.append({
                "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "district": self.districts[m["district_id"]]["name"],
                "survey_date": pit["survey_date"], "source": pit["source"],
                "pit_ha": r(area_m2 / 10000.0, 2),
                "mean_depth_m": r(float(md), 2),
                "surveyed_mcum": r(surveyed / 1e6, 3),
                "reported_ob_mcum": r(ob / 1e6, 3),
                "material_void_mcum": r(material_void / 1e6, 3),
                "accounted_mcum": r(accounted / 1e6, 3),
                "unaccounted_mcum": r((surveyed - accounted) / 1e6, 3),
                "ratio_surveyed_to_accounted": r(surveyed / accounted, 2) if accounted else None,
            })
        # Change alerts: detections with new ground broken outside the boundary.
        self.v_change = []
        for c in self.changes:
            b = self.current_boundary.get(c["mine_id"])
            if not b or float(c["outside_boundary_ha"] or 0) <= 0.01:
                continue
            outside = polys_only(c["geom"].difference(b["geom2d"]))
            m = self.mines[c["mine_id"]]
            self.v_change.append({
                "detection_id": c["id"], "mine_id": c["mine_id"],
                "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "district": self.districts[m["district_id"]]["name"],
                "from_date": c["from_date"], "to_date": c["to_date"],
                "interval_days": (c["to_date"] - c["from_date"]).days,
                "sensor": c["sensor"], "index_used": c["index_used"],
                "threshold": c["threshold"], "scene_shift": c["scene_shift"],
                "change_ha": c["change_ha"],
                "outside_boundary_ha": c["outside_boundary_ha"],
                "pct_outside": r(100.0 * float(c["outside_boundary_ha"])
                                 / float(c["change_ha"]), 1) if c["change_ha"] else None,
                "geom": c["geom"], "outside_geom": outside,
            })
        self.v_change.sort(key=lambda x: -float(x["outside_boundary_ha"]))

        self.v_volumetric.sort(
            key=lambda x: -(x["ratio_surveyed_to_accounted"] or 0))

        # grade slippage
        self.v_slippage = []
        for g in self.grade_analysis:
            dg = self.grades[g["declared_grade_id"]]
            # Bands of the DECLARED grade's mineral, exactly as the SQL view
            # joins them, and one band per assay by the shared edge rule. This
            # used to take the first band after a sort, which was right at an
            # edge only because of the sort order.
            bands = self.grades_by_mineral.get(dg["mineral_id"], [])
            av = float(g["assayed_value"])
            ag = grade_rule.band_for(av, bands)
            if ag is None or float(ag["basic_price"]) <= float(dg["basic_price"]):
                continue
            m = self.mines[g["mine_id"]]
            mn_rule = self.minerals[m["mineral_id"]]
            gap = float(ag["basic_price"]) - float(dg["basic_price"])
            self.v_slippage.append({
                "analysis_id": g["id"], "mine_id": g["mine_id"],
                "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "district": self.districts[m["district_id"]]["name"],
                "sampled_on": g["sampled_on"], "declared_grade": dg["code"],
                "declared_band": f"{dg['quality_min']:g}-{dg['quality_max']:g}",
                "assayed_value": g["assayed_value"], "analysed_grade": ag["code"],
                "declared_price": float(dg["basic_price"]),
                "analysed_price": float(ag["basic_price"]),
                "price_gap_per_t": r(gap),
                # The mineral's own rate, and zero where royalty is charged
                # per unit: a limestone band moving does not move a royalty
                # that is 80 rupees a tonne whatever the notified price.
                "royalty_basis": mn_rule["royalty_basis"],
                "royalty_short_per_t": r(
                    gap * float(mn_rule["royalty_pct"] or 0) / 100.0
                    if mn_rule["royalty_basis"] == "ad_valorem" else 0.0),
                "lab": g["lab"],
            })
        self.v_slippage.sort(key=lambda x: (-x["price_gap_per_t"], x["sampled_on"] or date.min))


# ==========================================================================
# API
# ==========================================================================

class Api:
    def __init__(self, M):
        self.M = M
        # Link hrefs in OGC and STAC documents have to be absolute, because a
        # client that harvests a collection follows them from its own context
        # and has no request URI of ours to resolve a relative one against.
        # The handler overwrites this per request from the Host header, so the
        # same server answers correctly on localhost and behind a domain.
        self.base = "/api/v1/ogc"

    # ================================================================
    # OGC API - Features + STAC
    #
    # The catalogue itself lives in api/ogc.py so the PostGIS API, this
    # server and the static export cannot drift apart. What is here is only
    # the part that differs: reading rows out of the in-memory Model.
    # ================================================================
    def _ogc_rows(self, c):
        src = getattr(self.M, c["source"], None) or []
        return list(src.values()) if isinstance(src, dict) else list(src)

    def _ogc_geom(self, c, row):
        # Boundaries and pits are stored 3D and served 2D, matching
        # ST_Force2D in the SQL backend. A client asking for GeoJSON should
        # not get a Z it did not ask for and cannot interpret.
        g = row.get(c["geom"])
        return g if g is not None else row.get("geom")

    def _ogc_props(self, c, row):
        out = {}
        for k in c["props"]:
            v = row.get(k)
            if hasattr(v, "isoformat"):
                v = v.isoformat()
            out[k] = v
        return out

    def _ogc_extent(self, c):
        rows = self._ogc_rows(c)
        boxes = [self._ogc_geom(c, x).bounds for x in rows
                 if self._ogc_geom(c, x) is not None]
        bbox = None
        if boxes:
            bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))
        interval = None
        tkey = c.get("temporal")
        if tkey:
            skey = c.get("temporal_start") or tkey
            starts = sorted(str(x[skey]) for x in rows if x.get(skey))
            ends = sorted(str(x[tkey]) for x in rows if x.get(tkey))
            if starts and ends:
                interval = (ogc._iso(starts[0]), ogc._iso(ends[-1]))
        return len(rows), bbox, interval

    def ogc_landing(self, q):
        return ogc.landing(
            self.base, "MineWatch OGC API - Features",
            "Mineral monitoring reference data for Telangana, Odisha and "
            "Andhra Pradesh. Synthetic demonstration data throughout.")

    def ogc_conformance(self, q):
        return ogc.conformance()

    def ogc_openapi(self, q):
        return ogc.openapi(self.base, "MineWatch OGC API - Features")

    def ogc_collections(self, q):
        docs = []
        for c in ogc.COLLECTIONS:
            n, bbox, interval = self._ogc_extent(c)
            docs.append(ogc.collection_doc(c, self.base, count=n, bbox=bbox,
                                           interval=interval))
        return ogc.collections_doc(self.base, docs)

    def ogc_collection(self, cid):
        c = ogc.BY_ID.get(cid)
        if not c:
            return None
        n, bbox, interval = self._ogc_extent(c)
        return ogc.collection_doc(c, self.base, count=n, bbox=bbox,
                                  interval=interval)

    def ogc_items(self, cid, q):
        c = ogc.BY_ID.get(cid)
        if not c:
            return None
        rows = self._ogc_rows(c)

        # bbox first: it is the cheapest filter and the one most likely to
        # remove most of the set.
        bbox = ogc.parse_bbox(q.get("bbox"))
        if bbox:
            from shapely.geometry import box as _box
            win = _box(*bbox)
            rows = [x for x in rows
                    if self._ogc_geom(c, x) is not None
                    and self._ogc_geom(c, x).intersects(win)]

        # Any declared property may be filtered on by exact match, which is
        # what Core allows. Comparison operators are Part 3 (CQL2) and are
        # not claimed in the conformance list.
        for k in c["props"]:
            if k in q and q[k] != "":
                want = str(q[k])
                rows = [x for x in rows if str(x.get(k)) == want]

        matched = len(rows)
        limit = ogc.parse_limit(q.get("limit"))
        offset = ogc.parse_offset(q.get("offset"))
        page = rows[offset:offset + limit]

        feats = [ogc.feature(cid, x[c["id_col"]],
                             gj(self._ogc_geom(c, x)),
                             self._ogc_props(c, x), self.base)
                 for x in page]
        keep = [f"{k}={q[k]}" for k in c["props"] if k in q and q[k] != ""]
        if q.get("bbox"):
            keep.append("bbox=" + str(q["bbox"]))
        out = ogc.item_collection(cid, feats, self.base, matched=matched,
                                  returned=len(feats), limit=limit,
                                  offset=offset, query="&".join(keep))
        out["timeStamp"] = _now_iso()
        return out

    def ogc_item(self, cid, fid):
        c = ogc.BY_ID.get(cid)
        if not c:
            return None
        for x in self._ogc_rows(c):
            if str(x[c["id_col"]]) == str(fid):
                return ogc.feature(cid, x[c["id_col"]],
                                   gj(self._ogc_geom(c, x)),
                                   self._ogc_props(c, x), self.base)
        return None

    # ---- STAC
    def stac_root(self, q):
        return ogc.stac_catalog(
            self.base, "MineWatch change-detection catalogue",
            "Surface change products derived from paired scenes over "
            "monitored mining leases.")

    def _stac_extent(self):
        return self._ogc_extent(ogc.BY_ID["change-detections"])

    def stac_collections(self, q):
        n, bbox, interval = self._stac_extent()
        return {"collections": [ogc.stac_collection(self.base, bbox=bbox,
                                                    interval=interval, count=n)],
                "links": [ogc.link("self", self.base + "/stac/collections"),
                          ogc.link("root", self.base + "/stac")]}

    def stac_collection(self, cid):
        if cid != ogc.STAC_COLLECTION_ID:
            return None
        n, bbox, interval = self._stac_extent()
        return ogc.stac_collection(self.base, bbox=bbox, interval=interval,
                                   count=n)

    def _stac_filter(self, q):
        rows = list(self.M.changes)
        bbox = ogc.parse_bbox(q.get("bbox"))
        if bbox:
            from shapely.geometry import box as _box
            win = _box(*bbox)
            rows = [x for x in rows if x["geom"].intersects(win)]
        # STAC datetime search: a plain instant, or an interval where either
        # end may be open ("..").
        dt = q.get("datetime")
        if dt:
            lo, sep, hi = str(dt).partition("/")
            lo = lo if lo and lo != ".." else None
            if not sep:
                hi = lo
            hi = hi if hi and hi != ".." else None

            def keep(x):
                a, b = str(x["from_date"]), str(x["to_date"])
                if lo and b < lo[:10]:
                    return False
                if hi and a > hi[:10]:
                    return False
                return True

            rows = [x for x in rows if keep(x)]
        return rows

    def _stac_feat(self, x):
        return ogc.stac_item(
            x, gj(x["geom"]), x["geom"].bounds, self.base,
            mine_code=self.M.mines[x["mine_id"]]["mine_code"])

    def stac_items(self, cid, q):
        if cid != ogc.STAC_COLLECTION_ID:
            return None
        rows = self._stac_filter(q)
        matched = len(rows)
        limit = ogc.parse_limit(q.get("limit"), 100)
        offset = ogc.parse_offset(q.get("offset"))
        page = rows[offset:offset + limit]
        feats = [self._stac_feat(x) for x in page]
        links = [ogc.link("self", self.base + "/stac/collections/" + cid + "/items"),
                 ogc.link("root", self.base + "/stac")]
        if offset + len(feats) < matched:
            links.append(ogc.link(
                "next", f"{self.base}/stac/collections/{cid}/items"
                        f"?limit={limit}&offset={offset + limit}"))
        return {"type": "FeatureCollection", "stac_version": ogc.STAC_VERSION,
                "features": feats, "numberMatched": matched,
                "numberReturned": len(feats), "links": links}

    def stac_item(self, cid, item_id):
        if cid != ogc.STAC_COLLECTION_ID:
            return None
        raw = str(item_id).replace("change-", "")
        for x in self.M.changes:
            if str(x["id"]) == raw:
                return self._stac_feat(x)
        return None

    def stac_search(self, q):
        rows = self._stac_filter(q)
        ids = q.get("ids")
        if ids:
            want = {i.strip().replace("change-", "")
                    for i in str(ids).split(",")}
            rows = [x for x in rows if str(x["id"]) in want]
        matched = len(rows)
        limit = ogc.parse_limit(q.get("limit"), 100)
        feats = [self._stac_feat(x) for x in rows[:limit]]
        return {"type": "FeatureCollection", "stac_version": ogc.STAC_VERSION,
                "features": feats, "numberMatched": matched,
                "numberReturned": len(feats),
                "links": [ogc.link("self", self.base + "/stac/search")]}

    # ================================================================
    # Pit volumetry and expansion
    # ================================================================
    def _pit_surveys(self, mine_id):
        """Every survey of one pit, oldest first, each with its own volume."""
        rows = sorted([x for x in self.M.pits if x["mine_id"] == mine_id],
                      key=lambda x: x["survey_date"])
        out = []
        for h in rows:
            lat0 = lat_of(h["geom2d"])
            ring = list(h["geom"].exterior.coords)
            c = vol.compare(ring, float(h["surface_rl_m"]),
                            h["mean_depth_m"], lat0)
            out.append({
                "survey_date": h["survey_date"],
                "source": h["source"],
                "plan_area_ha": c["plan_area_ha"],
                "surveyed_mcum": c["surveyed_mcum"],
                "flat_floor_mcum": c["flat_floor_mcum"],
                "difference_pct": c["difference_pct"],
                "mean_depth_m": r(h["mean_depth_m"], 2),
                "max_depth_m": r(h["max_depth_m"], 2),
                "surface_rl_m": r(h["surface_rl_m"], 2),
            })
        return out

    def _clearance_m(self, mine_id):
        """
        Shortest distance from the current pit edge to the lease boundary.

        Negative when the pit is already outside, which the caller needs to
        distinguish from "close to it" -- those are different findings and
        only one of them is a forecast.
        """
        pit = self.M.latest_pit.get(mine_id)
        bnd = self.M.current_boundary.get(mine_id)
        if not pit or not bnd:
            return None
        lat0 = lat_of(bnd["geom2d"])
        pg = to_m(pit["geom2d"], lat0)
        bg = to_m(bnd["geom2d"], lat0)
        if not pg.difference(bg).is_empty:
            # Already outside. How far outside is a question the pit-beyond
            # analysis already answers in hectares, and answering it a second
            # time here in metres would invite the two to disagree. Zero says
            # "there is no clearance left to forecast against", which is the
            # only thing this function is for.
            return 0.0
        return pg.distance(bg.exterior)

    def pit_volumetry(self, q):
        """
        The surveyed void, computed from the survey rather than assumed.

        Both figures are reported. The flat-floor number is what the platform
        used before and is what the SQL view still computes; showing them side
        by side is the only way anyone can check that the change was an
        improvement rather than a drift.
        """
        M = self.M
        out = []
        for mid in M.latest_pit:
            m = M.mines[mid]
            sv = self._pit_surveys(mid)
            if not sv:
                continue
            last = sv[-1]
            mn = M.minerals[m["mineral_id"]]
            out.append({
                "mine_id": mid, "mine_code": m["mine_code"],
                "mine_name": m["mine_name"], "mineral": mn["name"],
                "district": M.districts[m["district_id"]]["name"],
                "survey_date": str(last["survey_date"]),
                "source": last["source"],
                "plan_area_ha": last["plan_area_ha"],
                "surveyed_mcum": last["surveyed_mcum"],
                "flat_floor_mcum": last["flat_floor_mcum"],
                "difference_pct": last["difference_pct"],
                "mean_depth_m": last["mean_depth_m"],
                "max_depth_m": last["max_depth_m"],
                "method": "TIN prism between the surveyed floor and the "
                          "recorded pre-mining surface RL",
                "caveat": "Reference surface is a plane at the recorded "
                          "surface RL, not a pre-mining DEM.",
            })
        out.sort(key=lambda x: -abs(x["difference_pct"] or 0))
        return out

    def pit_expansion(self, q):
        """
        How fast each pit is growing, and when it reaches the boundary.

        This is the only forward-looking number on the platform. It is a
        linear extrapolation of a measured rate and says so in every row --
        a projected date that does not carry its own method is a date someone
        will quote without it.
        """
        M = self.M
        out = []
        for mid in M.latest_pit:
            sv = self._pit_surveys(mid)
            if len(sv) < 2:
                continue
            clear = self._clearance_m(mid)
            t = vol.trajectory(sv, boundary_clearance_m=clear)
            if not t:
                continue
            band, why = vol.urgency(t)
            m = M.mines[mid]
            out.append({
                "mine_id": mid, "mine_code": m["mine_code"],
                "mine_name": m["mine_name"],
                "mineral": M.minerals[m["mineral_id"]]["name"],
                "district": M.districts[m["district_id"]]["name"],
                "status": m["status"],
                "lease_area_ha": r(m["lease_area_ha"], 2),
                "current_area_ha": sv[-1]["plan_area_ha"],
                "current_volume_mcum": sv[-1]["surveyed_mcum"],
                "urgency": band, "reason": why,
                **t,
                "history": [{"survey_date": str(x["survey_date"]),
                             "plan_area_ha": x["plan_area_ha"],
                             "surveyed_mcum": x["surveyed_mcum"],
                             "mean_depth_m": x["mean_depth_m"],
                             "source": x["source"]} for x in sv],
            })
        order = {"Breached": 0, "Imminent": 1, "Near": 2, "Watch": 3,
                 "Distant": 4, "Stable": 5}
        out.sort(key=lambda x: (order.get(x["urgency"], 9),
                                x["years_to_breach"] if x["years_to_breach"]
                                is not None else 1e9))
        return out

    def pit_history(self, mine_id):
        M = self.M
        if mine_id not in M.mines:
            return None
        sv = self._pit_surveys(mine_id)
        if not sv:
            return {"mine_id": mine_id, "surveys": [],
                    "detail": "no pit survey on record for this mine"}
        clear = self._clearance_m(mine_id)
        t = vol.trajectory(sv, boundary_clearance_m=clear)
        band, why = vol.urgency(t) if t else (None, None)
        m = M.mines[mine_id]
        return {
            "mine_id": mine_id, "mine_code": m["mine_code"],
            "mine_name": m["mine_name"],
            "surveys": [{**x, "survey_date": str(x["survey_date"])} for x in sv],
            "trajectory": t, "urgency": band, "reason": why,
        }

    # ================================================================
    # Real Sentinel-2 detections
    #
    # Produced by data/detect_real.py against the open Sentinel-2 archive
    # over named, real mining areas. Kept entirely separate from the 140
    # synthetic mines: these are observations of ground anyone can go and
    # check, and mixing them into invented leases would be the most
    # misleading thing this platform could do.
    # ================================================================
    def _real(self):
        if getattr(self, "_real_cache", None) is None:
            f = ROOT / "data" / "real_change.json"
            try:
                self._real_cache = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # Absent is a normal state: the file only exists once someone
                # has run the fetcher, and that needs network access.
                self._real_cache = {"detections": [], "skipped": [],
                                    "unavailable": True}
        return self._real_cache

    def real_change(self, q):
        d = self._real()
        rows = []
        for r in d.get("detections", []):
            rows.append({k: v for k, v in r.items() if k != "geometry"})
        return {
            "generated": d.get("generated"),
            "source": d.get("source"),
            "early_window": d.get("early_window"),
            "late_window": d.get("late_window"),
            "detections": rows,
            "skipped": d.get("skipped", []),
            "disclaimer": d.get("disclaimer"),
            "available": not d.get("unavailable", False),
        }

    def real_change_layer(self, q):
        feats = []
        for r in self._real().get("detections", []):
            if not r.get("geometry"):
                continue
            feats.append({
                "type": "Feature",
                "geometry": r["geometry"],
                "properties": {
                    "kind": "real_change", "aoi": r["key"], "name": r["name"],
                    "state": r["state"], "district": r["district"],
                    "mineral": r["mineral"], "change_ha": r["change_ha"],
                    "patches": r["patches"],
                    "from_date": r["early"]["datetime"],
                    "to_date": r["late"]["datetime"],
                    "early_scene": r["early"]["id"], "late_scene": r["late"]["id"],
                },
            })
        return self.fc(feats)

    # ================================================================
    # Show-cause drafts
    #
    # The last mile between a detection and something an officer can act on.
    # Nothing is recomputed here: the finding is looked up from the detector
    # that produced it, so the notice and the dashboard cannot disagree about
    # a number.
    # ================================================================
    def notice_grounds(self, q):
        return {"grounds": notices.available_grounds(),
                "response_days": notices.RESPONSE_DAYS}

    def _finding_for(self, ground, mine_id):
        M = self.M
        if ground == "pit_beyond":
            return next((r for r in self.pit_beyond({})
                         if r["mine_id"] == mine_id), None)
        if ground == "dump_outside":
            return next((r for r in self.dump_outside({})
                         if r["mine_id"] == mine_id), None)
        if ground == "forest_violation":
            return next((r for r in self.forest_violation({})
                         if r["mine_id"] == mine_id
                         and (r.get("undiverted_ha") or 0) > 0.01), None)
        if ground == "volumetric":
            row = next((r for r in self.volumetrics({})
                        if r["mine_id"] == mine_id
                        and (r.get("ratio_surveyed_to_accounted") or 0) > 1.3),
                       None)
            if row:
                relief, matched = _relief_for(row.get("district"))
                row = dict(row, terrain_uncertainty=vol.terrain_uncertainty(
                    row.get("mean_depth_m"), relief,
                    district=matched or row.get("district")))
            return row
        if ground == "change_detection":
            return next((r for r in self.change_alerts({})
                         if r["mine_id"] == mine_id), None)
        if ground == "encroachment":
            return next((r for r in self.proximity({"intersecting": "true"})
                         if r["mine_id"] == mine_id), None)
        return None

    def notice(self, ground, mine_id, q):
        M = self.M
        # Validate the ground BEFORE looking for a finding. Checking the other
        # way round answered a misspelt ground with "no such finding on
        # record", which reads as "this mine is clean" rather than "you asked
        # for something that does not exist".
        if ground not in notices.GROUNDS:
            return {"detail": f"no such ground: {ground}",
                    "grounds": [x["ground"] for x in notices.available_grounds()]}
        if mine_id not in M.mines:
            return None
        finding = self._finding_for(ground, mine_id)
        if finding is None:
            return {"detail": f"no {ground} finding on record for this mine - "
                              f"a notice cannot be drafted without one"}
        m = M.mines[mine_id]
        d = M.districts[m["district_id"]]
        mine = {
            "mine_code": m["mine_code"], "mine_name": m["mine_name"],
            "company": M.companies[m["company_id"]]["name"],
            "district": d["name"],
            "state": M.states[d["state_id"]]["name"],
            "village": (M.villages.get(m["village_id"]) or {}).get("name"),
            "mineral": M.minerals[m["mineral_id"]]["name"],
            "lease_area_ha": r(m["lease_area_ha"], 2),
        }
        doc = notices.compose(ground, mine=mine, finding=finding, today=TODAY,
                              authority=q.get("authority"))
        if doc is None:
            return None
        doc["finding"] = finding
        return doc

    # ================================================================
    # Imported boundaries
    #
    # Real geometry from outside this platform, kept in its own store with
    # its source recorded. It is never merged into mine_master.mine: a
    # crowd-mapped outline and a sanctioned lease are different claims about
    # the world, and a demonstration that blurred them would misrepresent
    # both.
    # ================================================================
    def _imported(self):
        if getattr(self, "_imported_cache", None) is None:
            f = ROOT / "data" / "imported_boundaries.json"
            try:
                self._imported_cache = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._imported_cache = {"report": None, "boundaries": [],
                                        "unavailable": True}
        return self._imported_cache

    def imported_report(self, q):
        d = self._imported()
        b = d.get("boundaries", [])
        by_source, named, mineralled = {}, 0, 0
        for r in b:
            by_source[r["source"]] = by_source.get(r["source"], 0) + 1
            named += 1 if r.get("name") else 0
            mineralled += 1 if r.get("mineral") else 0
        return {
            "available": not d.get("unavailable", False),
            "report": d.get("report"),
            "count": len(b), "by_source": by_source,
            "named": named, "with_mineral": mineralled,
        }

    def imported_layer(self, q):
        feats = []
        for r in self._imported().get("boundaries", []):
            if not r.get("geometry"):
                continue
            feats.append({
                "type": "Feature", "geometry": r["geometry"],
                "properties": {
                    "kind": "imported", "source": r["source"],
                    "source_id": r.get("source_id"), "name": r.get("name"),
                    "operator": r.get("operator"), "mineral": r.get("mineral"),
                    "osm_resource": r.get("osm_resource"),
                    "area_ha": r.get("area_ha"),
                },
            })
        return self.fc(feats)

    # ================================================================
    # The worklist
    #
    # Every open finding, in one order. Consumes the detectors rather than
    # re-running their arithmetic: a list that restated a number its own way
    # would invite an argument about which version is right, and this exists
    # to end arguments about what to look at first.
    # ================================================================
    def _mine_brief(self, mine_id):
        M = self.M
        m = M.mines.get(mine_id)
        if not m:
            return {}
        d = M.districts[m["district_id"]]
        return {"mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "company": M.companies[m["company_id"]]["name"],
                "district": d["name"], "state": M.states[d["state_id"]]["name"],
                "mineral": M.minerals[m["mineral_id"]]["name"]}

    def worklist(self, q):
        sources = [
            ("pit_beyond", self.pit_beyond({}), None),
            ("volumetric", self.volumetrics({}),
             lambda r: (r.get("ratio_surveyed_to_accounted") or 0) > 1.3),
            ("forest", self.forest_violation({}),
             lambda r: (r.get("undiverted_ha") or 0) > 0.01),
            ("dump_outside", self.dump_outside({}), None),
            ("subsidence", self.subsidence_exposure({}), None),
            # The key is `only_encroaching`. It used to read `intersecting`,
            # which proximity() does not look at, so the filter silently did
            # nothing and 31 mines that merely sit NEAR a protected area were
            # listed as encroaching on one -- each with a "Draft notice"
            # button beside it. The PostGIS worklist filters `WHERE
            # intersects` and always reported 38; nobody saw the disagreement
            # until the two backends were run side by side.
            ("encroachment", self.proximity({"only_encroaching": "true"}),
             None),
            ("change", self.change_alerts({}), None),
        ]
        items = []
        for kind, rows, keep in sources:
            for r in rows:
                if keep and not keep(r):
                    continue
                a = worklist.assess(kind, r,
                                    mine=self._mine_brief(r.get("mine_id")))
                if a:
                    items.append(a)

        ranked = worklist.rank(items)

        band = q.get("band")
        if band:
            ranked = [a for a in ranked if a["band"] == band]
        kind = q.get("kind")
        if kind:
            ranked = [a for a in ranked if a["kind"] == kind]
        district = q.get("district")
        if district:
            ranked = [a for a in ranked if a["district"] == district]

        limit = int(q.get("limit") or 200)
        return {"summary": worklist.summarise(ranked),
                "items": ranked[:limit],
                "ordering": ("band, then kind, then size within kind - "
                             "written down in api/worklist.py")}

    # ================================================================
    # Real sites: observed change inside a mapped working
    #
    # The only findings in this platform with nothing generated in them.
    # Both inputs are public and every scene identifier is published, so a
    # sceptic can pull the same imagery and check.
    # ================================================================
    def _real_sites(self):
        if getattr(self, "_real_sites_cache", None) is None:
            f = ROOT / "data" / "real_sites.json"
            try:
                self._real_sites_cache = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._real_sites_cache = {"findings": [], "unavailable": True}
        return self._real_sites_cache

    def real_sites(self, q):
        d = self._real_sites()
        rows = [{k: v for k, v in f.items() if k != "geometry"}
                for f in d.get("findings", [])]
        by_site = {}
        for f in d.get("findings", []):
            by_site.setdefault(f["site_id"], set()).add(
                "radar" if "SAR" in (f.get("sensor") or "") else "optical")
        return {
            "available": not d.get("unavailable", False),
            "generated": d.get("generated"),
            "inputs": d.get("inputs"),
            "what_this_is": d.get("what_this_is"),
            "what_this_is_not": d.get("what_this_is_not"),
            "findings": rows,
            "summary": {
                "total": len(rows),
                "named_workings": sum(
                    1 for r in rows if r.get("site_name")
                    and not str(r["site_name"]).startswith("osm/")),
                "both_sensors": sum(1 for v in by_site.values() if len(v) > 1),
                "total_changed_ha": round(
                    sum(r.get("changed_ha") or 0 for r in rows), 2),
            },
        }

    def real_sites_layer(self, q):
        feats = []
        for f in self._real_sites().get("findings", []):
            if not f.get("geometry"):
                continue
            feats.append({"type": "Feature", "geometry": f["geometry"],
                          "properties": {k: v for k, v in f.items()
                                         if k != "geometry"}})
        return self.fc(feats)

    # ================================================================
    # Street-level 360 panoramas -- api/streetview.py, shared with the
    # PostGIS API so the catalogue exists once.
    # ================================================================
    def streetview_panoramas(self, q):
        return streetview.geojson()

    def streetview_image(self, name):
        path = streetview.image_path(name)
        # A file is handed back to do_GET as a marker rather than as JSON, so
        # it goes out through _serve_file with the same Range support and
        # cache headers every other static file here gets.
        return {"__file__": path} if path else None

    # ================================================================
    # Archive watch
    #
    # How fresh the observation of each area actually is. Not continuous
    # monitoring -- no free imagery offers that -- but the gap between a
    # scene being published and somebody knowing about it, which is the only
    # part of the latency software can close.
    # ================================================================
    def watch_status(self, q):
        return watch.status()

    def watch_poll(self, q):
        """
        Ask the catalogues what is new. Deliberately on demand: polling on a
        timer inside a request-serving process would block it for minutes at
        a time, and the archives publish on a cadence of days.
        """
        try:
            events, _ = watch.poll(lookback_days=int(q.get("lookback") or 21))
        except Exception as e:                              # noqa: BLE001
            return {"detail": f"{type(e).__name__}: {e}"}
        return {"new_events": len(events),
                "usable": sum(1 for e in events if e.get("usable")),
                "events": events[:40],
                "status": watch.status()}

    # ================================================================
    # Locally supplied imagery
    #
    # Drone orthophotos and purchased scenes, as Cloud-Optimized GeoTIFFs in
    # data/imagery. The only route to detail finer than a free basemap: Esri
    # runs out of real pixels at z18 over the coalfields, and no tile service
    # fixes that. A departmental UAV survey at 3 cm is twenty times finer.
    # ================================================================
    def local_imagery(self, q):
        rasters = []
        manifest = IMAGERY_DIR / "manifest.json"
        described = {}
        try:
            for r in json.loads(manifest.read_text(encoding="utf-8"))["rasters"]:
                described[r["file"]] = r
        except (OSError, ValueError, KeyError):
            pass

        try:
            # A leading underscore marks working files -- the raw download,
            # and the temporary name a COG is written under until it is
            # complete. Listing those offers a half-written raster in the
            # picker, which loads as a broken layer and reads as a bug in the
            # feature rather than a file that simply is not finished yet.
            files = sorted(f for f in IMAGERY_DIR.iterdir()
                           if f.suffix.lower() in (".tif", ".tiff")
                           and not f.name.startswith("_"))
        except OSError:
            files = []

        for f in files:
            d = described.get(f.name, {})
            rasters.append({
                "file": f.name,
                # A manifest entry may carry an absolute URL, which wins.
                # That is what lets the heavy rasters live on object storage
                # (R2, S3, any CDN) instead of streaming a few hundred
                # megabytes out of whatever machine is running this. The COG
                # is read by range request either way, so the only thing that
                # changes is which host serves the bytes.
                #
                # The bucket must send CORS headers and honour Range, or the
                # browser will refuse the read and the layer will look broken
                # rather than remote.
                "url": d.get("url") or f"/imagery/{f.name}",
                "remote": bool(d.get("url")),
                "label": d.get("label") or f.stem.replace("_", " "),
                "resolution_m": d.get("resolution_m"),
                "acquired": d.get("acquired"),
                "source": d.get("source"),
                "crs": d.get("crs", "EPSG:3857"),
                # Without the extent the UI has nowhere to fly, and a
                # centimetre-resolution ortho a few hundred metres across
                # is invisible from any view you happen to be on.
                "bbox": d.get("bbox"),
                # CC-BY permits reuse and requires credit. This is displayed.
                "attribution": d.get("attribution"),
                "licence": d.get("licence"),
                "note": d.get("note"),
                # What the source file said before reprojection, so a reader
                # can see the Web Mercator scale correction rather than
                # wonder why two numbers disagree.
                # Whether the pixels are a lossy re-encode. Geometry is exact
                # either way; this says whether COLOUR is approximate, which
                # is provenance a reader is entitled to before relying on it.
                "compression": d.get("compression"),
                "resolution_source_m": d.get("resolution_source_m"),
                "mining_features_within_2km": d.get("mining_features_within_2km"),
                "size_mb": round(f.stat().st_size / 1e6, 1),
                # Stated, never inferred. A described resolution that does not
                # match the file is the kind of quiet error this platform is
                # built to avoid, so an undescribed raster says so.
                "described": f.name in described,
            })
        return {
            "rasters": rasters,
            "folder": str(IMAGERY_DIR),
            "note": ("Cloud-Optimized GeoTIFFs served with HTTP range requests "
                     "and drawn at native resolution. Nothing is upscaled: "
                     "these are real pixels from a real sensor or they are not "
                     "shown."),
        }

    # ---- helpers
    def fc(self, feats):
        return {"type": "FeatureCollection", "features": feats}

    def feat(self, geom, props, fid=None):
        f = {"type": "Feature", "geometry": gj(geom), "properties": props}
        if fid is not None:
            f["id"] = fid
        return f

    def mine_row(self, m):
        M = self.M
        gid = M.primary_grade.get(m["id"])
        return {
            "id": m["id"], "system_id": m["system_id"], "mine_code": m["mine_code"],
            "mine_name": m["mine_name"], "block_name": m["block_name"],
            "status": m["status"], "mine_type": m["mine_type"],
            "mining_method": m["mining_method"], "lease_area_ha": m["lease_area_ha"],
            "rated_capacity_mtpa": m["rated_capacity_mtpa"],
            "grant_date": iso(m["grant_date"]), "expiry_date": iso(m["expiry_date"]),
            "area": M.areas[m["area_id"]]["name"],
            "district": M.districts[m["district_id"]]["name"],
            "company": M.companies[m["company_id"]]["name"],
            "primary_grade": M.grades[gid]["code"] if gid else None,
            "days_to_expiry": (m["expiry_date"] - TODAY).days,
        }

    # ---- routes
    def health(self, q):
        """
        Status, and what this backend can actually do.

        The frontend has to know: it was offering an "Offline" basemap that
        only the full PostGIS + GeoServer stack can serve, and selecting it
        here produced a blank map. A capability the server does not have
        should not appear in the UI at all.
        """
        return {
            "status": "ok",
            "mines": len(self.M.mines),
            "backend": "preview (in-memory, Shapely)",
            # The same field the PostGIS backend reports. This server has no
            # identity at all -- it is one process reading JSON on a laptop --
            # and saying so in the same word keeps the two backends' health
            # answers the same shape, which contract/openapi.json holds them
            # to. A frontend that hides data behind "auth": "disabled" must
            # behave identically here.
            "auth": "disabled",
            "capabilities": {
                # No GeoServer process here, so no WMS.
                "wms_basemap": False,
                # Enforcement cases can be opened and advanced, but with no
                # identity behind the actor. A UI that shows who did what must
                # say that the name is unverified on this backend.
                "enforcement_cases": True,
                "case_actor_is_unverified": True,
                # Everything else is computed live rather than precomputed.
                "live_scan": True,
                "live_sweep": True,
                "arbitrary_buffer": True,
            },
            # Which states this deployment carries at all. Absent data has to
            # say it is absent: without this, "no mines in Andhra Pradesh"
            # and "Andhra Pradesh is out of scope" look identical.
            "states_in_scope": {
                "states": self.M.scope.get("states", []),
                "mines": self.M.scope.get("mines"),
                "districts": self.M.scope.get("districts"),
                "note": ("A deployment scope, not a jurisdiction. Set "
                         "MINEWATCH_STATES to change it; jurisdiction stays "
                         "per officer and is enforced by the database."),
            },
        }

    def states(self, q):
        M = self.M
        counts = {}
        for m in M.mines.values():
            st = M.districts[m["district_id"]]["state_id"]
            counts[st] = counts.get(st, 0) + 1
        return [{"id": s_["id"], "name": s_["name"], "code": s_["code"],
                 "authority": s_["authority"], "mines": counts.get(s_["id"], 0)}
                for s_ in sorted(M.states.values(), key=lambda x: x["name"])]

    def minerals(self, q):
        M = self.M
        counts = {}
        for m in M.mines.values():
            counts[m["mineral_id"]] = counts.get(m["mineral_id"], 0) + 1
        return sorted([{
            "id": mn["id"], "name": mn["name"], "category": mn["category"],
            "unit": mn["unit"], "density_t_per_m3": mn["density_t_per_m3"],
            "quality_label": mn["quality_label"], "quality_unit": mn["quality_unit"],
            "royalty_basis": mn["royalty_basis"], "royalty_pct": mn["royalty_pct"],
            "royalty_rate": mn["royalty_rate"], "cess_per_unit": mn["cess_per_unit"],
            "sr_viable": mn["sr_viable"], "sr_marginal": mn["sr_marginal"],
            "mines": counts.get(mn["id"], 0),
        } for mn in M.minerals.values()], key=lambda x: (-x["mines"], x["name"]))

    def districts(self, q):
        M = self.M
        return [{"id": d["id"], "name": d["name"], "code": d["code"],
                 "state_id": d["state_id"],
                 "state": M.states[d["state_id"]]["name"]}
                for d in sorted(M.districts.values(),
                                key=lambda x: (M.states[x["state_id"]]["name"], x["name"]))]

    def areas(self, q):
        M = self.M
        out = []
        for a in sorted(M.areas.values(), key=lambda x: x["name"]):
            f = M.fields[a["mining_field_id"]]
            out.append({
                "id": a["id"], "name": a["name"], "code": a["code"],
                "field": f["name"], "field_type": f["field_type"],
                "state": M.states[f["state_id"]]["name"] if f.get("state_id") else None,
                "hq_district": (M.districts[a["hq_district_id"]]["name"]
                                if a["hq_district_id"] else None),
            })
        return out

    def grades(self, q):
        M = self.M
        return [{"id": g["id"], "code": g["code"],
                 "mineral": M.minerals[g["mineral_id"]]["name"],
                 "quality_label": M.minerals[g["mineral_id"]]["quality_label"],
                 "quality_unit": M.minerals[g["mineral_id"]]["quality_unit"],
                 "quality_min": g["quality_min"], "quality_max": g["quality_max"],
                 "basic_price": g["basic_price"]}
                for g in sorted(M.grades.values(),
                                key=lambda x: (M.minerals[x["mineral_id"]]["name"],
                                               -float(x["quality_max"])))]

    def companies(self, q):
        M = self.M
        counts = {}
        for m in M.mines.values():
            counts[m["company_id"]] = counts.get(m["company_id"], 0) + 1
        return sorted([{"id": c["id"], "name": c["name"], "company_type": c["company_type"],
                        "mines": counts.get(c["id"], 0)} for c in M.companies.values()],
                      key=lambda x: -x["mines"])

    def roles(self, q):
        M = self.M
        return [{"id": u["id"], "username": u["username"], "full_name": u["full_name"],
                 "role": M.roles[u["role_id"]]["name"], "district_id": u["district_id"],
                 "area_id": u["area_id"]} for u in M.users]

    def mines(self, q):
        M = self.M
        rows = list(M.mines.values())
        did = q.get("district_id")
        if did:
            rows = [m for m in rows if m["district_id"] == int(did)]
        aid = q.get("area_id")
        if aid:
            rows = [m for m in rows if m["area_id"] == int(aid)]
        if q.get("status"):
            rows = [m for m in rows if m["status"] == q["status"]]
        if q.get("mine_type"):
            rows = [m for m in rows if m["mine_type"] == q["mine_type"]]
        if q.get("q"):
            s = q["q"].lower()
            rows = [m for m in rows
                    if s in m["mine_name"].lower() or s in m["mine_code"].lower()
                    or s in m["block_name"].lower()]
        limit = int(q.get("limit", 100))
        offset = int(q.get("offset", 0))
        rows.sort(key=lambda m: m["id"])
        return [self.mine_row(m) for m in rows[offset:offset + limit]]

    def suggest(self, q):
        M = self.M
        s = (q.get("q") or "").lower()
        if not s:
            return []
        hits = []
        for m in M.mines.values():
            fields = [m["mine_name"], m["mine_code"], m["block_name"]]
            if not any(s in f.lower() for f in fields):
                continue
            score = max(_sim(s, f.lower()) for f in fields)
            hits.append((score, m))
        hits.sort(key=lambda x: (-x[0], x[1]["mine_name"]))
        out = []
        for score, m in hits[:int(q.get("limit", 10))]:
            out.append({"id": m["id"], "mine_code": m["mine_code"],
                        "mine_name": m["mine_name"], "block_name": m["block_name"],
                        "district": M.districts[m["district_id"]]["name"],
                        "area": M.areas[m["area_id"]]["name"], "score": round(score, 3)})
        return out

    def mine_detail(self, mine_id):
        M = self.M
        m = M.mines.get(mine_id)
        if not m:
            return None
        a = M.areas[m["area_id"]]
        v = M.villages.get(m["village_id"]) if m["village_id"] else None
        mine = dict(m)
        mine.pop("geom", None)
        mine.update({
            "area": a["name"], "area_code": a["code"],
            "field": M.fields[a["mining_field_id"]]["name"],
                 "field_type": M.fields[a["mining_field_id"]]["field_type"],
                 "mineral": M.minerals[[f for f in M.fields.values()
                                        if f["id"] == a["mining_field_id"]][0].get("id") and
                                       0] if False else None,
            "district": M.districts[m["district_id"]]["name"],
            "mandal": M.mandals[m["mandal_id"]]["name"] if m["mandal_id"] else None,
            "village": v["name"] if v else None,
            "village_population": v["population"] if v else None,
            "company": M.companies[m["company_id"]]["name"],
            "company_type": M.companies[m["company_id"]]["company_type"],
            "phone": M.companies[m["company_id"]]["phone"],
            "email": M.companies[m["company_id"]]["email"],
            "grant_date": iso(m["grant_date"]), "expiry_date": iso(m["expiry_date"]),
            "days_to_expiry": (m["expiry_date"] - TODAY).days,
        })

        grades = []
        for mg in sorted(M.grades_by_mine.get(mine_id, []),
                         key=lambda x: (not x["is_primary"], -float(x["share_pct"]))):
            g = M.grades[mg["grade_id"]]
            gmn = M.minerals[g["mineral_id"]]
            grades.append({"id": g["id"], "code": g["code"],
                           "quality_min": g["quality_min"], "quality_max": g["quality_max"],
                           "quality_label": gmn["quality_label"],
                           "quality_unit": gmn["quality_unit"],
                           "basic_price": g["basic_price"],
                           "is_primary": mg["is_primary"], "share_pct": mg["share_pct"]})

        production = []
        for p in M.prod_by_mine.get(mine_id, []):
            coal = float(p["rom_tonne"])
            ob = float(p["ob_removed_cum"])
            production.append({
                "period_start": iso(p["period_start"]), "period_end": iso(p["period_end"]),
                "rom_tonne": coal, "ob_removed_cum": ob,
                "beneficiated_tonne": p["beneficiated_tonne"],
                "closing_stock_t": p["closing_stock_t"], "working_days": p["working_days"],
                "entry_mode": p["entry_mode"],
                "stripping_ratio": r(ob / coal) if coal > 0 else None,
            })

        o = M.outstanding.get(mine_id)
        revenue = ({"total_demanded": o["total_demanded"], "total_paid": o["total_paid"],
                    "outstanding": o["outstanding"], "oldest_unpaid_due": iso(o["oldest_unpaid_due"])}
                   if o else {"total_demanded": 0, "total_paid": 0, "outstanding": 0,
                              "oldest_unpaid_due": None})

        boundaries = [{
            "id": b["id"], "version": b["version"], "is_current": b["is_current"],
            "source": b["source"], "survey_date": iso(b["survey_date"]),
            "accuracy_m": b["accuracy_m"], "quality": b["quality"],
            "valid_from": None, "valid_to": None,
            "computed_ha": r(area_ha(b["geom2d"]), 2),
        } for b in sorted([x for x in M.boundaries if x["mine_id"] == mine_id],
                          key=lambda x: x["version"])]

        seams = [{"id": s["id"], "seam_name": s["seam_name"],
                  "thickness_m": s["thickness_m"], "depth_m": s["depth_m"],
                  "gradient_deg": s["gradient_deg"], "workable": s["workable"],
                  "grade": M.grades[s["grade_id"]]["code"] if s["grade_id"] else None}
                 for s in M.seams if s["mine_id"] == mine_id]
        seams.sort(key=lambda x: x["depth_m"])

        outside_by_dump = {d["dump_id"]: d["outside_ha"] for d in M.v_dump_outside}
        dumps = [{"id": d["id"], "dump_name": d["dump_name"], "dump_type": d["dump_type"],
                  "volume_mcum": d["volume_mcum"], "height_m": d["height_m"],
                  "stability": d["stability"], "reclaimed": d["reclaimed"],
                  "dump_ha": r(area_ha(d["geom"]), 2),
                  "outside_ha": outside_by_dump.get(d["id"], 0.0)}
                 for d in M.dumps if d["mine_id"] == mine_id]

        conflicts = []
        for x in M.v_overlap:
            if x["mine_a_id"] == mine_id:
                conflicts.append({"other_mine_id": x["mine_b_id"],
                                  "other_mine_code": x["mine_b_code"],
                                  "other_mine": x["mine_b"], "overlap_ha": x["overlap_ha"]})
            elif x["mine_b_id"] == mine_id:
                conflicts.append({"other_mine_id": x["mine_a_id"],
                                  "other_mine_code": x["mine_a_code"],
                                  "other_mine": x["mine_a"], "overlap_ha": x["overlap_ha"]})

        protected = sorted([{k: p[k] for k in
                             ("layer_type", "reference_name", "intersects", "distance_m", "encroach_ha")}
                            for p in M.v_protected if p["mine_id"] == mine_id],
                           key=lambda x: (not x["intersects"], x["distance_m"]))

        fv = next((dict(f) for f in M.v_forest if f["mine_id"] == mine_id), None)
        if fv:
            fv.pop("geom", None)

        diversions = [{"proposal_no": d["proposal_no"], "stage": d["stage"],
                       "diverted_ha": d["diverted_ha"], "approved_on": iso(d["approved_on"]),
                       "ca_land_ha": d["ca_land_ha"]}
                      for d in M.diversions if d["mine_id"] == mine_id]

        subsidence = [{k: s[k] for k in
                       ("habitation", "population", "risk_level", "max_subsidence_m", "exposed_ha")}
                      for s in M.v_subsidence if s["mine_id"] == mine_id]

        pit = next((f for f in M.v_pit_beyond if f["mine_id"] == mine_id), None)
        pit = ({"survey_date": iso(pit["survey_date"]), "source": pit["source"],
                "pit_ha": pit["pit_ha"], "beyond_ha": pit["beyond_ha"]} if pit else None)

        chg = next((dict(c) for c in M.v_change if c["mine_id"] == mine_id), None)
        if chg:
            chg.pop("geom", None)
            chg.pop("outside_geom", None)
            chg["from_date"] = iso(chg["from_date"])
            chg["to_date"] = iso(chg["to_date"])

        vol = next((dict(v) for v in M.v_volumetric if v["mine_id"] == mine_id), None)
        if vol:
            vol["survey_date"] = iso(vol["survey_date"])

        slippage = [{**{k: s[k] for k in
                        ("declared_grade", "declared_band", "assayed_value", "analysed_grade",
                         "declared_price", "analysed_price", "price_gap_per_t", "lab")},
                     "sampled_on": iso(s["sampled_on"])}
                    for s in M.v_slippage if s["mine_id"] == mine_id][:12]

        incidents = [{"occurred_on": iso(i["occurred_on"]), "category": i["category"],
                      "severity": i["severity"], "dgms_ref": i["dgms_ref"], "closed": i["closed"]}
                     for i in M.incidents_by_mine.get(mine_id, [])]

        docs = [{"id": d["id"], "category": d["category"], "title": d["title"],
                 "version": d["version"], "status": d["status"],
                 "valid_until": iso(d["valid_until"]), "uploaded_at": None,
                 "page_count": d["page_count"], "ocr_status": d["ocr_status"],
                 "fields": len(M.fields_by_doc.get(d["id"], [])),
                 "expired": bool(d["valid_until"] and d["valid_until"] < TODAY)}
                for d in M.docs_by_mine.get(mine_id, [])]
        doc_issues = [x for x in M.v_doc_discrepancy if x["mine_id"] == mine_id]

        penalties = [{"reason": p["reason"], "amount": p["amount"],
                      "levied_on": iso(p["levied_on"]), "paid": p["paid"]}
                     for p in M.penalties if p["mine_id"] == mine_id]

        return {"mine": mine, "grades": grades, "production": production, "revenue": revenue,
                "boundaries": boundaries, "seams": seams, "dumps": dumps,
                "conflicts": conflicts, "protected_proximity": protected, "forest": fv,
                "diversions": diversions, "subsidence": subsidence, "pit": pit,
                "volumetrics": vol, "change_detection": chg,
                "grade_slippage": slippage, "incidents": incidents,
                "documents": docs, "document_discrepancies": doc_issues,
                "penalties": penalties}

    # ---- geojson layers
    def mines_geojson(self, q):
        M = self.M
        feats = []
        for mid, b in M.current_boundary.items():
            m = M.mines[mid]
            if q.get("district_id") and m["district_id"] != int(q["district_id"]):
                continue
            if q.get("area_id") and m["area_id"] != int(q["area_id"]):
                continue
            if q.get("status") and m["status"] != q["status"]:
                continue
            if q.get("mine_type") and m["mine_type"] != q["mine_type"]:
                continue
            if q.get("mineral_id") and m["mineral_id"] != int(q["mineral_id"]):
                continue
            if q.get("state_id"):
                if M.districts[m["district_id"]]["state_id"] != int(q["state_id"]):
                    continue
            feats.append(self.feat(b["geom2d"], {
                "id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "status": m["status"], "mine_type": m["mine_type"],
                "area": M.areas[m["area_id"]]["name"],
                "district": M.districts[m["district_id"]]["name"],
                "state": M.states[M.districts[m["district_id"]]["state_id"]]["name"],
                "mineral": M.minerals[m["mineral_id"]]["name"],
                "lease_area_ha": m["lease_area_ha"],
                "rated_capacity_mtpa": m["rated_capacity_mtpa"],
                "days_to_expiry": (m["expiry_date"] - TODAY).days,
            }, mid))
        return self.fc(feats)

    def reference_geojson(self, layer_type):
        feats = [self.feat(rl["geom"], {
            "id": rl["id"], "name": rl["name"], "layer_type": rl["layer_type"],
            "is_sensitive": rl["is_sensitive"], "source": rl["source"],
            "population": (rl.get("attributes") or {}).get("population"),
        }, rl["id"]) for rl in self.M.reference if rl["layer_type"] == layer_type]
        return self.fc(feats)

    def pits_geojson(self, q):
        return self.fc([self.feat(p["geom2d"], {
            "mine_id": p["mine_id"], "survey_date": iso(p["survey_date"]),
            "source": p["source"], "max_depth_m": p["max_depth_m"]}, p["id"])
            for p in self.M.latest_pit.values()])

    def dumps_geojson(self, q):
        return self.fc([self.feat(d["geom"], {
            "mine_id": d["mine_id"], "dump_name": d["dump_name"],
            "dump_type": d["dump_type"], "volume_mcum": d["volume_mcum"],
            "stability": d["stability"], "reclaimed": d["reclaimed"]}, d["id"])
            for d in self.M.dumps])

    def subsidence_geojson(self, q):
        return self.fc([self.feat(s["geom"], {
            "mine_id": s["mine_id"], "risk_level": s["risk_level"],
            "max_subsidence_m": s["max_subsidence_m"],
            "last_survey": iso(as_date(s["last_survey"]))}, s["id"])
            for s in self.M.subsidence])

    def seams_geojson(self, q):
        M = self.M
        mid = q.get("mine_id")
        rows = [s for s in M.seams if not mid or s["mine_id"] == int(mid)]
        return self.fc([self.feat(s["geom"], {
            "mine_id": s["mine_id"], "seam_name": s["seam_name"],
            "thickness_m": s["thickness_m"], "depth_m": s["depth_m"],
            "grade": M.grades[s["grade_id"]]["code"] if s["grade_id"] else None,
            "workable": s["workable"]}, s["id"]) for s in rows])

    def boundary_versions_geojson(self, mine_id):
        rows = sorted([b for b in self.M.boundaries if b["mine_id"] == mine_id],
                      key=lambda x: x["version"])
        return self.fc([self.feat(b["geom2d"], {
            "version": b["version"], "is_current": b["is_current"], "source": b["source"],
            "survey_date": iso(b["survey_date"]), "accuracy_m": b["accuracy_m"],
            "quality": b["quality"], "valid_from": None, "valid_to": None}, b["id"])
            for b in rows])

    # ---- analysis
    def buffer(self, q):
        M = self.M
        # mine_id is required, and reading it straight out of the query
        # turned a missing parameter into "KeyError: 'mine_id'" with a 500.
        # A 500 says the server is broken; this is the caller's mistake and
        # the answer has to say which parameter and what it should be.
        try:
            mid = int(q["mine_id"])
        except KeyError:
            return {"__error__": 400,
                    "detail": "mine_id is required"}
        except (TypeError, ValueError):
            return {"__error__": 400,
                    "detail": f"mine_id must be an integer, got "
                              f"{q.get('mine_id')!r}"}
        try:
            dist = float(q.get("distance_m", 1000))
        except (TypeError, ValueError):
            return {"__error__": 400,
                    "detail": f"distance_m must be a number, got "
                              f"{q.get('distance_m')!r}"}
        b = M.current_boundary.get(mid)
        if not b:
            return {"buffer": self.fc([]), "mines_within": [], "reference_within": []}
        gb = b["geom2d"]
        lat0 = lat_of(gb)
        buf = from_m(to_m(gb, lat0).buffer(dist), lat0)

        mines_within = []
        for oid, ob in M.current_boundary.items():
            if oid == mid:
                continue
            d = dist_m(gb, ob["geom2d"])
            if d <= dist:
                om = M.mines[oid]
                mines_within.append({"id": oid, "mine_code": om["mine_code"],
                                     "mine_name": om["mine_name"], "status": om["status"],
                                     "mine_type": om["mine_type"], "distance_m": r(d, 1)})
        mines_within.sort(key=lambda x: x["distance_m"])

        refs = []
        for rl in M.reference:
            d = dist_m(gb, rl["geom"])
            if d <= dist:
                refs.append({"id": rl["id"], "name": rl["name"], "layer_type": rl["layer_type"],
                             "is_sensitive": rl["is_sensitive"], "distance_m": r(d, 1),
                             "intersects": gb.intersects(rl["geom"])})
        refs.sort(key=lambda x: x["distance_m"])

        return {"buffer": self.fc([self.feat(buf, {"mine_id": mid, "distance_m": dist})]),
                "mines_within": mines_within, "reference_within": refs}

    def overlap(self, q):
        return [{k: x[k] for k in ("mine_a_id", "mine_b_id", "mine_a_code", "mine_b_code",
                                   "mine_a", "mine_b", "overlap_ha")}
                for x in sorted(self.M.v_overlap, key=lambda x: -x["overlap_ha"])]

    def overlap_geojson(self, q):
        return self.fc([self.feat(x["geom"], {
            "mine_a_id": x["mine_a_id"], "mine_b_id": x["mine_b_id"],
            "mine_a_code": x["mine_a_code"], "mine_b_code": x["mine_b_code"],
            "overlap_ha": x["overlap_ha"]}) for x in self.M.v_overlap])

    def proximity(self, q):
        only = str(q.get("only_encroaching", "")).lower() in ("1", "true", "yes")
        rows = [p for p in self.M.v_protected if p["intersects"]] if only else list(self.M.v_protected)
        rows.sort(key=lambda x: (not x["intersects"], -(x["encroach_ha"] or 0), x["distance_m"]))
        return rows[:250]

    def dump_outside(self, q):
        out = []
        for d in sorted(self.M.v_dump_outside, key=lambda x: -x["outside_ha"]):
            row = {k: d[k] for k in ("dump_id", "mine_id", "mine_code", "mine_name", "dump_name",
                                     "dump_type", "volume_mcum", "stability", "dump_ha", "outside_ha")}
            row["pct_outside"] = r(100.0 * d["outside_ha"] / d["dump_ha"], 1) if d["dump_ha"] else None
            out.append(row)
        return out

    def dump_outside_geojson(self, q):
        return self.fc([self.feat(d["geom"], {
            "mine_id": d["mine_id"], "mine_code": d["mine_code"],
            "dump_name": d["dump_name"], "outside_ha": d["outside_ha"]}, d["dump_id"])
            for d in self.M.v_dump_outside])

    def pit_beyond(self, q):
        out = []
        for p in sorted(self.M.v_pit_beyond, key=lambda x: -x["beyond_ha"]):
            out.append({"mine_id": p["mine_id"], "mine_code": p["mine_code"],
                        "mine_name": p["mine_name"], "survey_date": iso(p["survey_date"]),
                        "source": p["source"], "pit_ha": p["pit_ha"], "beyond_ha": p["beyond_ha"],
                        "pct_beyond": r(100.0 * p["beyond_ha"] / p["pit_ha"], 1) if p["pit_ha"] else None})
        return out

    def pit_beyond_geojson(self, q):
        return self.fc([self.feat(p["geom"], {
            "mine_id": p["mine_id"], "mine_code": p["mine_code"],
            "beyond_ha": p["beyond_ha"]}, p["mine_id"]) for p in self.M.v_pit_beyond])

    def forest_violation(self, q):
        rows = [f for f in self.M.v_forest if (f["undiverted_ha"] or 0) > 0.01]
        rows.sort(key=lambda x: -x["undiverted_ha"])
        return [{k: f[k] for k in ("mine_id", "mine_code", "mine_name", "forest_in_lease_ha",
                                   "diverted_ha", "undiverted_ha", "no_diversion_on_record")}
                for f in rows]

    def forest_violation_geojson(self, q):
        return self.fc([self.feat(f["geom"], {
            "mine_id": f["mine_id"], "mine_code": f["mine_code"],
            "undiverted_ha": f["undiverted_ha"],
            "no_diversion_on_record": f["no_diversion_on_record"]}, f["mine_id"])
            for f in self.M.v_forest if (f["undiverted_ha"] or 0) > 0.01 and f["geom"]])

    def subsidence_exposure(self, q):
        order = {"High": 3, "Moderate": 2, "Low": 1}
        return sorted(self.M.v_subsidence,
                      key=lambda x: (-order.get(x["risk_level"], 0), -(x["population"] or 0)))

    # ---- exploration / prospectivity
    def blocks_geojson(self, q):
        M = self.M
        assessed = {a["block_id"]: a for a in self._block_assessments()}
        feats = []
        for b in M.blocks:
            a = assessed.get(b["id"], {})
            feats.append(self.feat(b["geom"], {
                "id": b["id"], "block_code": b["block_code"], "name": b["name"],
                "source": b["source"], "delineated_on": iso(b["delineated_on"]),
                "verdict": a.get("verdict"),
                "recoverable_mt": a.get("resource", {}).get("recoverable_mt"),
                "method": a.get("method", {}).get("method"),
            }, b["id"]))
        return self.fc(feats)

    def boreholes_geojson(self, q):
        M = self.M
        bid = q.get("block_id")
        rows = [b for b in M.boreholes if not bid or b["block_id"] == int(bid)]
        return self.fc([self.feat(b["geom"], {
            "id": b["id"], "bh_code": b["bh_code"], "block_id": b["block_id"],
            "total_depth_m": b["total_depth_m"], "mineralised": b["mineralised"],
            "net_thickness_m": r(b["net_thickness_m"], 2),
            "first_seam_depth_m": r(b["first_seam_depth_m"], 1),
            "weighted_quality": r(b["weighted_quality"], 0),
            "drilled_on": iso(b["drilled_on"]), "agency": b["agency"],
        }, b["id"]) for b in rows])

    def _block_assessments(self):
        if getattr(self, "_cache", None) is None:
            out = []
            for b in self.M.blocks:
                a = _assess_polygon(self.M, b["geom"], name=b["name"],
                                    mineral_id=b.get("mineral_id"))
                a.pop("_available_geom", None)
                a["block_id"] = b["id"]
                a["block_code"] = b["block_code"]
                a["district"] = (self.M.districts.get(b["district_id"]) or {}).get("name")
                a["area"] = (self.M.areas.get(b["area_id"]) or {}).get("name")
                out.append(a)
            out.sort(key=prosp.rank_key)
            self._cache = out
        return self._cache

    def prospectivity(self, q):
        rows = self._block_assessments()
        v = q.get("verdict")
        if v:
            rows = [a for a in rows if a["verdict"] == v]
        return rows

    def block_assess(self, block_id):
        M = self.M
        b = next((x for x in M.blocks if x["id"] == block_id), None)
        if not b:
            return None
        a = _assess_polygon(M, b["geom"], name=b["name"],
                            mineral_id=b.get("mineral_id"))
        avail = a.pop("_available_geom", None)
        a["block_id"] = b["id"]
        a["block_code"] = b["block_code"]
        a["district"] = (M.districts.get(b["district_id"]) or {}).get("name")
        a["area"] = (M.areas.get(b["area_id"]) or {}).get("name")
        a["available_geojson"] = self.fc(
            [self.feat(avail, {"block_id": b["id"], "kind": "available"})]) if avail else self.fc([])
        a["boreholes"] = [{
            "bh_code": x["bh_code"], "total_depth_m": x["total_depth_m"],
            "mineralised": x["mineralised"], "net_thickness_m": r(x["net_thickness_m"], 2),
            "first_seam_depth_m": r(x["first_seam_depth_m"], 1),
            "weighted_quality": r(x["weighted_quality"], 0), "seams": len(x["seams"]),
        } for x in M.boreholes if b["geom"].contains(x["geom"])]
        return a

    def assess_point(self, q):
        """Scan arbitrary ground - the 'what is under here?' question."""
        try:
            lon = float(q["lon"])
            lat = float(q["lat"])
        except (KeyError, ValueError):
            # 400, not a 200 carrying a "detail": a client cannot tell an
            # error object from a result by looking at the status otherwise,
            # and the one that matters here is a scan that silently did not
            # happen.
            return {"__error__": 400,
                    "detail": "lon and lat are required"}
        radius = float(q.get("radius_m", 1500))
        radius = max(200.0, min(8000.0, radius))
        from shapely.geometry import Point
        circle = from_m(to_m(Point(lon, lat), lat).buffer(radius), lat)
        a = _assess_polygon(self.M, circle,
                            name=f"Scan {lat:.4f}, {lon:.4f} r={radius:.0f} m")
        avail = a.pop("_available_geom", None)
        a["scan"] = {"lon": lon, "lat": lat, "radius_m": radius}
        a["scan_geojson"] = self.fc([self.feat(circle, {"kind": "scan"})])
        a["available_geojson"] = self.fc(
            [self.feat(avail, {"kind": "available"})]) if avail else self.fc([])
        # Which delineated blocks, if any, does this scan touch?
        a["blocks_touched"] = [
            {"block_id": b["id"], "block_code": b["block_code"], "name": b["name"]}
            for b in self.M.blocks if circle.intersects(b["geom"])]
        return a

    def sweep(self, q):
        """
        Sweep a whole area on a grid instead of one point at a time.

        The point scan answers "what is here?". This answers "where should we
        look?", which is the question that actually precedes it. Cells are
        square rather than circular so they tile without gaps or double
        counting - a sweep whose cells overlap would report the same tonnage
        more than once.
        """
        from shapely.geometry import box

        M = self.M
        cell_km = max(0.5, min(10.0, float(q.get("cell_km", 2.0))))

        if q.get("bbox"):
            try:
                x1, y1, x2, y2 = [float(v) for v in q["bbox"].split(",")]
            except ValueError:
                return {"__error__": 400,
                        "detail": "bbox must be minLon,minLat,maxLon,maxLat"}
        else:
            geoms = []
            did = q.get("district_id")
            aid = q.get("area_id")
            for b in M.blocks:
                m_ = None
                if did and b["district_id"] != int(did):
                    continue
                if aid and b["area_id"] != int(aid):
                    continue
                geoms.append(b["geom"])
            if not geoms:
                return {"detail": "no prospect blocks in that selection"}
            xs1, ys1, xs2, ys2 = zip(*[g.bounds for g in geoms])
            pad = 0.02
            x1, y1, x2, y2 = min(xs1) - pad, min(ys1) - pad, max(xs2) + pad, max(ys2) + pad

        lat0 = (y1 + y2) / 2.0
        dlat = cell_km * 1000.0 / MLAT
        dlon = cell_km * 1000.0 / mlon(lat0)

        cells = []
        y = y1
        while y < y2:
            x = x1
            while x < x2:
                cells.append(box(x, y, min(x + dlon, x2), min(y + dlat, y2)))
                x += dlon
            y += dlat

        # Guard the obvious foot-gun: a fine grid over a big extent is a very
        # long wait, and silently truncating would be worse than refusing.
        if len(cells) > 4000:
            return {"detail": f"{len(cells)} cells at {cell_km} km - "
                              f"widen the cell size or narrow the area"}

        feats = []
        ranked = []
        counts = {}
        for i, c in enumerate(cells):
            a = _assess_indexed(M, c, name=f"Cell {i + 1}")
            v = a["verdict"]
            counts[v] = counts.get(v, 0) + 1
            if v == "Insufficient data" and a["resource"]["boreholes"] == 0:
                continue                      # undrilled ground: nothing to draw
            props = {
                "cell": i + 1,
                "verdict": v,
                "recoverable_mt": a["resource"]["recoverable_mt"],
                "net_thickness_m": a["resource"]["net_thickness_m"],
                "mean_depth_m": a["resource"]["mean_depth_m"],
                "confidence": a["resource"]["confidence"],
                "method": a["method"]["method"],
                "available_pct": a["land"]["available_pct"],
                "boreholes": a["resource"]["boreholes"],
            }
            feats.append(self.feat(c, props, i + 1))
            if a["resource"]["recoverable_mt"]:
                ranked.append({**props,
                               "lon": round(c.centroid.x, 6),
                               "lat": round(c.centroid.y, 6),
                               "reasons": a["reasons"]})

        ranked.sort(key=lambda r: -(r["recoverable_mt"] or 0))
        return {
            "cells": self.fc(feats),
            "ranked": ranked[:60],
            "summary": {
                "cell_km": cell_km,
                "cells_total": len(cells),
                "cells_with_data": len(feats),
                "verdicts": counts,
                "bbox": [x1, y1, x2, y2],
                "total_recoverable_mt": round(
                    sum(r["recoverable_mt"] or 0 for r in ranked), 2),
            },
        }

    def doc_search(self, q):
        """
        Full-text search across page text.

        Pages awaiting OCR are reported separately rather than silently
        omitted. A search that quietly skips a third of the repository is
        worse than one that says how much it could not read.
        """
        M = self.M
        term = (q.get("q") or "").strip().lower()
        if not term:
            return {"hits": [], "unreadable_pages": 0, "detail": "q is required"}
        words = [w for w in re.split(r"\W+", term) if w]
        hits = []
        unreadable = 0
        for pg in M.doc_pages:
            txt = pg.get("text")
            if not txt:
                unreadable += 1
                continue
            low = txt.lower()
            if not all(w in low for w in words):
                continue
            d = M.docs_by_id.get(pg["document_id"])
            if not d:
                continue
            mine = M.mines.get(d["mine_id"], {})
            i = low.find(words[0])
            a, b = max(0, i - 70), min(len(txt), i + 140)
            hits.append({
                "document_id": d["id"], "page_no": pg["page_no"],
                "mine_id": d["mine_id"], "mine_code": mine.get("mine_code"),
                "mine_name": mine.get("mine_name"),
                "category": d["category"], "ocr_status": d["ocr_status"],
                "snippet": ("… " if a else "") + " ".join(txt[a:b].split()) + " …",
            })
        return {"hits": hits[:int(q.get("limit", 50))],
                "total": len(hits), "unreadable_pages": unreadable}

    def doc_detail(self, doc_id):
        M = self.M
        d = M.docs_by_id.get(doc_id)
        if not d:
            return None
        pages = sorted(M.pages_by_doc.get(doc_id, []), key=lambda x: x["page_no"])
        mine = M.mines.get(d["mine_id"], {})
        return {
            "document": {
                "id": d["id"], "mine_id": d["mine_id"],
                "mine_code": mine.get("mine_code"), "mine_name": mine.get("mine_name"),
                "category": d["category"], "title": d["title"],
                "status": d["status"], "valid_until": iso(d["valid_until"]),
                "page_count": d["page_count"], "ocr_status": d["ocr_status"],
                "ocr_engine": d["ocr_engine"],
            },
            "pages": [{"page_no": p_["page_no"], "text": p_.get("text"),
                       "ocr_confidence": p_.get("ocr_confidence")} for p_ in pages],
            "fields": [{k: (iso(v) if k == "value_date" else v)
                        for k, v in f.items()}
                       for f in M.fields_by_doc.get(doc_id, [])],
            "discrepancies": [x for x in M.v_doc_discrepancy
                              if x["document_id"] == doc_id],
        }

    def doc_discrepancies(self, q):
        """Documents whose stated figures contradict the master record."""
        return self.M.v_doc_discrepancy[:int(q.get("limit", 100))]

    def doc_coverage(self, q):
        """How much of the repository is actually searchable."""
        M = self.M
        by_status = {}
        for d in M.docs:
            by_status[d["ocr_status"]] = by_status.get(d["ocr_status"], 0) + 1
        pages_total = len(M.doc_pages)
        pages_text = sum(1 for p_ in M.doc_pages if p_.get("text"))
        return {
            "documents": len(M.docs),
            "by_ocr_status": by_status,
            "pages_total": pages_total,
            "pages_searchable": pages_text,
            "pages_awaiting_ocr": pages_total - pages_text,
            "searchable_pct": r(100.0 * pages_text / pages_total, 1) if pages_total else 0,
            "fields_extracted": sum(len(v) for v in M.fields_by_doc.values()),
            "documents_with_fields": len(M.fields_by_doc),
        }

    def change_layer(self, q):
        return self.fc([self.feat(c["geom"], {
            "detection_id": c["detection_id"], "mine_id": c["mine_id"],
            "mine_code": c["mine_code"], "change_ha": c["change_ha"],
            "outside_boundary_ha": c["outside_boundary_ha"],
            "from_date": iso(c["from_date"]), "to_date": iso(c["to_date"]),
        }, c["detection_id"]) for c in self.M.v_change])

    def change_outside_layer(self, q):
        return self.fc([self.feat(c["outside_geom"], {
            "mine_id": c["mine_id"], "mine_code": c["mine_code"],
            "outside_boundary_ha": c["outside_boundary_ha"],
        }, c["detection_id"]) for c in self.M.v_change if c["outside_geom"]])

    def change_alerts(self, q):
        """
        New ground broken outside the sanctioned boundary between two dates.

        The automated form of the swipe tool: the same before/after comparison,
        made by arithmetic on reflectance rather than by eye, over every mine
        at once. Each row carries the threshold and the scene correction that
        produced it, so the finding can be reproduced or disputed.
        """
        return [{k: v for k, v in c.items() if k not in ("geom", "outside_geom")}
                for c in self.M.v_change[:int(q.get("limit", 100))]]

    def volumetrics(self, q):
        """
        Surveyed void against the monthly returns.

        A ratio near 1.0 means the hole in the ground matches what was
        reported out of it. Materially above 1.0 means material left the site
        that no return accounts for. Below 1.0 usually means the survey is
        stale rather than that coal was invented.
        """
        thr = float(q.get("min_ratio", 1.0))
        rows = [v for v in self.M.v_volumetric
                if (v["ratio_surveyed_to_accounted"] or 0) >= thr]
        return rows[:int(q.get("limit", 100))]

    # ---- MIS
    def summary(self, q):
        M = self.M
        mines = list(M.mines.values())
        producing = [m for m in mines if m["status"] == "Producing"]
        demanded = sum(o["total_demanded"] for o in M.outstanding.values())
        collected = sum(o["total_paid"] for o in M.outstanding.values())

        totals = {
            "total_mines": len(mines),
            "producing_mines": len(producing),
            "underground_mines": sum(1 for m in mines if m["mine_type"] == "Underground"),
            "total_area_ha": r(sum(float(m["lease_area_ha"]) for m in mines)),
            "rated_mtpa": r(sum(float(m["rated_capacity_mtpa"]) for m in producing)),
            "expiring_365d": sum(1 for m in mines
                                 if 0 <= (m["expiry_date"] - TODAY).days <= 365),
            "overlap_conflicts": len(M.v_overlap),
            "protected_encroachments": sum(1 for p in M.v_protected if p["intersects"]),
            "dumps_outside": len(M.v_dump_outside),
            "pits_beyond": len(M.v_pit_beyond),
            "forest_violations": sum(1 for f in M.v_forest if (f["undiverted_ha"] or 0) > 0.01),
            "subsidence_exposures": len(M.v_subsidence),
            "change_alerts": len(M.v_change),
        }
        revenue = {"demanded": r(demanded), "collected": r(collected),
                   "outstanding": r(demanded - collected),
                   "collection_efficiency_pct": r(100.0 * collected / demanded, 1) if demanded else 0}

        by_district = []
        for d in M.districts.values():
            ms = [m for m in mines if m["district_id"] == d["id"]]
            by_district.append({
                "district_id": d["id"], "district": d["name"], "mines": len(ms),
                "producing": sum(1 for m in ms if m["status"] == "Producing"),
                "mtpa": r(sum(float(m["rated_capacity_mtpa"]) for m in ms)),
                "outstanding": r(sum(M.outstanding.get(m["id"], {}).get("outstanding", 0) for m in ms)),
            })
        by_district.sort(key=lambda x: -x["mines"])

        by_area = []
        for a in M.areas.values():
            ms = [m for m in mines if m["area_id"] == a["id"]]
            by_area.append({"area_id": a["id"], "area": a["name"], "code": a["code"],
                            "mines": len(ms),
                            "mtpa": r(sum(float(m["rated_capacity_mtpa"]) for m in ms))})
        by_area.sort(key=lambda x: -(x["mtpa"] or 0))

        gcount = {}
        for mg in M.mine_grades:
            gcount[mg["grade_id"]] = gcount.get(mg["grade_id"], 0) + 1
        by_grade = [{"grade": g["code"], "quality_min": g["quality_min"], "quality_max": g["quality_max"],
                     "basic_price": g["basic_price"], "mines": gcount.get(g["id"], 0)}
                    for g in sorted(M.grades.values(), key=lambda x: -x["quality_max"])]

        def tally(key):
            c = {}
            for m in mines:
                c[m[key]] = c.get(m[key], 0) + 1
            return sorted([{key: k, "mines": v} for k, v in c.items()], key=lambda x: -x["mines"])

        by_type = tally("mine_type")
        by_status = tally("status")

        months = {}
        for p in M.production:
            k = p["period_start"]
            e = months.setdefault(k, [0.0, 0.0])
            e[0] += float(p["rom_tonne"])
            e[1] += float(p["ob_removed_cum"])
        production_trend = [{"month": iso(k), "coal_t": round(v[0]), "ob_cum": round(v[1]),
                             "stripping_ratio": r(v[1] / v[0]) if v[0] else None}
                            for k, v in sorted(months.items())]

        modes = {}
        for d in M.despatch:
            modes[d["mode"]] = modes.get(d["mode"], 0.0) + float(d["quantity_t"])
        despatch_mix = sorted([{"mode": k, "quantity_t": round(v)} for k, v in modes.items()],
                              key=lambda x: -x["quantity_t"])

        return {"totals": totals, "revenue": revenue, "by_district": by_district,
                "by_area": by_area, "by_grade": by_grade, "by_type": by_type,
                "by_status": by_status, "production_trend": production_trend,
                "despatch_mix": despatch_mix}

    # ---- analytics
    def production_anomalies(self, q):
        M = self.M
        thr = float(q.get("threshold", 3.5))
        out = []
        for mid, rows in M.prod_by_mine.items():
            if len(rows) < 6:
                continue
            qtys = [float(p["rom_tonne"]) for p in rows]
            med = statistics.median(qtys)
            mad = statistics.median([abs(x - med) for x in qtys])
            if mad <= 0:
                continue
            m = M.mines[mid]
            cap_m = float(m["rated_capacity_mtpa"]) * 1e6 / 12.0
            for p in rows:
                v = float(p["rom_tonne"])
                z = 0.6745 * (v - med) / mad
                if abs(z) < thr:
                    continue
                out.append({
                    "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                    "district": M.districts[m["district_id"]]["name"],
                    "area": M.areas[m["area_id"]]["name"],
                    "period_start": iso(p["period_start"]), "rom_tonne": r(v),
                    "median_qty": r(med), "robust_z": r(z),
                    "times_median": r(v / med) if med else None,
                    "rated_capacity_mtpa": m["rated_capacity_mtpa"],
                    "pct_of_monthly_capacity": r(100.0 * v / cap_m, 1) if cap_m else None,
                })
        out.sort(key=lambda x: -abs(x["robust_z"]))
        return out[:int(q.get("limit", 50))]

    def stripping_anomalies(self, q):
        return [{**x, "period_start": iso(x["period_start"])}
                for x in self.M.v_stripping[:int(q.get("limit", 50))]]

    def grade_slippage(self, q):
        return [{**x, "sampled_on": iso(x["sampled_on"])}
                for x in self.M.v_slippage[:int(q.get("limit", 50))]]

    def watchlist(self, q):
        M = self.M
        sig = {}

        def add(mid, key, val):
            s = sig.setdefault(mid, {"overlap_ha": 0.0, "encroach_ha": 0.0, "pit_beyond_ha": 0.0,
                                     "dump_outside_ha": 0.0, "undiverted_forest_ha": 0.0,
                                     "stripping_events": 0, "unexplained_output_t": 0.0,
                                     "slippage_events": 0, "unaccounted_mcum": 0.0,
                                     "change_outside_ha": 0.0})
            s[key] += val

        for x in M.v_overlap:
            add(x["mine_a_id"], "overlap_ha", x["overlap_ha"])
            add(x["mine_b_id"], "overlap_ha", x["overlap_ha"])
        for p in M.v_protected:
            if p["intersects"]:
                add(p["mine_id"], "encroach_ha", p["encroach_ha"] or 0)
        for p in M.v_pit_beyond:
            add(p["mine_id"], "pit_beyond_ha", p["beyond_ha"])
        for d in M.v_dump_outside:
            add(d["mine_id"], "dump_outside_ha", d["outside_ha"])
        for f in M.v_forest:
            if (f["undiverted_ha"] or 0) > 0.01:
                add(f["mine_id"], "undiverted_forest_ha", f["undiverted_ha"])
        for s in M.v_stripping:
            add(s["mine_id"], "stripping_events", 1)
            add(s["mine_id"], "unexplained_output_t", max(s["unexplained_output_t"], 0))
        for s in M.v_slippage:
            add(s["mine_id"], "slippage_events", 1)
        for c in M.v_change:
            add(c["mine_id"], "change_outside_ha", float(c["outside_boundary_ha"]))
        for v in M.v_volumetric:
            excess = (v["ratio_surveyed_to_accounted"] or 0) - 1.0
            if excess > 0.35:
                add(v["mine_id"], "unaccounted_mcum", max(v["unaccounted_mcum"], 0))

        out = []
        for mid, s in sig.items():
            m = M.mines[mid]
            lease = float(m["lease_area_ha"]) or 1.0
            pit_pct = 100.0 * s["pit_beyond_ha"] / lease
            # Must stay identical to the SQL in api/main.py — see the comment
            # there for why the multipliers are what they are.
            score = (min(25, pit_pct * 0.8)
                     + min(20, s["unaccounted_mcum"] * 2)
                     + min(15, s["change_outside_ha"] * 0.25)
                     + min(20, s["stripping_events"] * 7)
                     + min(20, s["undiverted_forest_ha"] * 0.08)
                     + min(12, s["dump_outside_ha"] * 0.15)
                     + min(12, s["slippage_events"] * 1.5)
                     + min(6, s["overlap_ha"] * 0.1)
                     + min(5, s["encroach_ha"] * 0.03))
            out.append({
                "pit_beyond_pct": r(pit_pct, 1),
                "mine_id": mid, "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                "district": M.districts[m["district_id"]]["name"],
                "area": M.areas[m["area_id"]]["name"], "status": m["status"],
                "mine_type": m["mine_type"],
                "overlap_ha": r(s["overlap_ha"], 3), "encroach_ha": r(s["encroach_ha"], 3),
                "pit_beyond_ha": r(s["pit_beyond_ha"], 3),
                "dump_outside_ha": r(s["dump_outside_ha"], 3),
                "undiverted_forest_ha": r(s["undiverted_forest_ha"], 3),
                "stripping_events": s["stripping_events"],
                "unexplained_output_t": round(s["unexplained_output_t"]),
                "unaccounted_mcum": r(s["unaccounted_mcum"], 3),
                "change_outside_ha": r(s["change_outside_ha"], 2),
                "slippage_events": s["slippage_events"],
                "risk_score": r(score, 1),
            })
        out.sort(key=lambda x: -x["risk_score"])
        return out[:int(q.get("limit", 25))]

    def reconciliation(self, q):
        M = self.M
        desp = {}
        for d in M.despatch:
            k = (d["mine_id"], date(d["despatch_date"].year, d["despatch_date"].month, 1))
            desp[k] = desp.get(k, 0.0) + float(d["quantity_t"])
        out = []
        for mid, rows in M.prod_by_mine.items():
            m = M.mines[mid]
            prev = None
            for p in rows:
                dt = desp.get((mid, p["period_start"]), 0.0)
                if prev is not None:
                    un = prev + float(p["rom_tonne"]) - dt - float(p["closing_stock_t"])
                    out.append({"mine_id": mid, "mine_code": m["mine_code"],
                                "mine_name": m["mine_name"], "period_start": iso(p["period_start"]),
                                "rom_tonne": r(float(p["rom_tonne"])),
                                "despatched_t": r(dt), "opening_stock_t": r(prev),
                                "closing_stock_t": r(float(p["closing_stock_t"])),
                                "unreconciled_t": r(un)})
                prev = float(p["closing_stock_t"])
        out.sort(key=lambda x: -abs(x["unreconciled_t"]))
        return out[:int(q.get("limit", 50))]

    def expiring(self, q):
        M = self.M
        days = int(q.get("days", 730))
        rows = [m for m in M.mines.values() if 0 <= (m["expiry_date"] - TODAY).days <= days]
        rows.sort(key=lambda m: m["expiry_date"])
        return [{"id": m["id"], "mine_code": m["mine_code"], "mine_name": m["mine_name"],
                 "district": M.districts[m["district_id"]]["name"],
                 "expiry_date": iso(m["expiry_date"]),
                 "days_to_expiry": (m["expiry_date"] - TODAY).days, "status": m["status"]}
                for m in rows]

    def clearance_expiry(self, q):
        M = self.M
        days = int(q.get("days", 365))
        # Documents now come from the seed rather than being derived here, so
        # this reads M.docs. The old derived list is gone.
        rows = [d for d in M.docs
                if d["valid_until"] and (d["valid_until"] - TODAY).days <= days]
        rows.sort(key=lambda d: d["valid_until"])
        out = []
        for d in rows[:100]:
            m = M.mines[d["mine_id"]]
            out.append({"id": d["id"], "mine_id": d["mine_id"], "mine_code": m["mine_code"],
                        "mine_name": m["mine_name"],
                        "district": M.districts[m["district_id"]]["name"],
                        "category": d["category"], "valid_until": iso(d["valid_until"]),
                        "days_to_expiry": (d["valid_until"] - TODAY).days})
        return out


def _influence_area_ha(ore_bh, available, lat0, spacing):
    """
    Available ground that the drilling actually supports.

    Union of a radius of influence around every coal-bearing hole, clipped to
    the legally available area. This is what tonnage is computed on.
    """
    if not ore_bh or available is None or available.is_empty:
        return 0.0
    r = prosp.influence_radius_m(spacing)
    circles = [to_m(b["geom"], lat0).buffer(r) for b in ore_bh]
    infl_m = unary_union(circles)
    infl = from_m(infl_m, lat0)
    clipped = polys_only(available.intersection(infl))
    return area_ha(clipped, lat0) if clipped else 0.0


def _dominant_mineral_id(M, holes):
    """
    Which mineral is this ground?

    The block assessment is told; a free-form scan and a sweep cell are not,
    and were defaulting to coal - so a barytes scan came back with coal's 1.35
    density and no grade at all. The boreholes are the evidence, so they
    decide.

    Weighted by net thickness rather than hole count: two thin intersections
    of one mineral should not outvote one thick intersection of another. This
    is the same rule the browser scan uses, so the serverless build and the
    live API give the same answer.
    """
    if not hasattr(M, "_block_mineral"):
        M._block_mineral = {b["id"]: b.get("mineral_id") for b in M.blocks}
    weight = {}
    for b in holes:
        mid = M._block_mineral.get(b["block_id"])
        if not mid:
            continue
        weight[mid] = weight.get(mid, 0.0) + float(b["net_thickness_m"] or 0.0)
    if not weight:
        return None
    return max(weight.items(), key=lambda kv: kv[1])[0]


def _mineral_of(M, mineral_id):
    """The mineral row as prospectivity.assess() wants it."""
    mn = M.minerals.get(mineral_id)
    if not mn:
        return None
    return {
        "name": mn["name"], "unit": mn["unit"],
        "density_t_per_m3": float(mn["density_t_per_m3"]),
        "recovery_opencast": float(mn["recovery_opencast"]),
        "recovery_underground": float(mn["recovery_underground"]),
        "min_workable_m": float(mn["min_workable_m"]),
        "sr_viable": mn["sr_viable"], "sr_marginal": mn["sr_marginal"],
        "quality_label": mn["quality_label"], "quality_unit": mn["quality_unit"],
    }


def _assess_polygon(M, poly, name=None, mineral_id=None):
    """
    Gather the facts about one piece of ground, then hand them to the shared
    scorer. Everything geometric happens here; nothing judgemental does.
    """
    lat0 = lat_of(poly)
    gross_ha = area_ha(poly, lat0)

    def clipped(geoms):
        parts = []
        for g in geoms:
            if poly.intersects(g):
                p = polys_only(poly.intersection(g))
                if p is not None and not p.is_empty:
                    parts.append(p)
        return unary_union(parts) if parts else None

    # Granted ground is not available ground, whatever the geology says.
    lease = clipped([b["geom2d"] for b in M.current_boundary.values()])

    by_type = {}
    for lt in ("forest", "eco_sensitive", "water_body", "habitation"):
        geoms = []
        for rl in M.reference:
            if rl["layer_type"] != lt:
                continue
            g = rl["geom"]
            if lt == "habitation":
                # You cannot mine up to the wall of a village. 200 m is a
                # screening standoff, not a statutory one.
                g = from_m(to_m(g, lat0).buffer(200.0), lat0)
            geoms.append(g)
        by_type[lt] = clipped(geoms)

    constraint_ha = {"lease": area_ha(lease, lat0) if lease else 0.0}
    for lt, g in by_type.items():
        constraint_ha[lt] = area_ha(g, lat0) if g else 0.0

    # Hard exclusions come off the available area; forest does not, because a
    # diversion order can be obtained. It is reported separately so nobody
    # mistakes "available" for "unencumbered".
    hard = [g for k, g in (("lease", lease), *by_type.items())
            if k != "forest" and g is not None]
    available = poly
    if hard:
        diff = polys_only(poly.difference(unary_union(hard)))
        available = diff if diff is not None else None
    available_ha = area_ha(available, lat0) if available else 0.0

    inside = [b for b in M.boreholes if poly.contains(b["geom"])]
    ore_bh = [b for b in inside if b["mineralised"] and b["net_thickness_m"] > 0]

    mean_spacing = None
    if len(inside) >= 2:
        pts = [to_m(b["geom"], lat0) for b in inside]
        nn = []
        for i, p in enumerate(pts):
            nn.append(min(p.distance(o) for j, o in enumerate(pts) if j != i))
        mean_spacing = sum(nn) / len(nn)

    net_coal = (sum(b["net_thickness_m"] for b in ore_bh) / len(ore_bh)) if ore_bh else 0.0
    depths = [b["first_seam_depth_m"] for b in ore_bh if b["first_seam_depth_m"]]
    mean_depth = (sum(depths) / len(depths)) if depths else None

    num = den = 0.0
    for b in ore_bh:
        for s in b["seams"]:
            num += float(s["gcv"]) * float(s["thickness_m"])
            den += float(s["thickness_m"])
    wgcv = (num / den) if den else None

    # A caller that knows the mineral (a delineated block) says so; a caller
    # that does not (a point scan, a sweep cell) gets it read off the holes.
    if mineral_id is None:
        mineral_id = _dominant_mineral_id(M, ore_bh)

    grade = None
    if wgcv and mineral_id:
        # Shared edge rule (api/grades.py). This loop used to walk bands in
        # insertion order, highest first, and so put an edge value in the
        # UPPER band -- the opposite of the slippage view.
        grade = grade_rule.band_for(wgcv, M.grades_by_mineral.get(mineral_id, []))

    a = prosp.assess(
        gross_ha=gross_ha, available_ha=available_ha, constraint_ha=constraint_ha,
        n_boreholes=len(inside), n_coal_boreholes=len(ore_bh),
        net_thickness_m=net_coal, mean_depth_m=mean_depth, weighted_quality=wgcv,
        mean_spacing_m=mean_spacing,
        resource_area_ha=_influence_area_ha(ore_bh, available, lat0, mean_spacing),
        grade_code=grade["code"] if grade else None,
        basic_price=grade["basic_price"] if grade else None,
        mineral=_mineral_of(M, mineral_id), name=name)
    a["_available_geom"] = available
    return a


def _assess_indexed(M, poly, name=None, want_geom=False, mineral_id=None):
    """
    Same assessment as _assess_polygon, but driven off the STRtree indexes.

    Used by the area sweep, where the linear version's cost is multiplied by
    the number of cells. The cheap test comes first: a cell with no boreholes
    in it cannot produce a resource estimate under any circumstances, so there
    is no reason to compute its constraint geometry at all.
    """
    lat0 = lat_of(poly)
    gross_ha = area_ha(poly, lat0)

    inside_idx = M.bh_tree.query(poly) if M.bh_tree is not None else []
    inside = [M.boreholes[i] for i in inside_idx
              if poly.contains(M.boreholes[i]["geom"])]
    coal = [b for b in inside if b["mineralised"] and b["net_thickness_m"] > 0]

    if len(coal) < prosp.MIN_BOREHOLES:
        # Short-circuit. Report it honestly rather than pretending to a number.
        a = prosp.assess(
            gross_ha=gross_ha, available_ha=gross_ha, constraint_ha={},
            n_boreholes=len(inside), n_coal_boreholes=len(coal),
            net_thickness_m=0.0, mean_depth_m=None, weighted_quality=None,
            mean_spacing_m=None, mineral=_mineral_of(M, mineral_id), name=name)
        if want_geom:
            a["_available_geom"] = poly
        return a

    constraint_ha = {}
    hard_parts = []
    for i in (M.cons_tree.query(poly) if M.cons_tree is not None else []):
        kind, g = M.cons_items[i]
        if not poly.intersects(g):
            continue
        clip = polys_only(poly.intersection(g))
        if clip is None or clip.is_empty:
            continue
        constraint_ha[kind] = constraint_ha.get(kind, 0.0) + area_ha(clip, lat0)
        if kind != "forest":
            hard_parts.append(clip)

    available = poly
    if hard_parts:
        diff = polys_only(poly.difference(unary_union(hard_parts)))
        available = diff
    available_ha = area_ha(available, lat0) if available else 0.0

    spacing = None
    if len(inside) >= 2:
        pts = [to_m(b["geom"], lat0) for b in inside]
        spacing = sum(min(p.distance(o) for j, o in enumerate(pts) if j != i)
                      for i, p in enumerate(pts)) / len(pts)

    net_coal = sum(b["net_thickness_m"] for b in coal) / len(coal)
    depths = [b["first_seam_depth_m"] for b in coal if b["first_seam_depth_m"]]
    mean_depth = (sum(depths) / len(depths)) if depths else None
    num = sum(float(s_["gcv"]) * float(s_["thickness_m"])
              for b in coal for s_ in b["seams"])
    den = sum(float(s_["thickness_m"]) for b in coal for s_ in b["seams"])
    wgcv = (num / den) if den else None

    # Sweep cells arrive without a mineral, same as a point scan.
    if mineral_id is None:
        mineral_id = _dominant_mineral_id(M, coal)

    grade = None
    if wgcv and mineral_id:
        # Shared edge rule (api/grades.py). This loop used to walk bands in
        # insertion order, highest first, and so put an edge value in the
        # UPPER band -- the opposite of the slippage view.
        grade = grade_rule.band_for(wgcv, M.grades_by_mineral.get(mineral_id, []))

    a = prosp.assess(
        gross_ha=gross_ha, available_ha=available_ha, constraint_ha=constraint_ha,
        n_boreholes=len(inside), n_coal_boreholes=len(coal),
        net_thickness_m=net_coal, mean_depth_m=mean_depth, weighted_quality=wgcv,
        mean_spacing_m=spacing,
        resource_area_ha=_influence_area_ha(coal, available, lat0, spacing),
        grade_code=grade["code"] if grade else None,
        basic_price=grade["basic_price"] if grade else None,
        mineral=_mineral_of(M, mineral_id), name=name)
    if want_geom:
        a["_available_geom"] = available
    return a


class CalibrationApi:
    """
    How well the detector actually tells mining from everything else.

    WHY THIS IS AN ENDPOINT AND NOT JUST A FILE. `data/calibrate.py` measures
    the threshold against a control in the same scene and writes
    data/calibration.json, and nothing read it. So the one number that
    qualifies every satellite finding -- separation of 1.7x to 2.4x, which is
    weak -- lived in a file, while the findings it qualifies were on screen.
    An officer acting on a detection is entitled to know how well the method
    discriminates before they act on it.

    It reports what was set aside as loudly as what was measured: three of
    five areas could not be interpreted at all, and a summary that quietly
    averaged them would overstate the result in one direction or destroy it in
    the other.
    """

    def __init__(self, path):
        self.path = path
        self.sar_path = path.with_name("calibration_sar.json")

    @staticmethod
    def _read(path, how):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"measured": False,
                    "note": (f"data/{path.name} does not exist. Run `{how}` to "
                             f"measure the threshold against real scenes. "
                             f"Until then the detector's discriminating power "
                             f"on this ground is unmeasured, which is not the "
                             f"same as good.")}
        s = doc.get("summary") or {}
        at = s.get("interpreted_at_threshold")
        row = next((r for r in (s.get("by_threshold") or [])
                    if r["threshold"] == at), None)
        return {
            "measured": True,
            "generated": doc.get("generated"),
            "window": doc.get("window"),
            "threshold_in_use": s.get("current_default"),
            "at_threshold": row,
            "best_by_worst_case": s.get("best_by_worst_case_separation"),
            "interpretable_aois": s.get("interpretable_aois"),
            "usable_aois": s.get("usable_aois"),
            "set_aside": s.get("set_aside") or [],
            "control": doc.get("control"),
            "control_bias": doc.get("control_bias"),
            "by_threshold": s.get("by_threshold") or [],
        }

    def calibration(self, q):
        # Both sensors, because they disagree about which ground is readable
        # and that disagreement is the useful part. The optical figures stay
        # at the top level so existing clients keep working.
        optical = self._read(self.path, "python data/calibrate.py")
        sar = self._read(self.sar_path, "python data/calibrate.py --sar")
        return {**optical, "sensors": {"optical": optical, "sar": sar}}


class QueueApi:
    """
    What the watcher found, waiting for somebody to look at it.

    WHY THIS EXISTS. `data/monitor.py` closes the loop -- new imagery lands,
    the affected leases are re-examined, and what it found is written to
    data/review_queue.json. Nothing read that file. The automation ran, wrote
    its findings to disk, and no officer could see them, which is the same
    failure the whole platform is aimed at: a trigger nobody acts on.

    It stops one step short of a case on purpose (see monitor.py): opening a
    case names an operator and starts a clock, and an automated pipeline
    should not do that on its own. An officer opens the case from an entry
    here, and the entry already carries the evidence to freeze into it.
    """

    def __init__(self, path):
        self.path = path

    def _load(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # No queue file is the normal state until monitor.py has run.
            # Saying so beats an empty list that looks like "nothing found".
            return None

    def queue(self, q):
        doc = self._load()
        if doc is None:
            return {
                "entries": [], "runs": [], "ran": False,
                "note": ("data/review_queue.json does not exist yet. Run "
                         "`python data/monitor.py --register <register>` to "
                         "poll for new imagery and re-examine the leases it "
                         "covers. An empty queue after a run means no lease "
                         "crossed the alert threshold; no run at all means "
                         "nothing has looked."),
            }
        entries = doc.get("entries") or []
        state = q.get("state")
        if state:
            entries = [e for e in entries if e.get("state") == state]
        limit = int(q.get("limit") or 100)
        runs = doc.get("runs") or []
        return {
            "entries": entries[:limit],
            "total": len(doc.get("entries") or []),
            "awaiting_review": sum(1 for e in (doc.get("entries") or [])
                                   if e.get("state") == "awaiting_review"),
            "runs": runs[:10],
            "last_run": runs[0] if runs else None,
            "ran": True,
        }


class NotifyApi:
    """
    The notification log, for the backend that has no database.

    THE RULES AND THE WORDING COME FROM api/notify.py, which both backends
    import: what a message says, which backends exist, and the difference
    between 'unsendable' (nothing is configured) and 'failed' (something was
    tried and refused) are defined once. This class stores rows and nothing
    else.

    No jurisdiction is applied, because this server has no identity. The
    deployed backend scopes the log by the mine each message concerns, in
    db/08_notifications.sql, because a notification body quotes the finding.
    """

    LOG = ROOT / "data" / "notifications.json"

    def __init__(self, model):
        self.M = model
        self.rows = []
        try:
            self.rows = json.loads(self.LOG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if self.LOG.exists():
                raise

    def status(self, q):
        return notify.status()

    def queue(self, *, entity, entity_id, mine_id, subject, body, actor,
              channel="email"):
        mine = self.M.mines.get(mine_id)
        if mine is None:
            return 0
        people = [u for u in self.M.users
                  if u.get("is_active", True)
                  and (u.get("district_id") in (None, mine["district_id"]))]
        for u in people:
            self.rows.append({
                "id": len(self.rows) + 1, "channel": channel,
                "recipient": u.get("email")
                             or f"{u['username']}@minewatch.invalid",
                "entity": entity, "entity_id": str(entity_id),
                "mine_id": mine_id, "mine_code": mine["mine_code"],
                "subject": subject, "body": body, "state": "queued",
                "backend": None, "queued_by": actor,
                "queued_at": datetime.now().isoformat(timespec="seconds"),
                "attempted_at": None, "detail": None})
        self._flush()
        return len(people)

    def list(self, q):
        state = (q.get("state") or "").strip()
        entity = (q.get("entity") or "").strip()
        try:
            limit = max(1, min(2000, int(q.get("limit") or 200)))
        except ValueError:
            limit = 200
        rows = [r for r in self.rows
                if (not state or r["state"] == state)
                and (not entity or r["entity"] == entity)]
        by_state = {}
        for r in self.rows:
            by_state[r["state"]] = by_state.get(r["state"], 0) + 1
        return {"notifications": list(reversed(rows))[:limit],
                "by_state": by_state, "delivery": notify.status()}

    def dispatch(self, q):
        try:
            limit = max(1, min(500, int(q.get("limit") or 50)))
        except ValueError:
            limit = 50
        counts = {"sent": 0, "failed": 0, "unsendable": 0}
        for r in [x for x in self.rows if x["state"] == "queued"][:limit]:
            state, backend, detail = notify.deliver(
                r["recipient"], r["subject"], r["body"], r["channel"])
            counts[state] = counts.get(state, 0) + 1
            r.update(state=state, backend=backend, detail=detail,
                     attempted_at=datetime.now().isoformat(timespec="seconds"))
        self._flush()
        return {"attempted": sum(counts.values()), **counts,
                "delivery": notify.status()}

    def _flush(self):
        tmp = self.LOG.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.rows, indent=1), encoding="utf-8")
        os.replace(tmp, self.LOG)


class ExportApi:
    """
    The same exports the FastAPI service offers, from the same registry idea.

    EACH ENTRY CALLS THE HANDLER THAT ALREADY SERVES THAT DATASET, so an
    export cannot drift from what the portal shows: no second query, no
    second filter. The formats come from api/exports.py, which both backends
    import, so a KML written here and a KML written there are the same
    dialect -- and data/check_exports.py reads both back with data/kml.py.
    """

    def __init__(self, api, handler):
        self.A = api
        self.H = handler

    def _registry(self):
        A, H = self.A, self.H
        spatial = {
            "mines":      (lambda: A.mines_geojson({}), "mine boundaries, current version"),
            "pits":       (lambda: A.pits_geojson({}), "worked pit outlines"),
            "dumps":      (lambda: A.dumps_geojson({}), "overburden dumps"),
            "subsidence": (lambda: A.subsidence_geojson({}), "subsidence zones (needs clearance)"),
            "change":     (lambda: A.change_layer({}), "detected change polygons"),
            "imported":   (lambda: A.imported_layer({}), "boundaries imported from OSM"),
            "real-sites": (lambda: A.real_sites_layer({}), "real monitored sites"),
        }
        tabular = {
            "demands":        (lambda: H.filing.list_demands({"limit": 2000})["demands"],
                               "royalty demands with what has been paid"),
            "grade-slippage": (lambda: A.grade_slippage({"limit": 2000}),
                               "declared grade below third-party analysis"),
            "watchlist":      (lambda: A.watchlist({"limit": 2000}),
                               "mines ranked by risk"),
            "cases":          (lambda: H.cases.list_cases({"limit": 1000})["cases"],
                               "enforcement cases and their state"),
        }
        return spatial, tabular

    def datasets(self, q):
        spatial, tabular = self._registry()
        return {
            "formats": list(xp.FORMATS),
            "spatial_only": list(xp.SPATIAL_ONLY),
            "datasets": (
                [{"name": n, "kind": "spatial", "about": a,
                  "formats": list(xp.FORMATS)}
                 for n, (_f, a) in sorted(spatial.items())]
                + [{"name": n, "kind": "tabular", "about": a,
                    "formats": [f for f in xp.FORMATS
                                if f not in xp.SPATIAL_ONLY and f != "geojson"]}
                   for n, (_f, a) in sorted(tabular.items())]),
            "note": ("Shapefile is not offered. It is still what most Indian "
                     "government GIS exchanges use, so this is a real gap: it "
                     "needs a binary writer and a DBF sidecar with a "
                     "10-character field-name limit, and GeoPackage is the "
                     "format OGC published to replace it."),
        }

    def export(self, dataset, fmt):
        """Returns (body, media_type, filename) or raises xp.ExportError."""
        spatial_reg, tabular_reg = self._registry()
        fmt = (fmt or "").lower()
        if fmt not in xp.FORMATS:
            raise xp.ExportError(f"{fmt!r} is not a format this platform "
                                 f"writes; try {', '.join(xp.FORMATS)}")
        spatial = dataset in spatial_reg
        if not spatial and dataset not in tabular_reg:
            raise KeyError(dataset)
        if not spatial and fmt in xp.SPATIAL_ONLY:
            raise xp.ExportError(f"{dataset} has no geometry, so it cannot be "
                                 f"written as {fmt}. Try csv or xlsx.")
        data = (spatial_reg if spatial else tabular_reg)[dataset][0]()
        if fmt == "geojson":
            if not spatial:
                raise xp.ExportError(f"{dataset} has no geometry")
            body = json.dumps(data, default=str).encode()
        elif fmt == "kml":
            body = xp.to_kml(data, name=f"MineWatch \u2014 {dataset}")
        elif fmt == "gpkg":
            body = xp.to_gpkg(data, table=dataset.replace("-", "_"))
        else:
            rows = xp.flatten(data) if spatial else data
            body = (xp.to_csv(rows) if fmt == "csv"
                    else xp.to_xlsx(rows, sheet=dataset))
        stamp = date.today().isoformat()
        return body, xp.MEDIA[fmt], f"minewatch-{dataset}-{stamp}.{fmt}"


class RecordsApi:
    """
    The catalogue, from the same registries the FastAPI service uses.

    Every record is built by ogc.records() out of ogc.COLLECTIONS and the
    export registry, so neither backend restates a title and a catalogue
    entry cannot describe something the platform no longer offers.
    """

    # Mirrors WMS_LAYERS in api/main.py, which mirrors the publish() calls in
    # geoserver/init-geoserver.sh. data/check_catalogue.py holds all three
    # together rather than trusting the comment.
    WMS_LAYERS = ("mine_boundary", "reference_layer", "working_pit", "ob_dump",
                  "subsidence_zone", "ore_seam", "forest_diversion",
                  "dgps_survey")

    def __init__(self, exports, base="/api/v1"):
        self.exports = exports
        self.base = base

    def _entries(self):
        spatial, tabular = self.exports._registry()
        tab_formats = [f for f in xp.FORMATS
                       if f not in xp.SPATIAL_ONLY and f != "geojson"]
        return ([(n, a, list(xp.FORMATS)) for n, (_f, a) in sorted(spatial.items())]
                + [(n, a, tab_formats) for n, (_f, a) in sorted(tabular.items())])

    def _records(self):
        return ogc.records(self.base, exports=self._entries(),
                           wms_layers=self.WMS_LAYERS)

    def landing(self, q):
        return ogc.records_landing(self.base)

    def conformance(self, q):
        return {"conformsTo": ogc.RECORDS_CONFORMANCE}

    def collections(self, q):
        return {"collections": [ogc.records_catalogue(self.base,
                                                      len(self._records()))],
                "links": [{"rel": "self", "type": "application/json",
                           "href": f"{self.base}/ogc/records/collections"}]}

    def collection(self, cid):
        if cid != ogc.CATALOGUE_ID:
            return None
        return ogc.records_catalogue(self.base, len(self._records()))

    def items(self, cid, q):
        if cid != ogc.CATALOGUE_ID:
            return None
        rows = self._records()
        kind = (q.get("type") or "").strip()
        if kind:
            rows = [r for r in rows if r["properties"]["type"] == kind]
        needle = (q.get("q") or "").strip().lower()
        if needle:
            rows = [r for r in rows
                    if needle in (r["properties"]["title"] or "").lower()
                    or needle in (r["properties"]["description"] or "").lower()
                    or any(needle in k.lower()
                           for k in r["properties"]["keywords"])]
        try:
            limit = max(1, min(ogc.MAX_LIMIT, int(q.get("limit")
                                                  or ogc.DEFAULT_LIMIT)))
            offset = max(0, int(q.get("offset") or 0))
        except ValueError:
            limit, offset = ogc.DEFAULT_LIMIT, 0
        page = rows[offset:offset + limit]
        return {"type": "FeatureCollection", "features": page,
                "numberMatched": len(rows), "numberReturned": len(page),
                "links": [{"rel": "self", "type": "application/geo+json",
                           "href": f"{self.base}/ogc/records/collections/"
                                   f"{cid}/items"}]}

    def item(self, cid, rid):
        if cid != ogc.CATALOGUE_ID:
            return None
        return next((r for r in self._records() if r["id"] == rid), None)


class FilingApi:
    """
    Production returns, royalty demands and payments, filed into the preview.

    THE RULES COME FROM THE SAME TWO MODULES the FastAPI service uses:
    api/returns.py decides what a return and a payment must say, and
    api/royalty.py computes what a quarter owes. This class is wiring and
    persistence. What it must not contain is arithmetic -- the last time this
    file computed royalty itself it charged limestone at coal's rate for two
    releases.

    NO JURISDICTION, because this server has no identity (see the health
    endpoint). The deployed backend refuses an out-of-district filing in
    db/07_revenue_intake.sql.
    """

    FILINGS = ROOT / "data" / "filed_returns.json"

    def __init__(self, model):
        self.M = model

    def _mine(self, mine_code):
        return next((m for m in self.M.mines.values()
                     if m.get("mine_code") == mine_code), None)

    def file_returns(self, body, entry_mode):
        rows = body if isinstance(body, list) else [body]
        if not rows or not all(isinstance(r, dict) for r in rows):
            return {"detail": "send a return object, or a list of them"}, 400
        if len(rows) > rtn.MAX_ROWS:
            return {"detail": f"more than {rtn.MAX_ROWS} returns"}, 400

        # Validated and checked for collisions BEFORE anything is written, so
        # a batch lands whole or not at all -- the same promise the SQL
        # backend keeps with a transaction.
        staged = []
        for row in rows:
            where = f" (row {row['_row']})" if row.get("_row") else ""
            try:
                r = rtn.validate_return(row)
            except rtn.ReturnError as e:
                return {"detail": f"{e}{where}"}, 400
            mine = self._mine(r["mine_code"])
            if mine is None:
                return {"detail": f"no mine {r['mine_code']!r}"}, 404
            clash = any(p["mine_id"] == mine["id"]
                        and p["period_start"] == r["period_start"]
                        for p in self.M.production)
            if clash or any(t["mine_id"] == mine["id"]
                            and t["period_start"] == r["period_start"]
                            for t in staged):
                return {"detail": f"a return for {r['mine_code']} beginning "
                                  f"{r['period_start']} has already been "
                                  f"filed{where}; this platform does not "
                                  f"overwrite a filed return"}, 409
            staged.append({**r, "mine_id": mine["id"]})

        next_id = 1 + max([p["id"] for p in self.M.production] or [0])
        filed = []
        for n, r in enumerate(staged):
            rec = {"id": next_id + n, "mine_id": r["mine_id"],
                   "period_start": r["period_start"],
                   "period_end": r["period_end"],
                   "rom_tonne": r["rom_tonne"],
                   "ob_removed_cum": r["ob_removed_cum"],
                   "beneficiated_tonne": r["beneficiated_tonne"],
                   "closing_stock_t": r["closing_stock_t"],
                   "working_days": r["working_days"],
                   "entry_mode": entry_mode, "created_by": "preview"}
            self.M.production.append(rec)
            filed.append({**rec, "mine_code": r["mine_code"]})
        self._persist("production", filed)
        return {"filed": len(filed), "entry_mode": entry_mode,
                "returns": filed}, 201

    def generate_demands(self, body):
        mine_code = str((body or {}).get("mine_code") or "").strip()
        if not mine_code:
            return {"detail": "mine_code is required"}, 400
        mine = self._mine(mine_code)
        if mine is None:
            return {"detail": f"no mine {mine_code!r}"}, 404
        want = None
        if (body or {}).get("quarter_start"):
            try:
                want = royalty_rule.quarter_bounds(
                    date.fromisoformat(str(body["quarter_start"])))[0]
            except ValueError:
                return {"detail": f"quarter_start "
                                  f"{body['quarter_start']!r} is not a date"}, 400

        already = {d["period_start"] for d in self.M.demands
                   if d["mine_id"] == mine["id"]}
        buckets = {}
        for p in self.M.production:
            if p["mine_id"] != mine["id"]:
                continue
            qs = royalty_rule.quarter_bounds(p["period_start"])[0]
            buckets[qs] = buckets.get(qs, 0.0) + float(p["rom_tonne"])

        gid = self.M.primary_grade.get(mine["id"])
        if gid is None:
            return {"detail": f"{mine_code} has no primary grade, so no "
                              f"notified price to charge against"}, 409
        mn = self.M.minerals[mine["mineral_id"]]
        price = float(self.M.grades[gid]["basic_price"])
        next_id = 1 + max([d["id"] for d in self.M.demands] or [0])
        raised = []
        for qs in sorted(buckets):
            if qs in already or (want is not None and qs != want):
                continue
            money = royalty_rule.demand(
                quantity_t=buckets[qs], basic_price=price,
                royalty_basis=mn["royalty_basis"], royalty_pct=mn["royalty_pct"],
                royalty_rate=mn["royalty_rate"], dmf_pct=mn["dmf_pct"],
                nmet_pct=mn["nmet_pct"], cess_per_unit=mn["cess_per_unit"])
            _qs, qe, due = royalty_rule.quarter_bounds(qs)
            d = {"id": next_id + len(raised), "mine_id": mine["id"],
                 "period_start": qs, "period_end": qe,
                 "quantity_t": float(money["quantity_t"]), "grade_id": gid,
                 "basic_price": price,
                 "royalty_pct": float(money["royalty_pct"]),
                 "royalty_amount": float(money["royalty_amount"]),
                 "dmf_amount": float(money["dmf_amount"]),
                 "nmet_amount": float(money["nmet_amount"]),
                 "cess_amount": float(money["cess_amount"]),
                 "total_due": float(money["total_due"]), "due_date": due}
            self.M.demands.append(d)
            raised.append(d)
        self._persist("demands", raised)
        # Quarters whose demand was raised before every return was filed, so
        # the extra tonnes are never charged and nothing says so. Same
        # reasoning as the SQL backend's query of the same name.
        understated = []
        for d in self.M.demands:
            if d["mine_id"] != mine["id"]:
                continue
            filed = round(buckets.get(d["period_start"], 0.0), 2)
            if filed > float(d["quantity_t"]):
                understated.append({
                    "period_start": d["period_start"],
                    "demanded_t": d["quantity_t"], "filed_t": filed,
                    "uncharged_t": round(filed - float(d["quantity_t"]), 2)})
        return {"mine_code": mine_code, "raised": len(raised),
                "demands": raised,
                "already_raised": sorted(str(p) for p in already),
                "understated": understated}, 201

    APPROVER_ROLES = ("approver", "area_officer", "executive", "administrator")
    REVIEW_TRANSITIONS = {
        ("draft", "pending_approval"), ("draft", "rejected"),
        ("pending_approval", "approved"), ("pending_approval", "rejected"),
        ("pending_approval", "draft"),
    }

    def file_despatch(self, body, actor="preview"):
        rows = body if isinstance(body, list) else [body]
        if not rows or not all(isinstance(r, dict) for r in rows):
            return {"detail": "send a despatch object, or a list of them"}, 400
        staged = []
        for raw in rows:
            try:
                d = rtn.validate_despatch(raw)
            except rtn.ReturnError as e:
                return {"detail": str(e)}, 400
            mine = self._mine(d["mine_code"])
            if mine is None:
                return {"detail": f"no mine {d['mine_code']!r}"}, 404
            staged.append((d, mine))
        store = getattr(self.M, "despatches", None)
        if store is None:
            store = self.M.despatches = []
        next_id = 1 + max([x["id"] for x in store] or [0])
        filed = []
        for n, (d, mine) in enumerate(staged):
            rec = {"id": next_id + n, "mine_id": mine["id"],
                   "mine_code": mine["mine_code"], **d}
            rec.pop("mine_code", None)
            rec["mine_code"] = mine["mine_code"]
            store.append(rec)
            filed.append(rec)
        self._persist("despatch", filed)
        return {"filed": len(filed), "despatches": filed}, 201

    def supplement_demands(self, body, actor="preview"):
        mine_code = str((body or {}).get("mine_code") or "").strip()
        if not mine_code:
            return {"detail": "mine_code is required"}, 400
        mine = self._mine(mine_code)
        if mine is None:
            return {"detail": f"no mine {mine_code!r}"}, 404
        quarters = (body or {}).get("quarters")
        if not isinstance(quarters, list) or not quarters:
            return {"detail": "quarters is required: a list of quarter start "
                              "dates to supplement. GET the understated list "
                              "from /revenue/demands/generate rather than "
                              "guessing."}, 400
        try:
            wanted = [date.fromisoformat(str(q)) for q in quarters]
        except ValueError as e:
            return {"detail": f"quarters must be YYYY-MM-DD dates: {e}"}, 400

        raised, skipped = [], []
        for q in wanted:
            original = next((d for d in self.M.demands
                             if d["mine_id"] == mine["id"]
                             and d["period_start"] == q
                             and not d.get("supplements_id")), None)
            if original is None:
                skipped.append({"period_start": str(q),
                                "why": "no original demand for that quarter"})
                continue
            filed_t = sum(float(p["rom_tonne"]) for p in self.M.production
                          if p["mine_id"] == mine["id"]
                          and royalty_rule.quarter_bounds(p["period_start"])[0] == q)
            # Everything already demanded for the quarter, original and
            # supplements together -- see the note on the SQL backend's query.
            already = float(original["quantity_t"]) + sum(
                float(d["quantity_t"]) for d in self.M.demands
                if d.get("supplements_id") == original["id"])
            uncharged = round(filed_t - already, 2)
            if uncharged <= 0:
                skipped.append({"period_start": str(q),
                                "why": "nothing is uncharged for that quarter"})
                continue
            share = uncharged / filed_t
            d = {"id": 1 + max([x["id"] for x in self.M.demands] or [0]),
                 "mine_id": mine["id"], "period_start": q,
                 "period_end": original["period_end"],
                 "quantity_t": uncharged, "grade_id": original["grade_id"],
                 "basic_price": original["basic_price"],
                 "royalty_pct": original["royalty_pct"],
                 "due_date": original["due_date"],
                 "supplements_id": original["id"],
                 "supplements": original["id"], "uncharged_t": uncharged}
            # Scaled from the quarter's basis, not recomputed, so a supplement
            # cannot be charged at a rate the original was not.
            basis = royalty_rule.demand(
                quantity_t=filed_t, basic_price=original["basic_price"],
                royalty_basis=self.M.minerals[mine["mineral_id"]]["royalty_basis"],
                royalty_pct=self.M.minerals[mine["mineral_id"]]["royalty_pct"],
                royalty_rate=self.M.minerals[mine["mineral_id"]]["royalty_rate"],
                dmf_pct=self.M.minerals[mine["mineral_id"]]["dmf_pct"],
                nmet_pct=self.M.minerals[mine["mineral_id"]]["nmet_pct"],
                cess_per_unit=self.M.minerals[mine["mineral_id"]]["cess_per_unit"])
            for k in ("royalty_amount", "dmf_amount", "nmet_amount",
                      "cess_amount", "total_due"):
                d[k] = round(float(basis[k]) * share, 2)
            self.M.demands.append(d)
            raised.append(d)
        self._persist("demands", raised)
        return {"mine_code": mine_code, "raised": len(raised),
                "demands": raised, "skipped": skipped}, 201

    def list_demands(self, q):
        """The counterpart of GET /revenue/demands; see the note on the route."""
        M = self.M
        code = (q.get("mine_code") or "").strip()
        unpaid = str(q.get("unpaid_only") or "").lower() in ("1", "true", "yes")
        try:
            limit = max(1, min(2000, int(q.get("limit") or 200)))
        except ValueError:
            limit = 200
        paid_by = {}
        for p in M.payments:
            paid_by[p["demand_id"]] = paid_by.get(p["demand_id"], 0.0) \
                + float(p["paid_amount"])
        today = date.today()
        out = []
        for d in M.demands:
            mine = M.mines.get(d["mine_id"])
            if mine is None or (code and mine["mine_code"] != code):
                continue
            paid = round(paid_by.get(d["id"], 0.0), 2)
            outstanding = round(float(d["total_due"]) - paid, 2)
            if unpaid and outstanding <= 0:
                continue
            mn = M.minerals[mine["mineral_id"]]
            out.append({**d, "mine_code": mine["mine_code"],
                        "mine_name": mine["mine_name"], "mineral": mn["name"],
                        "royalty_basis": mn["royalty_basis"],
                        "paid": paid, "outstanding": outstanding,
                        "overdue": bool(d["due_date"] < today and outstanding > 0)})
        out.sort(key=lambda r: (r["due_date"], r["id"]), reverse=True)
        return {"demands": out[:limit]}

    def record_payment(self, body):
        try:
            pay = rtn.validate_payment(body)
        except rtn.ReturnError as e:
            return {"detail": str(e)}, 400
        demand = next((d for d in self.M.demands
                       if d["id"] == pay["demand_id"]), None)
        if demand is None:
            return {"detail": f"no demand {pay['demand_id']}"}, 404
        paid = sum(float(p["paid_amount"]) for p in self.M.payments
                   if p["demand_id"] == demand["id"])
        rec = {"id": 1 + max([p["id"] for p in self.M.payments] or [0]),
               "demand_id": pay["demand_id"],
               "paid_amount": pay["paid_amount"], "paid_on": pay["paid_on"],
               "txn_ref": pay["txn_ref"]}
        self.M.payments.append(rec)
        self._persist("payments", [rec])
        outstanding = round(float(demand["total_due"]) - paid
                            - pay["paid_amount"], 2)
        mine = self.M.mines[demand["mine_id"]]
        return {**rec, "mine_code": mine["mine_code"],
                "total_due": demand["total_due"],
                "outstanding_after": outstanding,
                "settles_the_demand": outstanding <= 0}, 201

    def _persist(self, key, rows):
        if not rows:
            return
        try:
            held = json.loads(self.FILINGS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if self.FILINGS.exists():
                raise          # a corrupt file is not silently emptied
            held = {}
        held.setdefault(key, []).extend(
            {k: (v.isoformat() if isinstance(v, date) else v)
             for k, v in row.items()} for row in rows)
        tmp = self.FILINGS.with_suffix(".tmp")
        tmp.write_text(json.dumps(held, indent=1), encoding="utf-8")
        os.replace(tmp, self.FILINGS)


class StorageApi:
    """
    The document binaries, and whether anything can read a scan.

    WHY THESE TWO SIT TOGETHER. `documents.document` has always carried an
    `object_key` and an `ocr_status`, and until now nothing read either: the
    platform held metadata, page text and extracted fields, and not one byte
    of any actual PDF. An officer could search a mine plan and not open it.

    Both endpoints are deliberately willing to report that they cannot do
    their job. A document whose bytes were never stored returns 404 with the
    reason, and the status endpoint says plainly when no OCR engine exists --
    because the alternative, a search that quietly returns nothing, is
    indistinguishable from a mine with no documents.
    """

    def __init__(self, model):
        self.M = model
        # Unconfigured is the normal state for a laptop preview, and it is not
        # an error until somebody asks for a file. Resolving it lazily keeps
        # the server startable without a store.
        self._store = None
        self._store_error = None
        self._reviews = []
        try:
            self._store = objectstore.from_env()
        except objectstore.ObjectStoreError as e:
            self._store_error = str(e)

    def status(self, q):
        store = {"configured": self._store is not None,
                 "backend": getattr(self._store, "scheme", None),
                 "why_not": self._store_error}
        return {"object_store": store, "ocr": ocr.status()}

    # The JSON this server's uploads live in, beside the case store and for
    # the same reason: a preview that forgets what was filed the moment it
    # restarts is not a repository, and the seeded dump must not be edited --
    # it is regenerated.
    UPLOADS = ROOT / "data" / "uploaded_documents.json"

    def upload(self, fields, filename, blob):
        """
        File a document. The counterpart of api/main.py's POST /documents.

        THE RULES ARE NOT RESTATED HERE. What may be uploaded, and what its
        pages mean, come from api/intake.py; the key and the bytes go through
        api/objectstore.py. Both backends call the same two modules, so there
        is one definition of "a scan this platform cannot read" rather than
        two that drift. What differs is only where the rows land: rows in
        PostgreSQL there, JSON here.

        NO JURISDICTION IS APPLIED, because this server has no identity to
        apply one with -- see the note on the health endpoint. The PostGIS
        backend refuses an out-of-district upload in db/06_document_intake.sql,
        and that is the one that is deployed.
        """
        M = self.M
        if self._store is None:
            return {"detail": f"no object store is configured: "
                              f"{self._store_error}"}, 503

        category = (fields.get("category") or "").strip()
        title = (fields.get("title") or "").strip()
        mine_code = (fields.get("mine_code") or "").strip()
        if not category or not title:
            return {"detail": "category and title are both required"}, 400

        try:
            ext, media = intake.validate(filename, len(blob))
        except intake.IntakeError as e:
            return {"detail": str(e)}, 400

        mine = next((m for m in M.mines.values()
                     if m.get("mine_code") == mine_code), None)
        if mine is None:
            return {"detail": f"no mine {mine_code!r}"}, 404

        valid_until = None
        if fields.get("valid_until"):
            try:
                valid_until = date.fromisoformat(fields["valid_until"].strip())
            except ValueError:
                return {"detail": f"valid_until {fields['valid_until']!r} is "
                                  f"not a date in YYYY-MM-DD form"}, 400

        version = 1 + max(
            [d["version"] for d in M.docs
             if d["mine_id"] == mine["id"] and d.get("category") == category
             and d.get("title") == title] or [0])
        doc_id = 1 + max([d["id"] for d in M.docs] or [0])

        tmp = ROOT / "data" / f".upload-{doc_id}{ext}"
        try:
            tmp.write_bytes(blob)
            try:
                read = intake.read(tmp, ext)
            except intake.IntakeError as e:
                return {"detail": str(e)}, 400
            key = objectstore.key_for(mine_code=mine["mine_code"],
                                      document_id=doc_id, version=version,
                                      filename=filename)
            stored = self._store.put(key, str(tmp))
        except objectstore.ObjectStoreError as e:
            return {"detail": f"the document was not stored: {e}"}, 502
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

        doc = {"id": doc_id, "mine_id": mine["id"], "category": category,
               "title": title, "object_key": key, "version": version,
               "status": "pending_approval", "valid_until": valid_until,
               "page_count": read["page_count"],
               "ocr_status": read["ocr_status"],
               "ocr_engine": read["ocr_engine"],
               "uploaded_by": "preview", "uploaded_at": None}
        pages = [{"id": doc_id * 1000 + pg["page_no"], "document_id": doc_id,
                  "page_no": pg["page_no"], "text": pg["text"],
                  "ocr_confidence": pg["ocr_confidence"]}
                 for pg in read["pages"]]

        # Into the live model, so search, /documents/{id} and the file route
        # see it without a restart.
        M.docs.append(doc)
        M.docs_by_id[doc_id] = doc
        M.docs_by_mine.setdefault(mine["id"], []).append(doc)
        M.doc_pages.extend(pages)
        M.pages_by_doc[doc_id] = pages

        self._persist(doc, pages)
        out = dict(doc)
        out.update({"bytes": stored["bytes"], "sha256": stored["sha256"],
                    "media_type": media, "pages_stored": read["page_count"],
                    "note": read["note"]})
        return out, 201

    def _persist(self, doc, pages):
        """Append to the uploads file, atomically. A restart keeps the filing."""
        try:
            held = json.loads(self.UPLOADS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            if self.UPLOADS.exists():
                raise          # a corrupt file is not silently emptied
            held = {"documents": [], "pages": []}
        held["documents"].append({**doc, "valid_until":
                                  doc["valid_until"].isoformat()
                                  if doc["valid_until"] else None})
        held["pages"].extend(pages)
        tmp = self.UPLOADS.with_suffix(".tmp")
        tmp.write_text(json.dumps(held, indent=1), encoding="utf-8")
        os.replace(tmp, self.UPLOADS)

    def list_documents(self, q):
        """The counterpart of GET /documents; see the note on the route."""
        M = self.M
        status = (q.get("status") or "").strip()
        mine_code = (q.get("mine_code") or "").strip()
        category = (q.get("category") or "").strip()
        try:
            limit = max(1, min(2000, int(q.get("limit") or 200)))
        except ValueError:
            limit = 200
        out = []
        for d in M.docs:
            mine = M.mines.get(d["mine_id"])
            if mine is None:
                continue
            if status and d.get("status") != status:
                continue
            if mine_code and mine["mine_code"] != mine_code:
                continue
            if category and d.get("category") != category:
                continue
            out.append({**d, "mine_code": mine["mine_code"],
                        "mine_name": mine["mine_name"],
                        "district": M.districts[mine["district_id"]]["name"],
                        "has_file": bool(d.get("object_key")),
                        "decisions": sum(1 for r in self._reviews
                                         if r["document_id"] == d["id"])})
        out.sort(key=lambda r: r["id"], reverse=True)
        by_status = {}
        for d in M.docs:
            by_status[d.get("status")] = by_status.get(d.get("status"), 0) + 1
        return {"documents": out[:limit], "by_status": by_status,
                "awaiting": by_status.get("pending_approval", 0)}

    def decide(self, doc_id, body, actor="preview"):
        """
        The counterpart of POST /documents/{id}/decision.

        The transitions and the approver roles come from FilingApi, which
        mirrors documents.review_transition and documents.approver_role; this
        server has no identity, so the role is taken from the request and
        marked as a claim exactly as the case actor is.
        """
        doc = self.M.docs_by_id.get(doc_id)
        if doc is None:
            return {"detail": f"no document {doc_id}"}, 404
        to_status = str((body or {}).get("to_status") or "").strip()
        note = ((body or {}).get("note") or "").strip() or None
        if not to_status:
            return {"detail": "to_status is required"}, 400
        if to_status == "rejected" and not note:
            return {"detail": "a note is required to reject a document; the "
                              "officer who filed it has to be told what was "
                              "wrong with it"}, 400
        role = (body or {}).get("actor_role") or "executive"
        if role not in FilingApi.APPROVER_ROLES:
            return {"detail": f"{actor} is {role}, and deciding a document "
                              f"needs one of "
                              f"{', '.join(sorted(FilingApi.APPROVER_ROLES))}"}, 403
        if doc.get("status") == to_status:
            return {"detail": f"document {doc_id} is already "
                              f"{to_status.replace('_', ' ')}"}, 409
        if (doc.get("status"), to_status) not in FilingApi.REVIEW_TRANSITIONS:
            return {"detail": f"a document that is {doc.get('status')} cannot "
                              f"go to {to_status}"}, 400

        from_status = doc["status"]
        doc["status"] = to_status
        review = {"id": len(self._reviews) + 1, "document_id": doc_id,
                  "from_status": from_status, "to_status": to_status,
                  "actor": actor, "actor_role": role, "note": note,
                  "decided_at": datetime.now().isoformat(timespec="seconds")}
        self._reviews.append(review)
        return {**doc, "decided_by": actor, "decided_as": role,
                "from_status": from_status,
                "actor_is_unverified": True}, 201

    def reviews(self, doc_id):
        return {"document_id": doc_id,
                "reviews": [r for r in self._reviews
                            if r["document_id"] == doc_id]}

    def document_file(self, doc_id):
        d = self.M.docs_by_id.get(doc_id)
        if not d:
            return None
        key = d.get("object_key")
        if not key:
            return {"__error__": 404, "detail":
                    f"document {doc_id} has no object_key: this platform "
                    f"holds its metadata and page text, and its bytes were "
                    f"never stored"}
        if self._store is None:
            return {"__error__": 503, "detail":
                    f"no object store is configured: {self._store_error}"}
        try:
            if not self._store.exists(key):
                return {"__error__": 404, "detail":
                        f"document {doc_id} points at object {key!r}, which "
                        f"is not in the store"}
            meta = self._store.stat(key)
        except objectstore.ObjectStoreError as e:
            return {"__error__": 400, "detail": str(e)}
        return {"__object__": key, "meta": meta, "title": d.get("title")}


class CaseApi:
    """
    The write side, bolted onto a read-only server.

    WHO THE ACTOR IS, AND WHY THAT IS A PROBLEM HERE. This server reports
    `"auth": "disabled"` and means it: there is no session, no token and no
    Keycloak. So the actor on every case write is whatever the request body
    says it is, which is a claim and not an identity. That is acceptable for a
    demonstration on a laptop and is NOT acceptable anywhere else, so the
    health endpoint advertises `case_actor_is_unverified: true` and the
    endpoints below repeat it in every response. The PostGIS backend takes the
    actor from the validated token instead and never reads it from the body.

    The audit chain is still worth keeping under those conditions: it proves
    the record was not edited after the fact, which is a different question
    from whether the name on it is real.
    """

    def __init__(self, store):
        self.store = store

    def _out(self, case):
        return {**case, "actor_is_unverified": True}

    def list_cases(self, q):
        cases = self.store.list(state=q.get("state"),
                                subject_id=q.get("subject_id"),
                                assigned_to=q.get("assigned_to"),
                                limit=int(q.get("limit") or 200))
        return {"summary": cases_mod.summarise(self.store.list(limit=100000)),
                "cases": [self._out(c) for c in cases],
                "actor_is_unverified": True}

    def case_detail(self, case_id):
        case = self.store.get(case_id)
        if case is None:
            return None
        return {**self._out(case),
                "audit": self.store.audit(case_id=case_id)}

    def open_case(self, body):
        case = self.store.open_case(
            actor=body.get("actor"),
            finding={"subject_type": body.get("subject_type"),
                     "subject_id": body.get("subject_id"),
                     "finding_kind": body.get("finding_kind")},
            evidence=body.get("evidence"),
            note=body.get("note"),
            severity=body.get("severity"))
        return self._out(case)

    def advance(self, case_id, body):
        case = self.store.advance(
            case_id, actor=body.get("actor"), to_state=body.get("to_state"),
            note=body.get("note"), assigned_to=body.get("assigned_to"))
        return self._out(case)

    def transitions(self, q):
        """What may follow what, so the UI never offers a refused button."""
        return {"transitions": {k: list(v)
                                for k, v in cases_mod.TRANSITIONS.items()},
                "reason_required": list(cases_mod.REASON_REQUIRED)}

    def audit(self, q):
        return {"entries": self.store.audit(case_id=q.get("case_id"),
                                            limit=int(q.get("limit") or 500))}

    def audit_verify(self, q):
        return self.store.verify()


def _sim(needle, hay):
    """Cheap stand-in for pg_trgm similarity(): good enough to rank suggestions."""
    if not hay:
        return 0.0
    if hay == needle:
        return 1.0
    if hay.startswith(needle):
        return 0.9 * len(needle) / len(hay)
    if needle in hay:
        return 0.7 * len(needle) / len(hay)
    return 0.0


# ==========================================================================
# HTTP
# ==========================================================================

class Handler(BaseHTTPRequestHandler):
    api: Api = None
    cases: "CaseApi" = None
    storage: "StorageApi" = None
    queue: "QueueApi" = None
    calibration: "CalibrationApi" = None
    server_version = "CoalWatchPreview/1.0"

    def log_message(self, fmt, *args):
        pass  # keep the console readable

    def _send(self, obj, code=200):
        body = json.dumps(obj, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body, media_type, filename):
        """A download. Same shape as _send, for the things that are not JSON."""
        self.send_response(200)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition",
                         f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path):
        # The SPA fallback exists so deep links into the app work. It must not
        # swallow requests for things that are not app routes: a WMS GetMap
        # answered with index.html and a 200 leaves OpenLayers parsing HTML as
        # a PNG, and the map goes blank with nothing anywhere saying why. A
        # tile request that cannot be served has to say so.
        # Locally supplied rasters live outside the frontend bundle, so they
        # survive a rebuild and are not copied into dist on every build.
        if path.startswith("/imagery/"):
            name = path[len("/imagery/"):]
            target = (IMAGERY_DIR / name).resolve()
            if (not str(target).startswith(str(IMAGERY_DIR.resolve()))
                    or not target.is_file()):
                return self._send({"detail": "no such raster"}, 404)
            return self._serve_file(target, path)

        if path.startswith("/geoserver"):
            return self._send({
                "detail": "No GeoServer behind this server. The offline "
                          "basemap is served by GeoServer out of PostGIS and "
                          "needs the full docker-compose stack; this preview "
                          "server carries the data in memory instead.",
                "path": path,
            }, 502)

        rel = path.lstrip("/") or "index.html"
        target = (DIST / rel).resolve()
        if not str(target).startswith(str(DIST.resolve())) or not target.is_file():
            target = DIST / "index.html"          # SPA fallback
        if not target.is_file():
            self.send_error(404, "frontend not built - run `npm run build` in web/")
            return
        return self._serve_file(target, path)

    def _serve_file(self, target, path):
        # ---- byte ranges -------------------------------------------------
        # A Cloud-Optimized GeoTIFF is read by fetching pieces of it: the
        # header, then only the tiles covering the current view. Without Range
        # support the browser has to pull the whole file before drawing
        # anything, which for a drone orthophoto means hundreds of megabytes
        # to show one corner of a pit. This is what makes local high-
        # resolution imagery usable at all.
        size = target.stat().st_size
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            try:
                first, _, last = rng[6:].partition("-")
                start = int(first) if first else 0
                end = int(last) if last else size - 1
                end = min(end, size - 1)
                if start > end or start >= size:
                    raise ValueError
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            with open(target, "rb") as fh:
                fh.seek(start)
                chunk = fh.read(end - start + 1)
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(chunk)
            return

        data = target.read_bytes()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Accept-Ranges", "bytes")

        # Cache policy, which this server previously had none of.
        #
        # Vite gives every bundle a content hash, so /assets/* can be pinned
        # forever -- a changed file gets a changed name. index.html is the one
        # thing that must NOT be cached: it is the only place the current
        # bundle name is written, and a browser holding yesterday's copy keeps
        # loading yesterday's JavaScript however many times the app is
        # rebuilt. That is exactly how new views appeared to be "not showing"
        # while the server was serving them correctly.
        if "/assets/" in path:
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        else:
            self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def handle_one_request(self):
        # A browser that navigates away mid-response aborts the socket, and the
        # default handler logs a full traceback for it. That is noise, and noise
        # is how a real error goes unnoticed.
        try:
            super().handle_one_request()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            self.close_connection = True

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        A = Handler.api

        if not p.startswith("/api/"):
            return self._static(p)

        host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
        A.base = f"http://{host}/api/v1/ogc"

        try:
            result = self.route(p, q, A)
        except Exception as e:                        # noqa: BLE001 - preview server
            return self._send({"detail": f"{type(e).__name__}: {e}"}, 500)

        if result is None:
            return self._send({"detail": "Not found"}, 404)
        if isinstance(result, dict) and "__file__" in result:
            return self._serve_file(Path(result["__file__"]), p)
        if isinstance(result, dict) and "__error__" in result:
            # A handler that knows WHY it cannot answer says so with its own
            # status and message. "Not found" for a document whose bytes were
            # never stored sends somebody looking for a bug that isn't there.
            return self._send({"detail": result["detail"]},
                              result["__error__"])
        if isinstance(result, dict) and "__object__" in result:
            return self._stream_object(result, p)
        self._send(result)

    def _stream_object(self, result, path):
        """
        Stream a stored document straight from the object store.

        Read in chunks rather than into memory: a scanned 900-page mine plan
        is not something to hold in RAM per request, and the preview server is
        a single process.
        """
        key, meta = result["__object__"], result["meta"]
        ctype, _ = mimetypes.guess_type(key)
        try:
            body = Handler.storage._store.open(key)
        except objectstore.ObjectStoreError as e:
            return self._send({"detail": str(e)}, 404)
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(meta["bytes"]))
        # Documents are evidence: attach rather than render, and never cache a
        # record that an officer may be shown a newer version of.
        self.send_header("Content-Disposition",
                         f'attachment; filename="{Path(key).name}"')
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        with body as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def route(self, p, q, A):
        B = "/api/v1"
        simple = {
            f"{B}/health": A.health,
            f"{B}/storage/status": Handler.storage.status,
            f"{B}/revenue/demands": Handler.filing.list_demands,
            f"{B}/export/datasets": Handler.exports.datasets,
            f"{B}/ogc/records": Handler.records.landing,
            f"{B}/ogc/records/conformance": Handler.records.conformance,
            f"{B}/ogc/records/collections": Handler.records.collections,
            f"{B}/notifications": Handler.notify.list,
            f"{B}/notifications/status": Handler.notify.status,
            f"{B}/enforcement/review-queue": Handler.queue.queue,
            f"{B}/detector/calibration": Handler.calibration.calibration,
            f"{B}/enforcement/cases": Handler.cases.list_cases,
            f"{B}/enforcement/transitions": Handler.cases.transitions,
            f"{B}/enforcement/audit": Handler.cases.audit,
            f"{B}/enforcement/audit/verify": Handler.cases.audit_verify,
            # OGC API - Features (Part 1: Core) and STAC. These sit beside the
            # portal's own endpoints rather than replacing them: the portal
            # asks domain questions ("which mines are in breach"), these answer
            # interoperability ones ("give me the boundaries as GeoJSON").
            f"{B}/ogc": A.ogc_landing,
            f"{B}/ogc/": A.ogc_landing,
            f"{B}/ogc/conformance": A.ogc_conformance,
            f"{B}/ogc/api": A.ogc_openapi,
            f"{B}/ogc/collections": A.ogc_collections,
            f"{B}/ogc/stac": A.stac_root,
            f"{B}/ogc/stac/": A.stac_root,
            f"{B}/ogc/stac/collections": A.stac_collections,
            f"{B}/ogc/stac/search": A.stac_search,
            f"{B}/ref/states": A.states,
            f"{B}/ref/minerals": A.minerals,
            f"{B}/ref/districts": A.districts,
            f"{B}/ref/areas": A.areas,
            f"{B}/ref/grades": A.grades,
            f"{B}/ref/companies": A.companies,
            f"{B}/ref/roles": A.roles,
            f"{B}/mines": A.mines,
            f"{B}/mines/suggest": A.suggest,
            f"{B}/spatial/mines.geojson": A.mines_geojson,
            f"{B}/spatial/pits.geojson": A.pits_geojson,
            f"{B}/spatial/dumps.geojson": A.dumps_geojson,
            f"{B}/spatial/subsidence.geojson": A.subsidence_geojson,
            f"{B}/spatial/seams.geojson": A.seams_geojson,
            f"{B}/spatial/analysis/buffer": A.buffer,
            f"{B}/spatial/analysis/overlap": A.overlap,
            f"{B}/spatial/analysis/overlap.geojson": A.overlap_geojson,
            f"{B}/spatial/analysis/proximity": A.proximity,
            f"{B}/spatial/analysis/dump-outside": A.dump_outside,
            f"{B}/spatial/analysis/dump-outside.geojson": A.dump_outside_geojson,
            f"{B}/spatial/analysis/pit-beyond": A.pit_beyond,
            f"{B}/spatial/analysis/pit-beyond.geojson": A.pit_beyond_geojson,
            f"{B}/spatial/analysis/forest-violation": A.forest_violation,
            f"{B}/spatial/analysis/forest-violation.geojson": A.forest_violation_geojson,
            f"{B}/spatial/analysis/subsidence-exposure": A.subsidence_exposure,
            f"{B}/exploration/blocks.geojson": A.blocks_geojson,
            f"{B}/exploration/boreholes.geojson": A.boreholes_geojson,
            f"{B}/exploration/prospectivity": A.prospectivity,
            f"{B}/exploration/assess": A.assess_point,
            f"{B}/exploration/sweep": A.sweep,
            f"{B}/analytics/volumetrics": A.volumetrics,
            f"{B}/analytics/pit-volumetry": A.pit_volumetry,
            f"{B}/analytics/pit-expansion": A.pit_expansion,
            f"{B}/analytics/change-alerts": A.change_alerts,
            f"{B}/analytics/real-change": A.real_change,
            f"{B}/spatial/real-change.geojson": A.real_change_layer,
            f"{B}/documents/search": A.doc_search,
            f"{B}/documents/discrepancies": A.doc_discrepancies,
            f"{B}/documents/coverage": A.doc_coverage,
            f"{B}/documents": Handler.storage.list_documents,
            f"{B}/notices/grounds": A.notice_grounds,
            f"{B}/imported/report": A.imported_report,
            f"{B}/worklist": A.worklist,
            f"{B}/real-sites": A.real_sites,
            f"{B}/watch/status": A.watch_status,
            f"{B}/imagery/local": A.local_imagery,
            f"{B}/watch/poll": A.watch_poll,
            f"{B}/spatial/real-sites.geojson": A.real_sites_layer,
            f"{B}/streetview/panoramas.geojson": A.streetview_panoramas,
            f"{B}/spatial/imported.geojson": A.imported_layer,
            f"{B}/spatial/change.geojson": A.change_layer,
            f"{B}/spatial/change-outside.geojson": A.change_outside_layer,
            f"{B}/mis/summary": A.summary,
            f"{B}/analytics/production-anomalies": A.production_anomalies,
            f"{B}/analytics/stripping-anomalies": A.stripping_anomalies,
            f"{B}/analytics/grade-slippage": A.grade_slippage,
            f"{B}/analytics/risk-watchlist": A.watchlist,
            f"{B}/analytics/despatch-reconciliation": A.reconciliation,
            f"{B}/analytics/expiring": A.expiring,
            f"{B}/analytics/clearance-expiry": A.clearance_expiry,
        }
        if p in simple:
            return simple[p](q)

        # Longest patterns first: /collections/{id}/items/{fid} must be tried
        # before /collections/{id}, or the collection route swallows it.
        m = re.fullmatch(rf"{B}/ogc/collections/([\w-]+)/items/([\w.-]+)", p)
        if m:
            return A.ogc_item(m.group(1), m.group(2))
        m = re.fullmatch(rf"{B}/ogc/collections/([\w-]+)/items", p)
        if m:
            return A.ogc_items(m.group(1), q)
        m = re.fullmatch(rf"{B}/ogc/collections/([\w-]+)", p)
        if m:
            return A.ogc_collection(m.group(1))
        m = re.fullmatch(rf"{B}/ogc/stac/collections/([\w-]+)/items/([\w.-]+)", p)
        if m:
            return A.stac_item(m.group(1), m.group(2))
        m = re.fullmatch(rf"{B}/ogc/stac/collections/([\w-]+)/items", p)
        if m:
            return A.stac_items(m.group(1), q)
        m = re.fullmatch(rf"{B}/ogc/stac/collections/([\w-]+)", p)
        if m:
            return A.stac_collection(m.group(1))

        m = re.fullmatch(rf"{B}/spatial/reference/(\w+)\.geojson", p)
        if m:
            return A.reference_geojson(m.group(1))
        m = re.fullmatch(rf"{B}/spatial/boundary-versions/(\d+)\.geojson", p)
        if m:
            return A.boundary_versions_geojson(int(m.group(1)))
        m = re.fullmatch(rf"{B}/notices/([\w-]+)/(\d+)", p)
        if m:
            return A.notice(m.group(1), int(m.group(2)), q)
        m = re.fullmatch(rf"{B}/streetview/image/([\w.-]+)", p)
        if m:
            return A.streetview_image(m.group(1))
        m = re.fullmatch(rf"{B}/mines/(\d+)/pit-history", p)
        if m:
            return A.pit_history(int(m.group(1)))
        m = re.fullmatch(rf"{B}/mines/(\d+)", p)
        if m:
            return A.mine_detail(int(m.group(1)))
        m = re.fullmatch(rf"{B}/exploration/blocks/(\d+)", p)
        if m:
            return A.block_assess(int(m.group(1)))
        m = re.fullmatch(rf"{B}/ogc/records/collections/([\w-]+)/items/([\w-]+)", p)
        if m:
            rec = Handler.records.item(m.group(1), m.group(2))
            if rec is None:
                return self._send({"detail": f"no record {m.group(2)!r} in "
                                             f"the catalogue"}, 404)
            return self._send(rec)

        m = re.fullmatch(rf"{B}/ogc/records/collections/([\w-]+)/items", p)
        if m:
            out = Handler.records.items(
                m.group(1), {k: v[0] for k, v in parse_qs(u.query).items()})
            if out is None:
                return self._send({"detail": f"no catalogue {m.group(1)!r}"}, 404)
            return self._send(out)

        m = re.fullmatch(rf"{B}/ogc/records/collections/([\w-]+)", p)
        if m:
            out = Handler.records.collection(m.group(1))
            if out is None:
                return self._send({"detail": f"no catalogue {m.group(1)!r}"}, 404)
            return self._send(out)

        m = re.fullmatch(rf"{B}/export/([a-z-]+)\.([a-z]+)", p)
        if m:
            try:
                body, media, filename = Handler.exports.export(
                    m.group(1), m.group(2))
            except KeyError:
                return self._send({"detail": f"{m.group(1)!r} is not an "
                                             f"exportable dataset; "
                                             f"GET {B}/export/datasets lists "
                                             f"them"}, 404)
            except xp.ExportError as e:
                return self._send({"detail": str(e)}, 400)
            return self._send_bytes(body, media, filename)

        m = re.fullmatch(rf"{B}/documents/(\d+)", p)
        if m:
            return A.doc_detail(int(m.group(1)))
        m = re.fullmatch(rf"{B}/documents/(\d+)/reviews", p)
        if m:
            return self._send(Handler.storage.reviews(int(m.group(1))))

        m = re.fullmatch(rf"{B}/documents/(\d+)/file", p)
        if m:
            return Handler.storage.document_file(int(m.group(1)))
        m = re.fullmatch(rf"{B}/enforcement/cases/([\w.%/-]+)", p)
        if m:
            # Case ids are made path-safe when they are minted, but a client
            # is still free to percent-encode one, and a lookup against the
            # raw escape is a 404 that looks like a missing case.
            return Handler.cases.case_detail(unquote(m.group(1)))
        return None

    def do_POST(self):
        """
        The only writes this server accepts.

        Every refusal from the case rules is a 400 with the rule's own message
        -- "a case that is closed cannot go to assigned" is what the officer
        needs to read, and replacing it with "Bad Request" would waste the one
        chance to explain.
        """
        u = urlparse(self.path)
        p = u.path
        B = "/api/v1"

        if not p.startswith("/api/"):
            return self._send({"detail": "Not found"}, 404)

        length = int(self.headers.get("Content-Length") or 0)
        ctype = self.headers.get("Content-Type") or ""

        # A file arrives as multipart, and only one route takes one. The
        # equality test is also how data/check_api_parity.py learns that this
        # server offers the route: it reads this file for exactly that shape,
        # and a route it cannot see is a route it cannot hold to parity.
        if ctype.startswith("multipart/form-data"):
            if length > intake.MAX_BYTES:
                return self._send({"detail": f"the upload exceeds the "
                                             f"{intake.MAX_BYTES}-byte limit"},
                                  413)
            raw = self.rfile.read(length) if length else b""
            try:
                fields, files = _parse_multipart(ctype, raw)
            except Exception as e:                    # noqa: BLE001
                return self._send({"detail": f"malformed upload: {e}"}, 400)
            if not files:
                return self._send({"detail": "the upload has no file part"}, 400)
            _, filename, blob = files[0]

            if p == f"{B}/documents":
                return self._send(*Handler.storage.upload(
                    fields, filename, blob or b""))

            if p == f"{B}/production/bulk":
                name = (filename or "").lower()
                if not name.endswith((".csv", ".xlsx")):
                    return self._send(
                        {"detail": "upload a .csv or .xlsx file"}, 400)
                try:
                    rows = (rtn.rows_from_csv(blob) if name.endswith(".csv")
                            else rtn.rows_from_xlsx(blob))
                except rtn.ReturnError as e:
                    return self._send({"detail": str(e)}, 400)
                return self._send(*Handler.filing.file_returns(
                    rows, "bulk_upload"))

            return self._send({"detail": "Not found"}, 404)

        if length > 1_000_000:
            return self._send({"detail": "body too large"}, 413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
            # A list is valid for POST /production, which files a batch of
            # monthly returns; everything else needs an object and says so.
            if not isinstance(body, (dict, list)):
                raise ValueError("body must be a JSON object or a list")
            if isinstance(body, list) and p != f"{B}/production":
                raise ValueError("body must be a JSON object")
        except ValueError as e:
            return self._send({"detail": f"invalid JSON: {e}"}, 400)

        try:
            if p == f"{B}/notifications/dispatch":
                return self._send(Handler.notify.dispatch(
                    {k: v[0] for k, v in parse_qs(u.query).items()}))
            m = re.fullmatch(rf"{B}/documents/(\d+)/decision", p)
            if m:
                return self._send(*Handler.storage.decide(
                    int(m.group(1)), body, body.get("actor") or "preview"))
            if p == f"{B}/despatch":
                return self._send(*Handler.filing.file_despatch(body))
            if p == f"{B}/revenue/demands/supplement":
                return self._send(*Handler.filing.supplement_demands(body))
            if p == f"{B}/production":
                rows = body if isinstance(body, list) else [body]
                mode = "form" if len(rows) == 1 else "api"
                return self._send(*Handler.filing.file_returns(body, mode))
            if p == f"{B}/revenue/demands/generate":
                return self._send(*Handler.filing.generate_demands(body))
            if p == f"{B}/revenue/payments":
                return self._send(*Handler.filing.record_payment(body))
            if p == f"{B}/enforcement/cases":
                return self._send(Handler.cases.open_case(body), 201)
            m = re.fullmatch(rf"{B}/enforcement/cases/([\w.%/-]+)/events", p)
            if m:
                cid = unquote(m.group(1))
                out = Handler.cases.advance(cid, body)
                # Queued here too, so the two backends behave the same way
                # when an officer advances a case. api/notify.py composes the
                # message; this only decides who gets it.
                mine = next((mm for mm in Handler.notify.M.mines.values()
                             if mm.get("mine_code") == out.get("subject_id")),
                            None)
                out["notified"] = 0
                if mine:
                    subj, text = notify.case_assigned(
                        cid, out.get("state"), out.get("subject_id"),
                        body.get("note"), body.get("actor"))
                    out["notified"] = Handler.notify.queue(
                        entity="enforcement.case", entity_id=cid,
                        mine_id=mine["id"], subject=subj, body=text,
                        actor=body.get("actor") or "preview")
                return self._send(out)
        except cases_mod.CaseError as e:
            return self._send({"detail": str(e)}, 400)
        except Exception as e:                        # noqa: BLE001
            return self._send({"detail": f"{type(e).__name__}: {e}"}, 500)

        return self._send({"detail": "Not found"}, 404)


def _parse_multipart(content_type, raw):
    """
    Form fields and files out of a multipart/form-data body.

    email.parser rather than a hand-rolled split on the boundary: boundary
    handling has edge cases (a boundary-like string inside a PDF, CRLF versus
    LF, quoted filenames with semicolons) and getting them wrong on a parser
    that accepts uploads is the kind of bug that is found by someone else.
    The stdlib has one that is maintained; `cgi.FieldStorage`, which used to
    be the obvious answer, was removed in Python 3.13.
    """
    import email
    header = (f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n")
    msg = email.message_from_bytes(header.encode() + raw)
    if not msg.is_multipart():
        raise ValueError("body is not multipart")
    fields, files = {}, []
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        name = part.get_param("name", header="content-disposition")
        filename = part.get_param("filename", header="content-disposition")
        payload = part.get_payload(decode=True)
        if filename:
            files.append((name, filename, payload))
        elif name:
            fields[name] = (payload or b"").decode("utf-8", "replace")
    return fields, files


def _warn_if_static_bundle():
    """
    Shout if web/dist holds a SERVERLESS build.

    That bundle fetches /api/v1/*.json, which this server does not serve, so
    the portal loads and then shows nothing at all while the API is perfectly
    healthy. It is a confusing failure and it is worth one line of detection.
    """
    try:
        js = sorted((DIST / "assets").glob("index-*.js"))
        if not js:
            return
        body = js[-1].read_text(encoding="utf-8", errors="ignore")
        if "mines/index.json" in body:
            print()
            print("  " + "!" * 68)
            print("  WARNING: web/dist holds the SERVERLESS build.")
            print("  It requests /api/v1/*.json, which this server does not serve,")
            print("  so the portal will load and show no data.")
            print("  Fix:  cd web && npm run build")
            print("  " + "!" * 68)
    except OSError:
        pass


def _lan_addresses():
    """
    Addresses another device on this network can actually reach.

    The routing table is asked which interface would carry traffic outward,
    because a machine with a VPN, a container bridge and a Wi-Fi adapter has
    several addresses and only some of them are any use to the phone in your
    hand. No packet is sent — connect() on a UDP socket only selects a route.
    """
    import socket
    found = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for fam, _, _, _, sa in socket.getaddrinfo(socket.gethostname(), None):
            if (fam == socket.AF_INET and sa[0] not in found
                    and not sa[0].startswith("127.")):
                found.append(sa[0])
    except OSError:
        pass
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    # 127.0.0.1 by default: a demo server should not appear on the network
    # because someone forgot a flag. --host 0.0.0.0 is the deliberate choice.
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    print("loading seed ...", flush=True)
    M = Model()
    print(f"  mines                 : {len(M.mines)}")
    print(f"  boundaries            : {len(M.boundaries)}")
    print(f"  production periods    : {len(M.production)}")
    print(f"  royalty demands       : {len(M.demands)}  (derived)")
    print(f"  boundary conflicts    : {len(M.v_overlap)}")
    print(f"  pits beyond boundary  : {len(M.v_pit_beyond)}")
    print(f"  dumps outside lease   : {len(M.v_dump_outside)}")
    print(f"  forest violations     : {sum(1 for f in M.v_forest if (f['undiverted_ha'] or 0) > 0.01)}")
    print(f"  subsidence exposures  : {len(M.v_subsidence)}")
    print(f"  stripping collapses   : {len(M.v_stripping)}")
    print(f"  grade slippage rows   : {len(M.v_slippage)}")

    Handler.api = Api(M)
    # Beside the seed rather than in it: cases are what this deployment did,
    # not part of the demonstration data, and a `git checkout` of the seed
    # must not take an enforcement record with it.
    Handler.cases = CaseApi(
        case_store.CaseStore(ROOT / "data" / "enforcement_cases.json"))
    Handler.storage = StorageApi(M)
    Handler.filing = FilingApi(M)
    Handler.exports = ExportApi(Handler.api, Handler)
    Handler.records = RecordsApi(Handler.exports)
    Handler.notify = NotifyApi(M)
    Handler.queue = QueueApi(ROOT / "data" / "review_queue.json")
    Handler.calibration = CalibrationApi(
        ROOT / "data" / "calibration.json")
    print(f"  enforcement cases     : "
          f"{len(Handler.cases.store.list(limit=100000))}  (writable)")
    if not DIST.is_file() and not (DIST / "index.html").is_file():
        print(f"\nNOTE: {DIST} has no build. Run `npm run build` in web/ to serve the portal.")

    srv = ThreadingHTTPServer((args.host, args.port), Handler)

    print(f"\nMineWatch  ->  http://localhost:{args.port}", flush=True)
    if args.host in ("0.0.0.0", "::"):
        # Bound to every interface, so print the address other devices have to
        # type. "0.0.0.0" is not one of them, and printing it is how people
        # conclude the server is broken when it is only unreachable from where
        # they happen to be looking.
        for ip in _lan_addresses():
            print(f"     on this network  ->  http://{ip}:{args.port}",
                  flush=True)
        print("\n  Reachable by every device on this network, with no "
              "authentication.", flush=True)
        print("  Fine on a trusted LAN for a demonstration; not something to "
              "leave running.", flush=True)
        if sys.platform == "win32":
            # Binding to 0.0.0.0 is necessary and not sufficient. Windows
            # blocks unsolicited inbound connections by default, and harder
            # still on a network classed Public -- which is what most Wi-Fi
            # gets. The server then looks perfectly healthy from this machine
            # and unreachable from every other one, which is a confusing
            # place to start debugging. So say it up front.
            print("\n  Windows blocks inbound connections by default. If "
                  "phones and other\n  machines time out, allow the port "
                  "once, from an ADMIN PowerShell:", flush=True)
            print(f"      New-NetFirewallRule -DisplayName 'MineWatch "
                  f"{args.port}' -Direction Inbound `\n"
                  f"        -Protocol TCP -LocalPort {args.port} -Action Allow "
                  f"`\n        -Profile Private,Public -RemoteAddress "
                  f"LocalSubnet", flush=True)
            print("  -RemoteAddress LocalSubnet keeps it to this network "
                  "rather than\n  anything that can route to this machine.",
                  flush=True)
    else:
        print(f"  Bound to {args.host} only - other devices cannot reach it. "
              f"For phones and\n  other machines on this network, restart "
              f"with:", flush=True)
        print(f"      python data/preview_server.py --host 0.0.0.0 --port "
              f"{args.port}", flush=True)
    print("\n(preview harness, not PostGIS - see the module docstring)",
          flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
