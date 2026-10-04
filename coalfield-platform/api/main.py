"""
MineWatch — Mineral Monitoring & Decision Support Platform
Prototype API. FastAPI over PostGIS.

Serves the demo surface: mine search, GeoJSON layers, spatial analysis
(buffer / overlap / proximity / dump-outside / pit-beyond / forest violation /
subsidence exposure), the consolidated mine view, dashboard aggregates, and
the coal-specific detections — stripping-ratio collapse and grade slippage.

DESIGN RULE THROUGHOUT: nothing returns a bare score. Every flag carries the
arithmetic that produced it, because an officer has to be able to justify
acting on it and a mine operator is entitled to contest it. A number nobody
can interrogate is a liability in an enforcement context, not a feature.
"""

import datetime as dt
import hashlib
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

import psycopg
from psycopg.rows import dict_row
from fastapi import (FastAPI, File, Form, HTTPException, Query, Request,
                     UploadFile)
from fastapi.middleware.cors import CORSMiddleware

import identity
import cases
import objectstore
import ocr
import intake
import returns as rtn
import exports as xp
import notify

DSN = os.environ.get(
    "DATABASE_URL",
    "postgresql://coal:coal@localhost:5432/minewatch",
)

app = FastAPI(
    title="MineWatch — Mineral Monitoring & DSS (prototype API)",
    version="0.1.0",
    description="Prototype API for the mineral monitoring demo across Telangana, Odisha and Andhra Pradesh. Synthetic data.",
)

# Verifies the bearer token and puts its claims where db() will find them.
# Installed before CORS so a rejected token still answers with CORS headers.
identity.install(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # prototype only — locked down before any real deployment
    allow_methods=["*"],
    allow_headers=["*"],
)


@contextmanager
def db():
    """
    A connection that has already told PostgreSQL who is asking.

    EVERY query in this file goes through here, which is the point. The
    jurisdiction claims are set on the connection before the handler gets it,
    so a handler that forgets its WHERE clause -- or a view, or a join two
    levels down -- still cannot read another district. The filtering is not in
    this file at all; it is in db/04_security.sql, and this is the three lines
    that turn it on.

    The DSN must be the minewatch_app role. Row-level security does not apply
    to a table's owner, so connecting as the owner makes every policy inert
    while leaving all of this looking correct. That is what
    data/check_security.py's first assertions exist to catch.
    """
    c = identity.session_claims()
    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT set_config('app.scope', %s, false),"
                "       set_config('app.district_ids', %s, false),"
                "       set_config('app.sensitive', %s, false)",
                (c["scope"], c["districts"], c["sensitive"]))
        yield conn


def fetch(sql: str, params: tuple = ()) -> list[dict]:
    with db() as conn:
        with conn.cursor() as cur:
            # `params if params else None` is not tidying. psycopg scans the
            # statement for %-placeholders whenever it is given a parameter
            # sequence -- INCLUDING an empty one -- and that scan does not
            # skip SQL comments or string literals. A parameterless query
            # containing a literal % anywhere therefore dies with
            #     ProgrammingError: incomplete placeholder: '%'
            # which is what a "30%" inside a comment did to
            # /analytics/risk-watchlist. There are ~69 parameterless queries
            # in this file; passing None sends them verbatim and takes the
            # whole class of failure off the table.
            cur.execute(sql, params if params else None)
            return cur.fetchall()


def fetch_one(sql: str, params: tuple = ()) -> Optional[dict]:
    rows = fetch(sql, params)
    return rows[0] if rows else None


def _geojson(sql: str, params: tuple = ()) -> dict:
    row = fetch_one(f"""
        SELECT json_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(json_agg(f.feature), '[]'::json)
        ) AS fc
        FROM ({sql}) f
    """, params)
    return row["fc"]


# ======================================================================
# Health
# ======================================================================

@app.get("/api/v1/health")
def health():
    """
    Status, and what this backend can actually do.

    The capability block is not decoration: the frontend uses it to decide
    whether to offer the GeoServer-backed offline basemap, which only exists
    on this stack. Advertising it where it does not exist gave a blank map.
    """
    row = fetch_one("SELECT count(*) AS mines FROM mine_master.mine")
    return {
        "status": "ok",
        # What THIS caller can see, not what exists: the count comes back
        # through the same policies as everything else, so an unauthenticated
        # probe reads 0. That is the honest number for the question asked.
        "mines": row["mines"],
        "backend": "postgis",
        # Says out loud whether identity is being enforced. A deployment that
        # has lost its OIDC_ISSUER serves every district to everyone, and this
        # is the first thing anyone curls.
        "auth": "keycloak" if identity.ENABLED else "disabled",
        "capabilities": {
            "wms_basemap": bool(os.environ.get("GEOSERVER_URL", "http://geoserver:8080")),
            "live_scan": True,
            "live_sweep": True,
            "arbitrary_buffer": True,
            # The portal reads these to decide whether to offer the case
            # workflow and whether to mark every recorded name as a claim.
            # They are false on neither backend by accident: the preview
            # server advertises the same two keys, and contract.py check
            # --base caught their absence here the first time this API was
            # ever run against the frozen shapes.
            "enforcement_cases": True,
            # Unlike the preview server, this one takes the actor from a
            # validated token -- but only when identity is actually on.
            "case_actor_is_unverified": not identity.ENABLED,
        },
        # The same field the preview server reports, and for the same reason:
        # absent data has to say it is absent, or "no mines in Andhra
        # Pradesh" and "Andhra Pradesh is out of scope" look identical.
        #
        # This backend does NOT filter the seed -- PostGIS carries every row
        # and row-level security decides what a given officer reads. So the
        # scope is reported from the database rather than from a constant,
        # which is also what makes it true: it is what this caller can
        # actually see, not what a configuration file hoped for.
        "states_in_scope": _states_in_scope(),
    }


def _states_in_scope():
    rows = fetch("""
        SELECT st.name, count(DISTINCT m.id) AS mines,
               count(DISTINCT d.id) AS districts
        FROM mine_master.state st
        JOIN mine_master.district d ON d.state_id = st.id
        LEFT JOIN mine_master.mine m ON m.district_id = d.id
        GROUP BY st.name
        HAVING count(m.id) > 0
        ORDER BY st.name
    """)
    return {
        "states": [r["name"] for r in rows],
        "mines": sum(r["mines"] for r in rows),
        "districts": sum(r["districts"] for r in rows),
        "note": ("Reported from the database, so it is what this caller can "
                 "read. The preview server applies MINEWATCH_STATES to its "
                 "seed instead; here row-level security decides."),
    }


# ======================================================================
# Reference data
# ======================================================================

@app.get("/api/v1/ref/states")
def states():
    return fetch("""
        SELECT s.id, s.name, s.code, s.authority, count(m.id) AS mines
        FROM mine_master.state s
        LEFT JOIN mine_master.district d ON d.state_id = s.id
        LEFT JOIN mine_master.mine m     ON m.district_id = d.id
        GROUP BY s.id, s.name, s.code, s.authority ORDER BY s.name
    """)


@app.get("/api/v1/ref/minerals")
def minerals():
    return fetch("""
        SELECT mn.id, mn.name, mn.category, mn.unit, mn.density_t_per_m3,
               mn.quality_label, mn.quality_unit, mn.royalty_basis,
               mn.royalty_pct, mn.royalty_rate, mn.cess_per_unit,
               mn.sr_viable, mn.sr_marginal, count(m.id) AS mines
        FROM mine_master.mineral mn
        LEFT JOIN mine_master.mine m ON m.mineral_id = mn.id
        GROUP BY mn.id ORDER BY mines DESC, mn.name
    """)


@app.get("/api/v1/ref/districts")
def districts():
    return fetch("""
        SELECT d.id, d.name, d.code, d.state_id, s.name AS state
        FROM mine_master.district d
        JOIN mine_master.state s ON s.id = d.state_id
        ORDER BY s.name, d.name
    """)


@app.get("/api/v1/ref/areas")
def areas():
    return fetch("""
        SELECT a.id, a.name, a.code, c.name AS coalfield,
               -- The multi-mineral names. "coalfield" is kept for any client
               -- still reading it, but a mining field is not always a
               -- coalfield, and the portal reads field / field_type / state.
               c.name AS field, c.field_type, s.name AS state,
               d.name AS hq_district
        FROM mine_master.area a
        JOIN mine_master.mining_field c ON c.id = a.mining_field_id
        LEFT JOIN mine_master.state s    ON s.id = c.state_id
        LEFT JOIN mine_master.district d ON d.id = a.hq_district_id
        ORDER BY a.name
    """)


@app.get("/api/v1/ref/grades")
def grades():
    return fetch("""
        SELECT g.id, g.code, g.quality_min, g.quality_max, g.basic_price,
               -- A band is meaningless without its unit: 4.2 is a specific
               -- gravity, 4200 is kcal/kg. Missing, the portal rendered
               -- "undefined" where the unit belongs.
               mn.name AS mineral, mn.quality_unit, mn.quality_label
        FROM mine_master.mineral_grade g
        JOIN mine_master.mineral mn ON mn.id = g.mineral_id
        ORDER BY g.quality_max DESC
    """)


@app.get("/api/v1/ref/companies")
def companies():
    return fetch("""
        SELECT c.id, c.name, c.company_type, count(m.id) AS mines
        FROM mine_master.company c
        LEFT JOIN mine_master.mine m ON m.company_id = c.id
        GROUP BY c.id, c.name, c.company_type ORDER BY mines DESC
    """)


@app.get("/api/v1/ref/roles")
def roles():
    return fetch("""
        SELECT u.id, u.username, u.full_name, r.name AS role, u.district_id, u.area_id
        FROM governance.app_user u
        JOIN governance.app_role r ON r.id = u.role_id
        ORDER BY u.id
    """)


# ======================================================================
# Mine master
# ======================================================================

@app.get("/api/v1/mines")
def list_mines(
    q: Optional[str] = None,
    district_id: Optional[int] = None,
    area_id: Optional[int] = None,
    grade_id: Optional[int] = None,
    mine_type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(100, le=1000),
    offset: int = 0,
):
    where, params = ["1=1"], []
    if q:
        where.append("(m.mine_name ILIKE %s OR m.mine_code ILIKE %s "
                     "OR m.system_id ILIKE %s OR m.block_name ILIKE %s OR co.name ILIKE %s)")
        params += [f"%{q}%"] * 5
    if district_id:
        where.append("m.district_id = %s")
        params.append(district_id)
    if area_id:
        where.append("m.area_id = %s")
        params.append(area_id)
    if mine_type:
        where.append("m.mine_type = %s")
        params.append(mine_type)
    if status:
        where.append("m.status = %s")
        params.append(status)
    if grade_id:
        where.append("EXISTS (SELECT 1 FROM mine_master.mine_grade mg "
                     "WHERE mg.mine_id = m.id AND mg.grade_id = %s)")
        params.append(grade_id)

    params += [limit, offset]
    return fetch(f"""
        SELECT m.id, m.system_id, m.mine_code, m.mine_name, m.block_name, m.status,
               m.mine_type, m.mining_method, m.lease_area_ha, m.rated_capacity_mtpa,
               m.grant_date, m.expiry_date,
               a.name AS area, d.name AS district, co.name AS company,
               g.code AS primary_grade,
               (m.expiry_date - CURRENT_DATE) AS days_to_expiry
        FROM mine_master.mine m
        JOIN mine_master.area a       ON a.id = m.area_id
        JOIN mine_master.district d   ON d.id = m.district_id
        JOIN mine_master.company co   ON co.id = m.company_id
        LEFT JOIN mine_master.mine_grade mg ON mg.mine_id = m.id AND mg.is_primary
        LEFT JOIN mine_master.mineral_grade g  ON g.id = mg.grade_id
        WHERE {' AND '.join(where)}
        ORDER BY m.id
        LIMIT %s OFFSET %s
    """, tuple(params))


@app.get("/api/v1/mines/suggest")
def suggest(q: str, limit: int = 10):
    """
    Auto-suggest for the map search box.

    Ranked on the BEST similarity across mine name, code and block name. Ranking
    on the name alone looks fine until someone types a mine code: every row then
    scores NULL and the list collapses to alphabetical order — which is exactly
    the search a field officer runs first.
    """
    return fetch("""
        SELECT m.id, m.mine_code, m.mine_name, m.block_name,
               d.name AS district, a.name AS area,
               GREATEST(similarity(m.mine_name, %s),
                        similarity(m.mine_code, %s),
                        similarity(m.block_name, %s)) AS score
        FROM mine_master.mine m
        JOIN mine_master.district d ON d.id = m.district_id
        JOIN mine_master.area a     ON a.id = m.area_id
        WHERE m.mine_name ILIKE %s OR m.mine_code ILIKE %s OR m.block_name ILIKE %s
        ORDER BY score DESC NULLS LAST, m.mine_name
        LIMIT %s
    """, (q, q, q, f"%{q}%", f"%{q}%", f"%{q}%", limit))


@app.get("/api/v1/mines/{mine_id}")
def mine_detail(mine_id: int):
    """
    Consolidated mine view: master data, grades worked, production and
    overburden, revenue, spatial record, compliance and documents in one
    payload. This is the side panel the demo opens on any map click, and it is
    the single-source-of-truth claim made concrete.
    """
    mine = fetch_one("""
        SELECT m.*, a.name AS area, a.code AS area_code,
               cf.name AS coalfield,
               cf.name AS field, cf.field_type, mn.name AS mineral,
               d.name AS district, md.name AS mandal, v.name AS village,
               v.population AS village_population,
               co.name AS company, co.company_type, co.phone, co.email,
               (m.expiry_date - CURRENT_DATE) AS days_to_expiry
        FROM mine_master.mine m
        JOIN mine_master.area a       ON a.id = m.area_id
        JOIN mine_master.mining_field cf ON cf.id = a.mining_field_id
        LEFT JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        JOIN mine_master.district d   ON d.id = m.district_id
        LEFT JOIN mine_master.mandal md ON md.id = m.mandal_id
        LEFT JOIN mine_master.village v ON v.id = m.village_id
        JOIN mine_master.company co   ON co.id = m.company_id
        WHERE m.id = %s
    """, (mine_id,))
    if not mine:
        raise HTTPException(404, "Mine not found")

    grades = fetch("""
        SELECT g.id, g.code, g.quality_min, g.quality_max, g.basic_price,
               mn.quality_label, mn.quality_unit,
               mg.is_primary, mg.share_pct
        FROM mine_master.mine_grade mg
        JOIN mine_master.mineral_grade g ON g.id = mg.grade_id
        JOIN mine_master.mineral mn      ON mn.id = g.mineral_id
        WHERE mg.mine_id = %s ORDER BY mg.is_primary DESC, mg.share_pct DESC
    """, (mine_id,))

    production = fetch("""
        SELECT period_start, period_end, rom_tonne, ob_removed_cum,
               beneficiated_tonne, closing_stock_t, working_days, entry_mode,
               CASE WHEN rom_tonne > 0
                    THEN ROUND((ob_removed_cum / rom_tonne)::numeric, 2) END
                                                        AS stripping_ratio
        FROM operations.production_period
        WHERE mine_id = %s ORDER BY period_start
    """, (mine_id,))

    revenue = fetch_one("""
        SELECT total_demanded, total_paid, outstanding, oldest_unpaid_due
        FROM revenue.v_outstanding WHERE mine_id = %s
    """, (mine_id,)) or {"total_demanded": 0, "total_paid": 0, "outstanding": 0,
                         "oldest_unpaid_due": None}

    boundaries = fetch("""
        SELECT id, version, is_current, source, survey_date, accuracy_m, quality,
               valid_from, valid_to,
               ROUND((ST_Area(geom::geography) / 10000)::numeric, 2) AS computed_ha
        FROM spatial.mine_boundary WHERE mine_id = %s ORDER BY version
    """, (mine_id,))

    seams = fetch("""
        SELECT s.id, s.seam_name, s.thickness_m, s.depth_m, s.gradient_deg, s.workable,
               g.code AS grade
        FROM spatial.ore_seam s
        LEFT JOIN mine_master.mineral_grade g ON g.id = s.grade_id
        WHERE s.mine_id = %s ORDER BY s.depth_m
    """, (mine_id,))

    dumps = fetch("""
        SELECT d.id, d.dump_name, d.dump_type, d.volume_mcum, d.height_m,
               d.stability, d.reclaimed,
               ROUND((ST_Area(d.geom::geography) / 10000)::numeric, 2) AS dump_ha,
               COALESCE(o.outside_ha, 0) AS outside_ha
        FROM spatial.ob_dump d
        LEFT JOIN spatial.v_dump_outside_lease o ON o.dump_id = d.id
        WHERE d.mine_id = %s ORDER BY d.dump_name
    """, (mine_id,))

    conflicts = fetch("""
        SELECT mine_b_id AS other_mine_id, mine_b_code AS other_mine_code,
               mine_b AS other_mine, overlap_ha
        FROM spatial.v_mine_overlap WHERE mine_a_id = %s
        UNION ALL
        SELECT mine_a_id, mine_a_code, mine_a, overlap_ha
        FROM spatial.v_mine_overlap WHERE mine_b_id = %s
    """, (mine_id, mine_id))

    protected = fetch("""
        SELECT layer_type, reference_name, intersects, distance_m, encroach_ha
        FROM spatial.v_protected_conflict
        WHERE mine_id = %s ORDER BY intersects DESC, distance_m
    """, (mine_id,))

    forest = fetch_one("""
        SELECT forest_in_lease_ha, diverted_ha, undiverted_ha, no_diversion_on_record
        FROM spatial.v_forest_violation WHERE mine_id = %s
    """, (mine_id,))

    diversions = fetch("""
        SELECT proposal_no, stage, diverted_ha, approved_on, ca_land_ha
        FROM spatial.forest_diversion WHERE mine_id = %s ORDER BY approved_on
    """, (mine_id,))

    subsidence = fetch("""
        SELECT habitation, population, risk_level, max_subsidence_m, exposed_ha
        FROM spatial.v_subsidence_exposure WHERE mine_id = %s
        ORDER BY population DESC
    """, (mine_id,))

    pit = fetch_one("""
        SELECT survey_date, source, pit_ha, beyond_ha
        FROM spatial.v_pit_beyond_boundary WHERE mine_id = %s
    """, (mine_id,))

    change_detection = fetch_one("""
        SELECT detection_id, from_date, to_date, interval_days, sensor,
               index_used, threshold, scene_shift, change_ha,
               outside_boundary_ha, pct_outside
        FROM spatial.v_change_alert WHERE mine_id = %s
        ORDER BY to_date DESC LIMIT 1
    """, (mine_id,))

    volumetrics = fetch_one("""
        SELECT survey_date, source, pit_ha, mean_depth_m, surveyed_mcum,
               reported_ob_mcum, material_void_mcum, accounted_mcum,
               unaccounted_mcum, ratio_surveyed_to_accounted
        FROM spatial.v_volumetric_reconciliation WHERE mine_id = %s
    """, (mine_id,))

    slippage = fetch("""
        SELECT sampled_on, declared_grade, declared_band, assayed_value, analysed_grade,
               declared_price, analysed_price, price_gap_per_t, lab
        FROM revenue.v_grade_slippage WHERE mine_id = %s
        ORDER BY sampled_on DESC LIMIT 12
    """, (mine_id,))

    incidents = fetch("""
        SELECT occurred_on, category, severity, dgms_ref, closed
        FROM operations.safety_incident WHERE mine_id = %s ORDER BY occurred_on DESC
    """, (mine_id,))

    docs = fetch("""
        SELECT id, category, title, version, status, valid_until, uploaded_at,
               page_count, ocr_status,
               (valid_until IS NOT NULL AND valid_until < CURRENT_DATE) AS expired
        FROM documents.document WHERE mine_id = %s ORDER BY category
    """, (mine_id,))
    # Fields read out of each document's text, counted the way
    # /documents/coverage and the discrepancy list read them -- on demand, via
    # api/extraction.py -- since documents.extracted_field is not populated.
    fields_by_doc = {}
    for pg in fetch("""
        SELECT pg.document_id, pg.page_no, pg.text
        FROM documents.document_page pg
        JOIN documents.document d ON d.id = pg.document_id
        WHERE d.mine_id = %s AND pg.text IS NOT NULL
    """, (mine_id,)):
        fields_by_doc[pg["document_id"]] = (
            fields_by_doc.get(pg["document_id"], 0)
            + len(extr.extract(pg["text"], pg["page_no"])))
    docs = [dict(d, fields=fields_by_doc.get(d["id"], 0)) for d in docs]

    penalties = fetch("""
        SELECT reason, amount, levied_on, paid
        FROM revenue.penalty WHERE mine_id = %s ORDER BY levied_on DESC
    """, (mine_id,))

    return {
        "mine": mine,
        "grades": grades,
        "production": production,
        "revenue": revenue,
        "boundaries": boundaries,
        "seams": seams,
        "dumps": dumps,
        "conflicts": conflicts,
        "protected_proximity": protected,
        "forest": forest,
        "diversions": diversions,
        "subsidence": subsidence,
        "pit": pit,
        "volumetrics": volumetrics,
        "change_detection": change_detection,
        "grade_slippage": slippage,
        "incidents": incidents,
        "documents": docs,
        # Where this mine's own files contradict its master record, computed
        # by the same extraction the repository-wide list uses -- scoped to
        # the mine rather than re-derived.
        "document_discrepancies": [
            x for x in document_discrepancies(limit=100000)
            if x["mine_id"] == mine_id],
        "penalties": penalties,
    }


# ======================================================================
# Spatial — GeoJSON layers
# ======================================================================

@app.get("/api/v1/spatial/mines.geojson")
def mines_geojson(
    district_id: Optional[int] = None,
    area_id: Optional[int] = None,
    status: Optional[str] = None,
    mine_type: Optional[str] = None,
    bbox: Optional[str] = Query(None, description="minLon,minLat,maxLon,maxLat"),
    # The portal sends both, and the preview server has always honoured them.
    # Without them here the state and mineral filters did nothing on the real
    # stack: every mine stayed on the map whatever was chosen.
    state_id: Optional[int] = None,
    mineral_id: Optional[int] = None,
):
    where, params = ["b.is_current"], []
    if state_id:
        where.append("d.state_id = %s")
        params.append(state_id)
    if mineral_id:
        where.append("m.mineral_id = %s")
        params.append(mineral_id)
    if district_id:
        where.append("m.district_id = %s")
        params.append(district_id)
    if area_id:
        where.append("m.area_id = %s")
        params.append(area_id)
    if status:
        where.append("m.status = %s")
        params.append(status)
    if mine_type:
        where.append("m.mine_type = %s")
        params.append(mine_type)
    if bbox:
        try:
            x1, y1, x2, y2 = [float(v) for v in bbox.split(",")]
        except ValueError:
            raise HTTPException(400, "bbox must be minLon,minLat,maxLon,maxLat")
        where.append("b.geom && ST_MakeEnvelope(%s,%s,%s,%s,4326)")
        params += [x1, y1, x2, y2]

    return _geojson(f"""
        SELECT json_build_object(
            'type', 'Feature',
            'id', m.id,
            'geometry', ST_AsGeoJSON(ST_Force2D(b.geom))::json,
            'properties', json_build_object(
                'id', m.id, 'mine_code', m.mine_code, 'mine_name', m.mine_name,
                'status', m.status, 'mine_type', m.mine_type, 'area', a.name,
                'district', d.name, 'lease_area_ha', m.lease_area_ha,
                'rated_capacity_mtpa', m.rated_capacity_mtpa,
                'days_to_expiry', (m.expiry_date - CURRENT_DATE),
                'mineral', mn.name, 'state', s.name
            )
        ) AS feature
        FROM spatial.mine_boundary b
        JOIN mine_master.mine m      ON m.id = b.mine_id
        JOIN mine_master.area a      ON a.id = m.area_id
        JOIN mine_master.district d  ON d.id = m.district_id
        LEFT JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        LEFT JOIN mine_master.state s    ON s.id = d.state_id
        WHERE {' AND '.join(where)}
    """, tuple(params))


@app.get("/api/v1/spatial/reference/{layer_type}.geojson")
def reference_geojson(layer_type: str):
    valid = {"forest", "eco_sensitive", "water_body", "habitation", "railway"}
    if layer_type not in valid:
        raise HTTPException(400, f"layer_type must be one of {sorted(valid)}")
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'id', r.id,
            'geometry', ST_AsGeoJSON(r.geom)::json,
            'properties', json_build_object(
                'id', r.id, 'name', r.name, 'layer_type', r.layer_type,
                'is_sensitive', r.is_sensitive, 'source', r.source,
                'population', (r.attributes->>'population')
            )
        ) AS feature
        FROM spatial.reference_layer r WHERE r.layer_type = %s
    """, (layer_type,))


@app.get("/api/v1/spatial/pits.geojson")
def pits_geojson():
    """Surveyed excavation footprints — what was actually dug."""
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', p.id,
            'geometry', ST_AsGeoJSON(ST_Force2D(p.geom))::json,
            'properties', json_build_object(
                'mine_id', p.mine_id, 'survey_date', p.survey_date,
                'source', p.source, 'max_depth_m', p.max_depth_m)
        ) AS feature
        FROM spatial.working_pit p
        JOIN (SELECT mine_id, max(survey_date) AS d
              FROM spatial.working_pit GROUP BY mine_id) l
          ON l.mine_id = p.mine_id AND l.d = p.survey_date
    """)


@app.get("/api/v1/spatial/dumps.geojson")
def dumps_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', d.id,
            'geometry', ST_AsGeoJSON(d.geom)::json,
            'properties', json_build_object(
                'mine_id', d.mine_id, 'dump_name', d.dump_name,
                'dump_type', d.dump_type, 'volume_mcum', d.volume_mcum,
                'stability', d.stability, 'reclaimed', d.reclaimed)
        ) AS feature
        FROM spatial.ob_dump d
    """)


@app.get("/api/v1/spatial/subsidence.geojson")
def subsidence_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', s.id,
            'geometry', ST_AsGeoJSON(s.geom)::json,
            'properties', json_build_object(
                'mine_id', s.mine_id, 'risk_level', s.risk_level,
                'max_subsidence_m', s.max_subsidence_m, 'last_survey', s.last_survey)
        ) AS feature
        FROM spatial.subsidence_zone s
    """)


@app.get("/api/v1/spatial/seams.geojson")
def seams_geojson(mine_id: Optional[int] = None):
    where = "WHERE s.mine_id = %s" if mine_id else ""
    params = (mine_id,) if mine_id else ()
    return _geojson(f"""
        SELECT json_build_object(
            'type', 'Feature', 'id', s.id,
            'geometry', ST_AsGeoJSON(s.geom)::json,
            'properties', json_build_object(
                'mine_id', s.mine_id, 'seam_name', s.seam_name,
                'thickness_m', s.thickness_m, 'depth_m', s.depth_m,
                'grade', g.code, 'workable', s.workable)
        ) AS feature
        FROM spatial.ore_seam s
        LEFT JOIN mine_master.mineral_grade g ON g.id = s.grade_id
        {where}
    """, params)


@app.get("/api/v1/spatial/boundary-versions/{mine_id}.geojson")
def boundary_versions_geojson(mine_id: int):
    """Version history overlay — supports the compare-and-rollback demo."""
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', b.id,
            'geometry', ST_AsGeoJSON(ST_Force2D(b.geom))::json,
            'properties', json_build_object(
                'version', b.version, 'is_current', b.is_current,
                'source', b.source, 'survey_date', b.survey_date,
                'accuracy_m', b.accuracy_m, 'quality', b.quality,
                'valid_from', b.valid_from, 'valid_to', b.valid_to)
        ) AS feature
        FROM spatial.mine_boundary b WHERE b.mine_id = %s ORDER BY b.version
    """, (mine_id,))


# ======================================================================
# Spatial analysis
# ======================================================================

@app.get("/api/v1/spatial/analysis/buffer")
def buffer_analysis(mine_id: int, distance_m: float = Query(1000, ge=1, le=25000)):
    """Buffer a mine boundary and report everything caught inside it."""
    buf = _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'geometry', ST_AsGeoJSON(
                ST_Buffer(ST_Force2D(b.geom)::geography, %s)::geometry)::json,
            'properties', json_build_object('mine_id', b.mine_id, 'distance_m', %s)
        ) AS feature
        FROM spatial.mine_boundary b WHERE b.mine_id = %s AND b.is_current
    """, (distance_m, distance_m, mine_id))

    caught_mines = fetch("""
        SELECT m2.id, m2.mine_code, m2.mine_name, m2.status, m2.mine_type,
               ROUND(ST_Distance(b1.geom::geography, b2.geom::geography)::numeric, 1) AS distance_m
        FROM spatial.mine_boundary b1
        JOIN spatial.mine_boundary b2
          ON b2.mine_id <> b1.mine_id AND b2.is_current
         AND ST_DWithin(b1.geom::geography, b2.geom::geography, %s)
        JOIN mine_master.mine m2 ON m2.id = b2.mine_id
        WHERE b1.mine_id = %s AND b1.is_current
        ORDER BY distance_m
    """, (distance_m, mine_id))

    caught_refs = fetch("""
        SELECT r.id, r.name, r.layer_type, r.is_sensitive,
               ROUND(ST_Distance(b.geom::geography, r.geom::geography)::numeric, 1) AS distance_m,
               ST_Intersects(b.geom, r.geom) AS intersects
        FROM spatial.mine_boundary b
        JOIN spatial.reference_layer r
          ON ST_DWithin(b.geom::geography, r.geom::geography, %s)
        WHERE b.mine_id = %s AND b.is_current
        ORDER BY distance_m
    """, (distance_m, mine_id))

    return {"buffer": buf, "mines_within": caught_mines, "reference_within": caught_refs}


@app.get("/api/v1/spatial/analysis/overlap")
def overlap_analysis(min_ha: float = 0.0):
    """Mine-on-mine boundary conflicts, largest first."""
    return fetch("""
        SELECT mine_a_id, mine_b_id, mine_a_code, mine_b_code, mine_a, mine_b, overlap_ha
        FROM spatial.v_mine_overlap
        WHERE overlap_ha > %s
        ORDER BY overlap_ha DESC
    """, (min_ha,))


@app.get("/api/v1/spatial/analysis/overlap.geojson")
def overlap_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'geometry', ST_AsGeoJSON(ST_Force2D(overlap_geom))::json,
            'properties', json_build_object(
                'mine_a_id', mine_a_id, 'mine_b_id', mine_b_id,
                'mine_a_code', mine_a_code, 'mine_b_code', mine_b_code,
                'overlap_ha', overlap_ha)
        ) AS feature
        FROM spatial.v_mine_overlap
    """)


@app.get("/api/v1/spatial/analysis/proximity")
def proximity_analysis(only_encroaching: bool = False):
    """Proximity / encroachment against forest, eco-sensitive, water and habitation."""
    clause = "WHERE intersects" if only_encroaching else ""
    return fetch(f"""
        SELECT mine_id, mine_code, mine_name, layer_type, reference_name,
               intersects, distance_m, encroach_ha
        FROM spatial.v_protected_conflict
        {clause}
        ORDER BY intersects DESC, encroach_ha DESC NULLS LAST, distance_m
        LIMIT 250
    """)


@app.get("/api/v1/spatial/analysis/dump-outside")
def dump_outside():
    """
    Overburden dumps extending beyond the sanctioned lease.

    Routine, expensive, and undetectable without spatial data — the dump is
    inside nobody's return, because a return records tonnes, not footprints.
    """
    return fetch("""
        SELECT dump_id, mine_id, mine_code, mine_name, dump_name, dump_type,
               volume_mcum, stability, dump_ha, outside_ha,
               ROUND((100.0 * outside_ha / NULLIF(dump_ha, 0))::numeric, 1) AS pct_outside
        FROM spatial.v_dump_outside_lease
        ORDER BY outside_ha DESC
    """)


@app.get("/api/v1/spatial/analysis/dump-outside.geojson")
def dump_outside_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', dump_id,
            'geometry', ST_AsGeoJSON(outside_geom)::json,
            'properties', json_build_object(
                'mine_id', mine_id, 'mine_code', mine_code,
                'dump_name', dump_name, 'outside_ha', outside_ha)
        ) AS feature
        FROM spatial.v_dump_outside_lease
    """)


@app.get("/api/v1/spatial/analysis/pit-beyond")
def pit_beyond():
    """
    Surveyed excavation extending beyond the sanctioned boundary.

    The most direct measure of unauthorised extraction the platform holds:
    sanctioned footprint versus what the survey says was actually dug.
    """
    return fetch("""
        SELECT mine_id, mine_code, mine_name, survey_date, source,
               pit_ha, beyond_ha,
               ROUND((100.0 * beyond_ha / NULLIF(pit_ha, 0))::numeric, 1) AS pct_beyond
        FROM spatial.v_pit_beyond_boundary
        ORDER BY beyond_ha DESC
    """)


@app.get("/api/v1/spatial/analysis/pit-beyond.geojson")
def pit_beyond_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', mine_id,
            'geometry', ST_AsGeoJSON(ST_Force2D(beyond_geom))::json,
            'properties', json_build_object(
                'mine_id', mine_id, 'mine_code', mine_code, 'beyond_ha', beyond_ha)
        ) AS feature
        FROM spatial.v_pit_beyond_boundary
    """)


@app.get("/api/v1/spatial/analysis/forest-violation")
def forest_violation():
    """
    Forest land inside the lease that carries no Stage-II diversion order.

    Sanction to mine is not sanction to mine forest. The two approvals come
    from different authorities under different statutes, and only a spatial
    system can tell you the mining lease covers ground the diversion order
    does not.
    """
    return fetch("""
        SELECT mine_id, mine_code, mine_name, forest_in_lease_ha, diverted_ha,
               undiverted_ha, no_diversion_on_record
        FROM spatial.v_forest_violation
        WHERE undiverted_ha > 0.01
        ORDER BY undiverted_ha DESC
    """)


@app.get("/api/v1/spatial/analysis/forest-violation.geojson")
def forest_violation_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', mine_id,
            'geometry', ST_AsGeoJSON(violation_geom)::json,
            'properties', json_build_object(
                'mine_id', mine_id, 'mine_code', mine_code,
                'undiverted_ha', undiverted_ha,
                'no_diversion_on_record', no_diversion_on_record)
        ) AS feature
        FROM spatial.v_forest_violation
        WHERE undiverted_ha > 0.01
    """)


@app.get("/api/v1/spatial/analysis/subsidence-exposure")
def subsidence_exposure():
    """Habitation inside a subsidence zone over underground workings."""
    return fetch("""
        SELECT zone_id, mine_id, mine_code, mine_name, risk_level,
               max_subsidence_m, habitation, population, exposed_ha
        FROM spatial.v_subsidence_exposure
        ORDER BY CASE risk_level WHEN 'High' THEN 3 WHEN 'Moderate' THEN 2 ELSE 1 END DESC,
                 population DESC
    """)


# ======================================================================
# Dashboards / MIS
# ======================================================================

@app.get("/api/v1/mis/summary")
def mis_summary():
    totals = fetch_one("""
        SELECT
            (SELECT count(*) FROM mine_master.mine)                             AS total_mines,
            (SELECT count(*) FROM mine_master.mine WHERE status='Producing')    AS producing_mines,
            (SELECT count(*) FROM mine_master.mine WHERE mine_type='Underground') AS underground_mines,
            (SELECT ROUND(SUM(lease_area_ha)::numeric, 2) FROM mine_master.mine) AS total_area_ha,
            (SELECT ROUND(SUM(rated_capacity_mtpa)::numeric, 2) FROM mine_master.mine
              WHERE status='Producing')                                          AS rated_mtpa,
            (SELECT count(*) FROM mine_master.mine
              WHERE expiry_date BETWEEN CURRENT_DATE AND CURRENT_DATE + 365)     AS expiring_365d,
            (SELECT count(*) FROM spatial.v_mine_overlap)                        AS overlap_conflicts,
            (SELECT count(*) FROM spatial.v_protected_conflict WHERE intersects)  AS protected_encroachments,
            (SELECT count(*) FROM spatial.v_dump_outside_lease)                  AS dumps_outside,
            (SELECT count(*) FROM spatial.v_pit_beyond_boundary)                 AS pits_beyond,
            (SELECT count(*) FROM spatial.v_forest_violation WHERE undiverted_ha > 0.01)
                                                                                 AS forest_violations,
            (SELECT count(*) FROM spatial.v_subsidence_exposure)                 AS subsidence_exposures,
            (SELECT count(*) FROM spatial.v_change_alert)                        AS change_alerts
    """)
    revenue = fetch_one("""
        SELECT ROUND(SUM(total_demanded)::numeric, 2) AS demanded,
               ROUND(SUM(total_paid)::numeric, 2)     AS collected,
               ROUND(SUM(outstanding)::numeric, 2)    AS outstanding,
               ROUND((100.0 * SUM(total_paid) / NULLIF(SUM(total_demanded), 0))::numeric, 1)
                                                      AS collection_efficiency_pct
        FROM revenue.v_outstanding
    """)
    by_district = fetch("""
        SELECT d.id AS district_id, d.name AS district,
               count(m.id) AS mines,
               count(m.id) FILTER (WHERE m.status = 'Producing') AS producing,
               ROUND(SUM(m.rated_capacity_mtpa)::numeric, 2) AS mtpa,
               ROUND(COALESCE(SUM(o.outstanding), 0)::numeric, 2) AS outstanding
        FROM mine_master.district d
        LEFT JOIN mine_master.mine m ON m.district_id = d.id
        LEFT JOIN revenue.v_outstanding o ON o.mine_id = m.id
        GROUP BY d.id, d.name ORDER BY mines DESC
    """)
    by_area = fetch("""
        SELECT a.id AS area_id, a.name AS area, a.code,
               count(m.id) AS mines,
               ROUND(SUM(m.rated_capacity_mtpa)::numeric, 2) AS mtpa
        FROM mine_master.area a
        LEFT JOIN mine_master.mine m ON m.area_id = a.id
        GROUP BY a.id, a.name, a.code ORDER BY mtpa DESC NULLS LAST
    """)
    by_grade = fetch("""
        SELECT g.code AS grade, mn.name AS mineral, mn.quality_label,
               mn.quality_unit, g.quality_min, g.quality_max, g.basic_price,
               count(mg.mine_id) AS mines
        FROM mine_master.mineral_grade g
        LEFT JOIN mine_master.mine_grade mg ON mg.grade_id = g.id
        JOIN mine_master.mineral mn ON mn.id = g.mineral_id
        GROUP BY g.id, g.code, mn.name, mn.quality_label, mn.quality_unit,
                 g.quality_min, g.quality_max, g.basic_price
        ORDER BY mn.name, g.quality_max DESC
    """)
    by_type = fetch("""
        SELECT mine_type, count(*) AS mines FROM mine_master.mine
        GROUP BY mine_type ORDER BY mines DESC
    """)
    by_status = fetch("""
        SELECT status, count(*) AS mines FROM mine_master.mine
        GROUP BY status ORDER BY mines DESC
    """)
    production_trend = fetch("""
        SELECT period_start AS month,
               ROUND(SUM(rom_tonne)::numeric, 0) AS coal_t,
               ROUND(SUM(ob_removed_cum)::numeric, 0) AS ob_cum,
               CASE WHEN SUM(rom_tonne) > 0
                    THEN ROUND((SUM(ob_removed_cum) / SUM(rom_tonne))::numeric, 2) END
                                                      AS stripping_ratio
        FROM operations.production_period
        GROUP BY period_start ORDER BY period_start
    """)
    despatch_mix = fetch("""
        SELECT mode, ROUND(SUM(quantity_t)::numeric, 0) AS quantity_t
        FROM operations.despatch GROUP BY mode ORDER BY quantity_t DESC
    """)
    return {
        "totals": totals,
        "revenue": revenue,
        "by_district": by_district,
        "by_area": by_area,
        "by_grade": by_grade,
        "by_type": by_type,
        "by_status": by_status,
        "production_trend": production_trend,
        "despatch_mix": despatch_mix,
    }


# ======================================================================
# Analytics
# ======================================================================

@app.get("/api/v1/analytics/production-anomalies")
def production_anomalies(threshold: float = Query(3.5, ge=1.0), limit: int = 50):
    """
    Robust (MAD-based) z-score on monthly ROM coal.

    Deliberately not a black box. Every flag returns the observed quantity, the
    mine's own median, the deviation multiple, and utilisation against rated
    capacity — because an officer has to be able to justify acting on it.
    """
    return fetch("""
        WITH stats AS (
            SELECT mine_id,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY rom_tonne) AS median_qty,
                   percentile_cont(0.5) WITHIN GROUP (
                       ORDER BY abs(rom_tonne - (
                           SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p2.rom_tonne)
                           FROM operations.production_period p2
                           WHERE p2.mine_id = p.mine_id))
                   ) AS mad
            FROM operations.production_period p
            GROUP BY mine_id
            HAVING count(*) >= 6
        )
        SELECT p.mine_id, m.mine_code, m.mine_name, d.name AS district, a.name AS area,
               p.period_start, p.rom_tonne,
               ROUND(s.median_qty::numeric, 2)                       AS median_qty,
               ROUND((0.6745 * (p.rom_tonne - s.median_qty)
                      / NULLIF(s.mad, 0))::numeric, 2)               AS robust_z,
               ROUND((p.rom_tonne / NULLIF(s.median_qty, 0))::numeric, 2) AS times_median,
               m.rated_capacity_mtpa,
               ROUND((100.0 * p.rom_tonne
                      / NULLIF(m.rated_capacity_mtpa * 1000000 / 12.0, 0))::numeric, 1)
                                                                     AS pct_of_monthly_capacity
        FROM operations.production_period p
        JOIN stats s                  ON s.mine_id = p.mine_id
        JOIN mine_master.mine m       ON m.id = p.mine_id
        JOIN mine_master.district d   ON d.id = m.district_id
        JOIN mine_master.area a       ON a.id = m.area_id
        WHERE s.mad > 0
          AND abs(0.6745 * (p.rom_tonne - s.median_qty) / s.mad) >= %s
        ORDER BY abs(0.6745 * (p.rom_tonne - s.median_qty) / s.mad) DESC
        LIMIT %s
    """, (threshold, limit))


@app.get("/api/v1/analytics/stripping-anomalies")
def stripping_anomalies(limit: int = 50):
    """
    Stripping-ratio collapse — the detection that only works because coal and
    overburden are reported together.

    You cannot win coal from an opencast pit without moving the rock above it.
    The ratio of overburden removed to coal produced is a physical property of
    the pit and it moves slowly. When it collapses, the coal on the return is
    not supported by the rock that was actually moved.

    Every row states its own arithmetic: this month's ratio, the mine's own
    median ratio, the coal the reported overburden would support at that
    median, and the difference. That difference is the number an officer puts
    in a notice — and the number the operator gets to contest.
    """
    return fetch("""
        SELECT mine_id, mine_code, mine_name, district, period_start,
               stripping_ratio, median_ratio, ratio_of_median,
               rom_tonne, ob_removed_cum, implied_output_t, unexplained_output_t
        FROM operations.v_stripping_anomaly
        ORDER BY ratio_of_median ASC
        LIMIT %s
    """, (limit,))


@app.get("/api/v1/analytics/grade-slippage")
def grade_slippage(limit: int = 50):
    """
    Declared grade below third-party analysis.

    Royalty is ad valorem on the notified price of the DECLARED grade band.
    Declare a lower band than the coal actually assays and the royalty is
    short-levied — computable to the rupee, per tonne, per consignment. This
    is a pure-arithmetic finding with no model in it, which is what makes it
    survivable in an appeal.

    AT THE MINERAL'S OWN RATE. This multiplied every price gap by 0.14 —
    coal's rate — for all ten minerals. Chromite is 15% and Manganese is 5%,
    so both were wrong; and Limestone is not ad valorem at all, so its five
    slippage rows carried a rupee figure for a shortfall that does not exist,
    in the one view whose output is meant to survive an appeal. A per-unit
    mineral's royalty does not move with the notified price, so the shortfall
    is zero and the basis is reported alongside it rather than left implied.
    """
    return fetch("""
        SELECT s.analysis_id, s.mine_id, s.mine_code, s.mine_name, s.district,
               s.sampled_on, s.declared_grade, s.declared_band, s.assayed_value,
               s.analysed_grade, s.declared_price, s.analysed_price,
               s.price_gap_per_t, s.lab,
               mn.royalty_basis,
               ROUND((s.price_gap_per_t
                      * CASE WHEN mn.royalty_basis = 'ad_valorem'
                             THEN COALESCE(mn.royalty_pct, 0) ELSE 0 END
                      / 100.0)::numeric, 2) AS royalty_short_per_t
        FROM revenue.v_grade_slippage s
        JOIN mine_master.mine m     ON m.id = s.mine_id
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        ORDER BY s.price_gap_per_t DESC, s.sampled_on DESC
        LIMIT %s
    """, (limit,))


@app.get("/api/v1/analytics/risk-watchlist")
def risk_watchlist(limit: int = 25):
    """
    Unauthorised-mining risk: spatial signals fused with operational ones.

    Weights are deliberately visible and tunable rather than learned, so the
    department can adjust them and every score decomposes into its inputs. A
    learned weighting would score marginally better and be worth considerably
    less, because nobody could explain a single flag in a hearing.
    """
    return fetch("""
        WITH overlap_signal AS (
            SELECT mine_id, SUM(overlap_ha) AS overlap_ha FROM (
                SELECT mine_a_id AS mine_id, overlap_ha FROM spatial.v_mine_overlap
                UNION ALL
                SELECT mine_b_id, overlap_ha FROM spatial.v_mine_overlap
            ) x GROUP BY mine_id
        ),
        protected_signal AS (
            SELECT mine_id, SUM(COALESCE(encroach_ha, 0)) AS encroach_ha
            FROM spatial.v_protected_conflict WHERE intersects GROUP BY mine_id
        ),
        pit_signal AS (
            SELECT mine_id, SUM(beyond_ha) AS beyond_ha
            FROM spatial.v_pit_beyond_boundary GROUP BY mine_id
        ),
        dump_signal AS (
            SELECT mine_id, SUM(outside_ha) AS dump_outside_ha
            FROM spatial.v_dump_outside_lease GROUP BY mine_id
        ),
        forest_signal AS (
            SELECT mine_id, SUM(undiverted_ha) AS undiverted_ha
            FROM spatial.v_forest_violation WHERE undiverted_ha > 0.01 GROUP BY mine_id
        ),
        strip_signal AS (
            SELECT mine_id, count(*) AS strip_events,
                   SUM(GREATEST(unexplained_output_t, 0)) AS unexplained_t
            FROM operations.v_stripping_anomaly GROUP BY mine_id
        ),
        slip_signal AS (
            SELECT mine_id, count(*) AS slip_events, MAX(price_gap_per_t) AS max_gap
            FROM revenue.v_grade_slippage GROUP BY mine_id
        ),
        change_signal AS (
            SELECT mine_id, SUM(outside_boundary_ha) AS change_outside_ha
            FROM spatial.v_change_alert GROUP BY mine_id
        ),
        vol_signal AS (
            SELECT mine_id, GREATEST(unaccounted_mcum, 0) AS unaccounted_mcum
            FROM spatial.v_volumetric_reconciliation
            WHERE ratio_surveyed_to_accounted > 1.35
        )
        SELECT m.id AS mine_id, m.mine_code, m.mine_name, d.name AS district,
               a.name AS area, m.status, m.mine_type,
               ROUND(COALESCE(o.overlap_ha, 0)::numeric, 3)        AS overlap_ha,
               ROUND(COALESCE(pr.encroach_ha, 0)::numeric, 3)      AS encroach_ha,
               ROUND(COALESCE(pt.beyond_ha, 0)::numeric, 3)        AS pit_beyond_ha,
               ROUND(COALESCE(du.dump_outside_ha, 0)::numeric, 3)  AS dump_outside_ha,
               ROUND(COALESCE(fo.undiverted_ha, 0)::numeric, 3)    AS undiverted_forest_ha,
               COALESCE(st.strip_events, 0)                        AS stripping_events,
               ROUND(COALESCE(st.unexplained_t, 0)::numeric, 0)    AS unexplained_output_t,
               COALESCE(sl.slip_events, 0)                         AS slippage_events,
               ROUND(COALESCE(vo.unaccounted_mcum, 0)::numeric, 3)  AS unaccounted_mcum,
               ROUND(COALESCE(ch.change_outside_ha, 0)::numeric, 2) AS change_outside_ha,
               ROUND((100.0 * COALESCE(pt.beyond_ha, 0)
                      / NULLIF(m.lease_area_ha, 0))::numeric, 1)   AS pit_beyond_pct,
               -- Components are capped, but the multipliers are set so that a
               -- realistic worst case lands NEAR the cap rather than blowing
               -- through it. Coal areas run to hundreds of hectares; multipliers
               -- sized for hectare-scale mineral leases saturate every term at
               -- once, and the score silently degrades into a count of how many
               -- KINDS of violation a mine has — which buries the operational
               -- findings entirely. The pit term is a PERCENTAGE of the lease,
               -- because "30 per cent beyond the boundary" is the scale-free statement
               -- and the one an officer would actually make.
               ROUND((
                     LEAST(25, 100.0 * COALESCE(pt.beyond_ha, 0)
                               / NULLIF(m.lease_area_ha, 0) * 0.8)   -- pit beyond boundary
                   + LEAST(20, COALESCE(vo.unaccounted_mcum, 0) * 2) -- void the returns miss
                   + LEAST(15, COALESCE(ch.change_outside_ha, 0) * 0.25) -- imagery change outside
                   + LEAST(20, COALESCE(st.strip_events, 0) * 7)     -- stripping collapse
                   + LEAST(20, COALESCE(fo.undiverted_ha, 0) * 0.08) -- undiverted forest
                   + LEAST(12, COALESCE(du.dump_outside_ha, 0) * 0.15) -- dump outside lease
                   + LEAST(12, COALESCE(sl.slip_events, 0) * 1.5)    -- grade slippage
                   + LEAST(6,  COALESCE(o.overlap_ha, 0) * 0.1)      -- boundary conflict
                   + LEAST(5,  COALESCE(pr.encroach_ha, 0) * 0.03)   -- protected encroachment
               )::numeric, 1) AS risk_score
        FROM mine_master.mine m
        JOIN mine_master.district d   ON d.id = m.district_id
        JOIN mine_master.area a       ON a.id = m.area_id
        LEFT JOIN overlap_signal o    ON o.mine_id = m.id
        LEFT JOIN protected_signal pr ON pr.mine_id = m.id
        LEFT JOIN pit_signal pt       ON pt.mine_id = m.id
        LEFT JOIN dump_signal du      ON du.mine_id = m.id
        LEFT JOIN forest_signal fo    ON fo.mine_id = m.id
        LEFT JOIN strip_signal st     ON st.mine_id = m.id
        LEFT JOIN slip_signal sl      ON sl.mine_id = m.id
        LEFT JOIN vol_signal vo       ON vo.mine_id = m.id
        LEFT JOIN change_signal ch    ON ch.mine_id = m.id
        WHERE COALESCE(o.overlap_ha,0) > 0 OR COALESCE(pr.encroach_ha,0) > 0
           OR COALESCE(pt.beyond_ha,0) > 0 OR COALESCE(du.dump_outside_ha,0) > 0
           OR COALESCE(fo.undiverted_ha,0) > 0 OR COALESCE(st.strip_events,0) > 0
           OR COALESCE(sl.slip_events,0) > 0 OR COALESCE(vo.unaccounted_mcum,0) > 0
           OR COALESCE(ch.change_outside_ha,0) > 0
        ORDER BY risk_score DESC
        LIMIT %s
    """, (limit,))


@app.get("/api/v1/analytics/despatch-reconciliation")
def despatch_reconciliation(min_abs_t: float = 0.0, limit: int = 50):
    """Opening stock + production - despatch should equal closing stock."""
    return fetch("""
        SELECT mine_id, mine_code, mine_name, period_start, rom_tonne,
               despatched_t, opening_stock_t, closing_stock_t, unreconciled_t
        FROM operations.v_despatch_reconciliation
        WHERE opening_stock_t IS NOT NULL AND abs(unreconciled_t) > %s
        ORDER BY abs(unreconciled_t) DESC
        LIMIT %s
    """, (min_abs_t, limit))


@app.get("/api/v1/spatial/change.geojson")
def change_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', c.id,
            'geometry', ST_AsGeoJSON(c.geom)::json,
            'properties', json_build_object(
                'detection_id', c.id, 'mine_id', c.mine_id,
                'mine_code', m.mine_code,
                'change_ha', c.change_ha,
                'outside_boundary_ha', c.outside_boundary_ha,
                'from_date', c.from_date, 'to_date', c.to_date)
        ) AS feature
        FROM spatial.change_detection c
        LEFT JOIN mine_master.mine m ON m.id = c.mine_id
    """)


@app.get("/api/v1/spatial/change-outside.geojson")
def change_outside_geojson():
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', detection_id,
            'geometry', ST_AsGeoJSON(outside_geom)::json,
            'properties', json_build_object(
                'mine_id', mine_id, 'mine_code', mine_code,
                'outside_boundary_ha', outside_boundary_ha)
        ) AS feature
        FROM spatial.v_change_alert
        WHERE NOT ST_IsEmpty(outside_geom)
    """)


@app.get("/api/v1/analytics/change-alerts")
def change_alerts(limit: int = 100):
    """
    New ground broken outside the sanctioned boundary between two dates.

    The automated form of the swipe tool: the same before/after comparison,
    made by arithmetic on reflectance rather than by eye, over every mine at
    once. Each row carries the threshold and the scene correction that produced
    it, so the finding can be reproduced or disputed rather than merely
    asserted.
    """
    return fetch("""
        SELECT detection_id, mine_id, mine_code, mine_name, district,
               from_date, to_date, interval_days, sensor, index_used,
               threshold, scene_shift, change_ha, outside_boundary_ha, pct_outside
        FROM spatial.v_change_alert
        ORDER BY outside_boundary_ha DESC
        LIMIT %s
    """, (limit,))


@app.get("/api/v1/analytics/volumetrics")
def volumetrics(min_ratio: float = 1.0, limit: int = 100):
    """
    Surveyed void against the monthly returns.

    The stripping check tests the returns against themselves; this tests them
    against the ground. A return can be written to be internally consistent,
    but it then has to agree with a survey the mine office does not produce.
    """
    return fetch("""
        SELECT mine_id, mine_code, mine_name, district, survey_date, source,
               pit_ha, mean_depth_m, surveyed_mcum, reported_ob_mcum,
               material_void_mcum, accounted_mcum, unaccounted_mcum,
               ratio_surveyed_to_accounted
        FROM spatial.v_volumetric_reconciliation
        WHERE ratio_surveyed_to_accounted >= %s
        ORDER BY ratio_surveyed_to_accounted DESC
        LIMIT %s
    """, (min_ratio, limit))


@app.get("/api/v1/analytics/expiring")
def expiring(days: int = 730):
    return fetch("""
        SELECT m.id, m.mine_code, m.mine_name, d.name AS district, m.expiry_date,
               (m.expiry_date - CURRENT_DATE) AS days_to_expiry, m.status
        FROM mine_master.mine m
        JOIN mine_master.district d ON d.id = m.district_id
        WHERE m.expiry_date BETWEEN CURRENT_DATE AND CURRENT_DATE + %s
        ORDER BY m.expiry_date
    """, (days,))


@app.get("/api/v1/analytics/clearance-expiry")
def clearance_expiry(days: int = 365):
    """Statutory clearances lapsing — the paperwork equivalent of an expiring lease."""
    return fetch("""
        SELECT dc.id, dc.mine_id, m.mine_code, m.mine_name, d.name AS district,
               dc.category, dc.valid_until,
               (dc.valid_until - CURRENT_DATE) AS days_to_expiry
        FROM documents.document dc
        JOIN mine_master.mine m     ON m.id = dc.mine_id
        JOIN mine_master.district d ON d.id = m.district_id
        WHERE dc.valid_until IS NOT NULL
          AND dc.valid_until <= CURRENT_DATE + %s
        ORDER BY dc.valid_until
        LIMIT 100
    """, (days,))


# ======================================================================
# Exploration / prospectivity
#
# The geometry happens in PostGIS; the verdict happens in prospectivity.py,
# which is the same module the preview harness calls. Splitting it that way is
# deliberate: expressing the scoring rules in SQL would make them fast and
# unreadable, and this is the one part of the platform whose reasoning has to
# survive being read aloud to someone who disagrees with it.
# ======================================================================

import prospectivity as prosp
import extraction as extr
import ogc
import volumetry as vol
import notices
import worklist
import streetview

# watch.py is the odd one out: it lives in data/ rather than api/, because it
# is a polling script with its own CLI that happens to expose two functions
# both backends call. Everything else shared sits in api/ and resolves because
# uvicorn is started with --app-dir api.
#
# So this reaches the other way, exactly as data/preview_server.py reaches up
# into api/ for the six modules above. One copy of each shared module and no
# drift, which is the whole point of the arrangement.
#
# Without this, `import watch` raises ModuleNotFoundError at import time and
# the entire API fails to start. It went unnoticed for a long while: the
# preview harness runs from data/, where watch.py is simply a sibling, so the
# only way to see it is to start the real app the way a deployment does.
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"))

import watch  # noqa: E402

# Hard constraints come off the available area. Forest does not - a Stage-II
# diversion under the Forest (Conservation) Act can be obtained, so it is
# reported as conditional rather than silently deducted.
_HARD_LAYERS = ("eco_sensitive", "water_body", "habitation")
_HABITATION_STANDOFF_M = 200

_HARD_UNION = """
        hard AS (
            SELECT ST_Union(x.geom) AS geom FROM (
                SELECT ST_Force2D(b.geom) AS geom
                  FROM g, spatial.mine_boundary b
                 WHERE b.is_current AND ST_Intersects(g.geom, ST_Force2D(b.geom))
                UNION ALL
                SELECT CASE WHEN r.layer_type = 'habitation'
                            THEN ST_Buffer(r.geom::geography, %s)::geometry
                            ELSE r.geom END
                  FROM g, spatial.reference_layer r
                 WHERE r.layer_type = ANY(%s) AND ST_Intersects(g.geom, r.geom)
            ) x
        )
"""


def _area_ha(expr):
    return (f"COALESCE(SUM(ST_Area(ST_CollectionExtract({expr}, 3)::geography)) "
            f"/ 10000.0, 0)")


def _mineral_row(mineral_id):
    """The mineral's own constants, for prospectivity.assess()."""
    if not mineral_id:
        return None
    return fetch_one("""
        SELECT name, unit, density_t_per_m3, recovery_opencast, recovery_underground,
               min_workable_m, sr_viable, sr_marginal, quality_label, quality_unit
        FROM mine_master.mineral WHERE id = %s
    """, (mineral_id,))


def _gather_facts(geom_sql: str, params: tuple, mineral_id=None):
    """
    Everything prospectivity.assess() needs, measured against one polygon.

    `geom_sql` is a SQL expression yielding the polygon in EPSG:4326.
    """
    g = f"WITH g AS (SELECT {geom_sql} AS geom)"

    gross = fetch_one(f"{g} SELECT ST_Area(g.geom::geography)/10000.0 AS ha FROM g",
                      params)["ha"]

    lease_ha = fetch_one(f"""
        {g}
        SELECT {_area_ha('ST_Intersection(g.geom, ST_Force2D(b.geom))')} AS ha
        FROM g JOIN spatial.mine_boundary b
          ON b.is_current AND ST_Intersects(g.geom, ST_Force2D(b.geom))
    """, params)["ha"]

    by_layer = fetch(f"""
        {g}
        SELECT r.layer_type,
               {_area_ha('ST_Intersection(g.geom, r.geom)')} AS ha
        FROM g JOIN spatial.reference_layer r
          ON r.layer_type IN ('forest','eco_sensitive','water_body','habitation')
         AND ST_Intersects(g.geom, r.geom)
        GROUP BY r.layer_type
    """, params)

    constraint_ha = {"lease": float(lease_ha or 0)}
    for row in by_layer:
        constraint_ha[row["layer_type"]] = float(row["ha"] or 0)

    # ST_SetSRID on the empty polygon is load-bearing. A bare
    # 'POLYGON EMPTY'::geometry has SRID 0, so on any parcel where no hard
    # constraint intersects -- which is the common case, and the case worth
    # getting right -- hard.geom is NULL, the COALESCE yields that SRID-0
    # empty, and PostGIS refuses:
    #     lwgeom_difference_prec: Operation on mixed SRID geometries (4326 != 0)
    # The whole exploration surface returned HTTP 500 until this was caught by
    # running it against a real server.
    available_ha = fetch_one(f"""
        {g},
        {_HARD_UNION}
        SELECT COALESCE(
            ST_Area(ST_CollectionExtract(
                ST_Difference(g.geom, COALESCE(hard.geom, ST_SetSRID('POLYGON EMPTY'::geometry, 4326))),
                3)::geography) / 10000.0,
            ST_Area(g.geom::geography) / 10000.0) AS ha
        FROM g LEFT JOIN hard ON true
    """, params + (_HABITATION_STANDOFF_M, list(_HARD_LAYERS)))["ha"]

    bh = fetch_one(f"""
        {g},
        inside AS (
            SELECT s.* FROM g, exploration.v_borehole_summary s
             WHERE ST_Within(s.geom, g.geom)
        ),
        nn AS (
            SELECT a.borehole_id,
                   MIN(ST_Distance(a.geom::geography, b.geom::geography)) AS d
            FROM inside a JOIN inside b ON b.borehole_id <> a.borehole_id
            GROUP BY a.borehole_id
        )
        SELECT
            (SELECT count(*) FROM inside)                               AS n_bh,
            (SELECT count(*) FROM inside WHERE net_thickness_m > 0)          AS n_coal,
            (SELECT AVG(net_thickness_m) FROM inside WHERE net_thickness_m > 0)   AS net_thickness_m,
            (SELECT AVG(first_seam_depth_m) FROM inside WHERE net_thickness_m > 0)
                                                                         AS mean_depth_m,
            (SELECT SUM(weighted_quality * net_thickness_m) / NULLIF(SUM(net_thickness_m), 0)
               FROM inside WHERE net_thickness_m > 0)                         AS wgcv,
            (SELECT AVG(d) FROM nn)                                      AS spacing_m
    """, params)

    # Available ground the drilling actually supports: a radius of influence
    # around every coal-bearing hole, clipped to the available area.
    infl_r = prosp.influence_radius_m(
        float(bh["spacing_m"]) if bh["spacing_m"] else None)
    resource_area_ha = fetch_one(f"""
        {g},
        {_HARD_UNION},
        avail AS (
            SELECT ST_CollectionExtract(ST_Difference(
                g.geom, COALESCE(hard.geom, ST_SetSRID('POLYGON EMPTY'::geometry, 4326))), 3) AS geom
            FROM g LEFT JOIN hard ON true
        ),
        infl AS (
            SELECT ST_Union(ST_Buffer(s.geom::geography, %s)::geometry) AS geom
            FROM g, exploration.v_borehole_summary s
            WHERE ST_Within(s.geom, g.geom) AND s.net_thickness_m > 0
        )
        SELECT COALESCE(ST_Area(ST_CollectionExtract(
            ST_Intersection(avail.geom, infl.geom), 3)::geography) / 10000.0, 0) AS ha
        FROM avail, infl
    """, params + (_HABITATION_STANDOFF_M, list(_HARD_LAYERS), infl_r))["ha"]

    grade = None
    if bh["wgcv"] and mineral_id:
        grade = fetch_one("""
            SELECT code, basic_price FROM mine_master.mineral_grade
            WHERE mineral_id = %s AND %s BETWEEN quality_min AND quality_max
            -- At a shared band edge the value is in the band it does not
            -- exceed (api/grades.py). Without an ORDER BY, LIMIT 1 returned
            -- whichever band the planner reached first.
            ORDER BY quality_max ASC
            LIMIT 1
        """, (mineral_id, float(bh["wgcv"])))

    return dict(
        gross_ha=float(gross or 0),
        available_ha=float(available_ha or 0),
        constraint_ha=constraint_ha,
        n_boreholes=int(bh["n_bh"] or 0),
        n_coal_boreholes=int(bh["n_coal"] or 0),
        net_thickness_m=float(bh["net_thickness_m"] or 0),
        mean_depth_m=float(bh["mean_depth_m"]) if bh["mean_depth_m"] else None,
        weighted_quality=float(bh["wgcv"]) if bh["wgcv"] else None,
        mean_spacing_m=float(bh["spacing_m"]) if bh["spacing_m"] else None,
        resource_area_ha=float(resource_area_ha or 0),
        grade_code=grade["code"] if grade else None,
        basic_price=grade["basic_price"] if grade else None,
        mineral=_mineral_row(mineral_id),
    )


def _available_geojson(geom_sql: str, params: tuple, block_id: Optional[int] = None) -> dict:
    """The part of the polygon that is actually available, as drawable geometry."""
    fc = _geojson(f"""
        WITH g AS (SELECT {geom_sql} AS geom),
        {_HARD_UNION}
        SELECT json_build_object(
            'type', 'Feature',
            'geometry', ST_AsGeoJSON(ST_CollectionExtract(
                ST_Difference(g.geom, COALESCE(hard.geom, ST_SetSRID('POLYGON EMPTY'::geometry, 4326))),
                3))::json,
            'properties', json_build_object('kind', 'available')) AS feature
        FROM g LEFT JOIN hard ON true
    """, params + (_HABITATION_STANDOFF_M, list(_HARD_LAYERS)))
    # A block's available ground says which block it belongs to, as it does
    # on the preview server; a point scan has no block and says nothing.
    if block_id is not None:
        for f in fc.get("features", []):
            f["properties"]["block_id"] = block_id
    return fc


@app.get("/api/v1/exploration/blocks.geojson")
def blocks_geojson():
    fc = _geojson("""
        SELECT json_build_object(
            'type', 'Feature', 'id', b.id,
            'geometry', ST_AsGeoJSON(b.geom)::json,
            'properties', json_build_object(
                'id', b.id, 'block_code', b.block_code, 'name', b.name,
                'source', b.source, 'delineated_on', b.delineated_on)
        ) AS feature
        FROM exploration.prospect_block b
    """)
    # The map colours every block by its verdict. This layer used to carry
    # no verdict at all on the PostGIS backend, so on the real stack every
    # block drew as "Insufficient data" grey while the preview showed Prime,
    # Viable and Marginal. The assessment is the one prospectivity() already
    # makes -- the same scorer, not a second implementation of it.
    assessed = {a["block_id"]: a for a in prospectivity()}
    for f in fc.get("features", []):
        p = f["properties"]
        a = assessed.get(p["id"], {})
        p["verdict"] = a.get("verdict")
        p["recoverable_mt"] = (a.get("resource") or {}).get("recoverable_mt")
        p["method"] = (a.get("method") or {}).get("method")
    return fc


@app.get("/api/v1/exploration/boreholes.geojson")
def boreholes_geojson(block_id: Optional[int] = None):
    where = "WHERE s.block_id = %s" if block_id else ""
    params = (block_id,) if block_id else ()
    return _geojson(f"""
        SELECT json_build_object(
            'type', 'Feature', 'id', s.borehole_id,
            'geometry', ST_AsGeoJSON(s.geom)::json,
            'properties', json_build_object(
                'id', s.borehole_id, 'bh_code', s.bh_code, 'block_id', s.block_id,
                'total_depth_m', s.total_depth_m,
                'mineralised', (s.net_thickness_m > 0),
                'net_thickness_m', ROUND(s.net_thickness_m::numeric, 2),
                'first_seam_depth_m', s.first_seam_depth_m,
                'weighted_quality', s.weighted_quality,
                'drilled_on', h.drilled_on, 'agency', h.agency)
        ) AS feature
        FROM exploration.v_borehole_summary s
        JOIN exploration.borehole h ON h.id = s.borehole_id
        {where}
    """, params)


@app.get("/api/v1/exploration/prospectivity")
def prospectivity(verdict: Optional[str] = None):
    """Every delineated block, assessed and ranked best-first."""
    blocks = fetch("""
        SELECT b.id, b.block_code, b.name, b.mineral_id, mn.name AS mineral,
               a.name AS area, d.name AS district
        FROM exploration.prospect_block b
        LEFT JOIN mine_master.mineral mn ON mn.id = b.mineral_id
        LEFT JOIN mine_master.area a     ON a.id = b.area_id
        LEFT JOIN mine_master.district d ON d.id = b.district_id
        ORDER BY b.id
    """)
    out = []
    for b in blocks:
        facts = _gather_facts(
            "(SELECT geom FROM exploration.prospect_block WHERE id = %s)", (b["id"],),
            mineral_id=b.get("mineral_id"))
        a = prosp.assess(name=b["name"], **facts)
        a.update({"block_id": b["id"], "block_code": b["block_code"],
                  "area": b["area"], "district": b["district"]})
        out.append(a)
    out.sort(key=prosp.rank_key)
    if verdict:
        out = [x for x in out if x["verdict"] == verdict]
    return out


@app.get("/api/v1/exploration/blocks/{block_id}")
def block_assess(block_id: int):
    b = fetch_one("""
        SELECT b.id, b.block_code, b.name, b.mineral_id, mn.name AS mineral,
               a.name AS area, d.name AS district
        FROM exploration.prospect_block b
        LEFT JOIN mine_master.mineral mn ON mn.id = b.mineral_id
        LEFT JOIN mine_master.area a     ON a.id = b.area_id
        LEFT JOIN mine_master.district d ON d.id = b.district_id
        WHERE b.id = %s
    """, (block_id,))
    if not b:
        raise HTTPException(404, "Prospect block not found")

    geom_sql = "(SELECT geom FROM exploration.prospect_block WHERE id = %s)"
    a = prosp.assess(name=b["name"],
                     **_gather_facts(geom_sql, (block_id,),
                                     mineral_id=b.get("mineral_id")))
    a.update({"block_id": b["id"], "block_code": b["block_code"],
              "area": b["area"], "district": b["district"]})
    a["available_geojson"] = _available_geojson(geom_sql, (block_id,), block_id=block_id)
    a["boreholes"] = fetch("""
        SELECT s.bh_code, s.total_depth_m, (s.net_thickness_m > 0) AS mineralised,
               ROUND(s.net_thickness_m::numeric, 2) AS net_thickness_m,
               s.first_seam_depth_m, s.weighted_quality, s.workable_seams AS seams
        FROM exploration.v_borehole_summary s
        WHERE s.block_id = %s ORDER BY s.bh_code
    """, (block_id,))
    return a


@app.get("/api/v1/exploration/assess")
def assess_point(
    lon: float,
    lat: float,
    radius_m: float = Query(1500, ge=200, le=8000),
):
    """
    Scan arbitrary ground: what is under here, and may it be mined?

    This is the question the rest of the platform cannot answer, because
    everything else is keyed to a mine that already exists.
    """
    geom_sql = ("ST_Buffer(ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)"
                "::geometry")
    params = (lon, lat, radius_m)
    # Which mineral is this ground prospective for? The boreholes decide,
    # weighted by net thickness: two thin intersections of one mineral should
    # not outvote one thick intersection of another. LIMIT 1 on intersecting
    # blocks picked arbitrarily whenever a scan straddled two of them.
    #
    # The preview server applies this same rule, so both backends give the
    # same answer on the same ground.
    hit = fetch_one(f"""
        SELECT b.mineral_id
        FROM exploration.borehole h
        JOIN exploration.prospect_block b ON b.id = h.block_id
        JOIN exploration.v_borehole_summary s ON s.borehole_id = h.id
        WHERE h.mineralised AND s.net_thickness_m > 0
          AND ST_Contains({geom_sql}, h.geom)
        GROUP BY b.mineral_id
        ORDER BY sum(s.net_thickness_m) DESC
        LIMIT 1
    """, params)
    # Ground with no drilling in it still gets a mineral if it is inside a
    # delineated block; only genuinely unmapped ground falls back to coal, and
    # the response says so rather than hiding it.
    if not hit:
        hit = fetch_one(f"""
            SELECT b.mineral_id FROM exploration.prospect_block b
            WHERE ST_Intersects(b.geom, {geom_sql}) LIMIT 1
        """, params)
    a = prosp.assess(name=f"Scan {lat:.4f}, {lon:.4f} r={radius_m:.0f} m",
                     **_gather_facts(geom_sql, params,
                                     mineral_id=hit["mineral_id"] if hit else None))
    a["scan"] = {"lon": lon, "lat": lat, "radius_m": radius_m}
    a["scan_geojson"] = _geojson(f"""
        SELECT json_build_object(
            'type', 'Feature',
            'geometry', ST_AsGeoJSON({geom_sql})::json,
            'properties', json_build_object('kind', 'scan')) AS feature
    """, params)
    a["available_geojson"] = _available_geojson(geom_sql, params)
    a["blocks_touched"] = fetch(f"""
        SELECT b.id AS block_id, b.block_code, b.name
        FROM exploration.prospect_block b
        WHERE ST_Intersects(b.geom, {geom_sql})
    """, params)
    return a


@app.get("/api/v1/exploration/sweep")
def sweep(
    district_id: Optional[int] = None,
    area_id: Optional[int] = None,
    cell_km: float = Query(2.0, ge=0.5, le=10.0),
):
    """
    Sweep an area on a grid rather than one point at a time.

    The point scan answers "what is here?". This answers "where should we
    look?", which is the question that precedes it. Cells are square so they
    tile without gaps or double counting.

    Cells with no drilling are skipped rather than returned empty: the map
    should show where the evidence is, not where it is absent.
    """
    where, params = ["1=1"], []
    if district_id:
        where.append("b.district_id = %s")
        params.append(district_id)
    if area_id:
        where.append("b.area_id = %s")
        params.append(area_id)

    ext = fetch_one(f"""
        SELECT ST_XMin(e) AS x1, ST_YMin(e) AS y1, ST_XMax(e) AS x2, ST_YMax(e) AS y2
        FROM (SELECT ST_Extent(b.geom)::geometry AS e
              FROM exploration.prospect_block b
              WHERE {' AND '.join(where)}) s
    """, tuple(params))
    if not ext or ext["x1"] is None:
        raise HTTPException(404, "no prospect blocks in that selection")

    pad = 0.02
    x1, y1 = ext["x1"] - pad, ext["y1"] - pad
    x2, y2 = ext["x2"] + pad, ext["y2"] + pad

    # ST_SquareGrid works in the units of the SRID, so the grid is built in a
    # metre CRS and handed back as 4326. Building it in degrees would give
    # cells that are visibly wider than they are tall this far from the equator.
    #
    # Each cell also carries its borehole count, computed here in one pass,
    # because an undrilled cell is skipped and must not cost a full assessment
    # first. This loop used to run _gather_facts -- several spatial queries --
    # for every cell and only then discard the empty ones, which is most of a
    # district. Through the portal's nginx proxy a district sweep exceeded the
    # 60-second upstream timeout and answered 504 Gateway Timeout: the button
    # could not work on a real deployment. The count uses exactly the view and
    # predicate _gather_facts counts with (v_borehole_summary, ST_Within), so a
    # cell is skipped here if and only if it would have been skipped before.
    # ORDER BY pins the cell numbering the loop below assigns.
    cells = fetch("""
        WITH grid AS (
            SELECT (g).i AS gi, (g).j AS gj, ST_Transform((g).geom, 4326) AS geom
            FROM ST_SquareGrid(
                %s,
                ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), 3857)
            ) AS g
        )
        SELECT ST_AsText(grid.geom) AS wkt,
               ST_X(ST_Centroid(grid.geom)) AS lon,
               ST_Y(ST_Centroid(grid.geom)) AS lat,
               (SELECT count(*) FROM exploration.v_borehole_summary s
                 WHERE ST_Within(s.geom, grid.geom)) AS n_bh
        FROM grid
        ORDER BY grid.gi, grid.gj
    """, (cell_km * 1000.0, x1, y1, x2, y2))

    if len(cells) > 4000:
        raise HTTPException(
            400, f"{len(cells)} cells at {cell_km} km - widen the cell or narrow the area")

    feats, ranked, counts = [], [], {}
    for i, c in enumerate(cells):
        if not c["n_bh"]:
            # Undrilled: "Insufficient data" without spending a query on it.
            counts["Insufficient data"] = counts.get("Insufficient data", 0) + 1
            continue
        geom_sql = "ST_GeomFromText(%s, 4326)"
        facts = _gather_facts(geom_sql, (c["wkt"],))
        if facts["n_coal_boreholes"] < prosp.MIN_BOREHOLES and facts["n_boreholes"] == 0:
            counts["Insufficient data"] = counts.get("Insufficient data", 0) + 1
            continue
        a = prosp.assess(name=f"Cell {i + 1}", **facts)
        counts[a["verdict"]] = counts.get(a["verdict"], 0) + 1
        props = {
            "cell": i + 1, "verdict": a["verdict"],
            "recoverable_mt": a["resource"]["recoverable_mt"],
            "net_thickness_m": a["resource"]["net_thickness_m"],
            "mean_depth_m": a["resource"]["mean_depth_m"],
            "confidence": a["resource"]["confidence"],
            "method": a["method"]["method"],
            "available_pct": a["land"]["available_pct"],
            "boreholes": a["resource"]["boreholes"],
        }
        feats.append({"wkt": c["wkt"], "props": props, "reasons": a["reasons"]})
        if a["resource"]["recoverable_mt"]:
            # lon/lat are what the portal scans when a ranked cell is
            # clicked; without them the click scanned nowhere.
            ranked.append(props | {"lon": round(float(c["lon"]), 6),
                                   "lat": round(float(c["lat"]), 6),
                                   "reasons": a["reasons"]})

    # Each cell's feature id is its cell number, as on the preview server, so
    # a client can address a cell in the layer it was ranked from.
    cells_gj = _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'id', (f.props::json ->> 'cell')::int,
            'geometry', ST_AsGeoJSON(ST_GeomFromText(f.wkt, 4326))::json,
            'properties', f.props::json) AS feature
        FROM unnest(%s::text[], %s::text[]) AS f(wkt, props)
    """, ([f["wkt"] for f in feats],
          [json.dumps(f["props"]) for f in feats])) if feats else {
        "type": "FeatureCollection", "features": []}

    ranked.sort(key=lambda r: -(r["recoverable_mt"] or 0))
    return {
        "cells": cells_gj,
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


# ======================================================================
# Document repository
#
# Extraction runs here rather than in SQL because the rules are regular
# expressions with context conditions, and expressing those in SQL would make
# them fast and unreadable. In a production deployment this is an ingestion job
# writing documents.extracted_field once per document; the endpoints below
# would then read that table instead of recomputing.
# ======================================================================

@app.get("/api/v1/documents/coverage")
def document_coverage():
    """
    How much of the repository is actually searchable.

    Reported rather than buried: a search over a repository that is 56%
    OCR'd is a search that misses things, and the number of pages nobody can
    read yet is the honest measure of that.
    """
    out = dict(fetch_one("""
        SELECT
            (SELECT count(*) FROM documents.document)                      AS documents,
            (SELECT count(*) FROM documents.document_page)                 AS pages_total,
            (SELECT count(*) FROM documents.document_page WHERE text IS NOT NULL)
                                                                            AS pages_searchable,
            (SELECT count(*) FROM documents.document_page WHERE text IS NULL)
                                                                            AS pages_awaiting_ocr,
            (SELECT count(*) FROM documents.document WHERE ocr_status = 'ocr_required')
                                                                            AS docs_awaiting_ocr,
            (SELECT count(*) FROM documents.document WHERE ocr_status = 'ocr_complete')
                                                                            AS docs_ocr_complete,
            (SELECT count(*) FROM documents.document WHERE ocr_status = 'text_layer')
                                                                            AS docs_text_layer,
            ROUND((100.0 * (SELECT count(*) FROM documents.document_page WHERE text IS NOT NULL)
                   / NULLIF((SELECT count(*) FROM documents.document_page), 0))::numeric, 1)
                                                                            AS searchable_pct
    """))
    out["by_ocr_status"] = {r["ocr_status"]: r["n"] for r in fetch(
        "SELECT ocr_status, count(*) AS n FROM documents.document GROUP BY ocr_status")}
    # Fields are extracted from page text on demand, by api/extraction.py --
    # documents.extracted_field is not populated -- so count them the way the
    # discrepancy list finds them. Counting the empty table would report zero
    # fields while the discrepancy list beside it shows figures read from them.
    pages = fetch("SELECT document_id, page_no, text FROM documents.document_page "
                  "WHERE text IS NOT NULL")
    per_doc = {}
    for pg in pages:
        n = len(extr.extract(pg["text"], pg["page_no"]))
        if n:
            per_doc[pg["document_id"]] = per_doc.get(pg["document_id"], 0) + n
    out["fields_extracted"] = sum(per_doc.values())
    out["documents_with_fields"] = len(per_doc)
    return out


@app.get("/api/v1/documents/search")
def document_search(q: str, limit: int = 50):
    """Full-text search across page text, with the unreadable remainder stated."""
    rows = fetch("""
        SELECT s.document_id, s.page_no, s.mine_id, s.mine_code, s.mine_name,
               s.category, s.ocr_status,
               ts_headline('english', s.text, plainto_tsquery('english', %s),
                           'MaxWords=32, MinWords=12, StartSel=<<, StopSel=>>') AS snippet
        FROM documents.v_page_search s
        WHERE s.tsv @@ plainto_tsquery('english', %s)
        ORDER BY ts_rank(s.tsv, plainto_tsquery('english', %s)) DESC
        LIMIT %s
    """, (q, q, q, limit))
    unread = fetch_one(
        "SELECT count(*) AS n FROM documents.document_page WHERE text IS NULL")
    return {"hits": rows, "total": len(rows), "unreadable_pages": unread["n"]}


@app.get("/api/v1/documents/discrepancies")
def document_discrepancies(limit: int = 100):
    """
    Documents whose stated figures contradict the master record.

    A mining file states the sanctioned capacity and the leased area, and so
    does the database. When they disagree one of them is wrong, and nobody
    knows it until the two are put side by side.
    """
    rows = fetch("""
        SELECT pg.document_id, pg.page_no, pg.text,
               d.category, d.mine_id,
               m.mine_code, m.mine_name, m.rated_capacity_mtpa, m.lease_area_ha,
               dt.name AS district
        FROM documents.document_page pg
        JOIN documents.document d    ON d.id = pg.document_id
        JOIN mine_master.mine m      ON m.id = d.mine_id
        JOIN mine_master.district dt ON dt.id = m.district_id
        WHERE pg.text IS NOT NULL
    """)
    out, seen = [], set()
    for r in rows:
        master = {"capacity_mtpa": float(r["rated_capacity_mtpa"]),
                  "lease_area_ha": float(r["lease_area_ha"])}
        for f in extr.extract(r["text"], r["page_no"]):
            cmp_ = extr.compare(f["field_key"], f["value_numeric"],
                                master.get(f["field_key"]))
            if not cmp_:
                continue
            key = (r["mine_id"], f["field_key"])
            if key in seen:
                continue
            seen.add(key)
            out.append({"document_id": r["document_id"], "mine_id": r["mine_id"],
                        "mine_code": r["mine_code"], "mine_name": r["mine_name"],
                        "district": r["district"], "category": r["category"],
                        "page_no": f["page_no"], "snippet": f["snippet"], **cmp_})
    out.sort(key=lambda x: -x["difference_pct"])
    return out[:limit]


@app.get("/api/v1/documents/{document_id}")
def document_detail(document_id: int):
    d = fetch_one("""
        SELECT d.id, d.mine_id, d.category, d.title, d.status, d.valid_until,
               d.page_count, d.ocr_status, d.ocr_engine,
               m.mine_code, m.mine_name, m.rated_capacity_mtpa, m.lease_area_ha
        FROM documents.document d
        JOIN mine_master.mine m ON m.id = d.mine_id
        WHERE d.id = %s
    """, (document_id,))
    if not d:
        raise HTTPException(404, "Document not found")
    pages = fetch("""
        SELECT page_no, text, ocr_confidence FROM documents.document_page
        WHERE document_id = %s ORDER BY page_no
    """, (document_id,))
    fields, discrepancies = [], []
    master = {"capacity_mtpa": float(d["rated_capacity_mtpa"]),
              "lease_area_ha": float(d["lease_area_ha"])}
    for pg in pages:
        if not pg["text"]:
            continue
        for f in extr.extract(pg["text"], pg["page_no"]):
            fields.append(f)
            cmp_ = extr.compare(f["field_key"], f["value_numeric"],
                                master.get(f["field_key"]))
            if cmp_:
                discrepancies.append({**cmp_, "page_no": f["page_no"],
                                      "snippet": f["snippet"]})
    return {"document": d, "pages": pages, "fields": fields,
            "discrepancies": discrepancies}


# ======================================================================
# Pit volumetry and expansion
#
# The void is computed by api/volumetry.py, NOT by a second implementation
# in SQL. Two implementations of the same arithmetic is exactly how the
# grade contract drifted apart earlier in this project -- each internally
# consistent, disagreeing with the other, and nothing to catch it. PostGIS
# hands over the ring coordinates; the shared module turns them into a
# volume, so this endpoint and the preview server cannot return different
# numbers for the same pit.
# ======================================================================

def _pit_rings(mine_id: int) -> list[dict]:
    """Every survey of one pit, oldest first, with its ring as coordinates."""
    return fetch("""
        SELECT id, survey_date, source, surface_rl_m, mean_depth_m, max_depth_m,
               ST_AsGeoJSON(geom)::json AS ring,
               ST_Y(ST_Centroid(ST_Force2D(geom))) AS lat0
        FROM spatial.working_pit
        WHERE mine_id = %s
        ORDER BY survey_date
    """, (mine_id,))


def _pit_surveys(mine_id: int) -> list[dict]:
    out = []
    for row in _pit_rings(mine_id):
        coords = (row["ring"] or {}).get("coordinates") or []
        if not coords:
            continue
        ring = [tuple(c) for c in coords[0]]
        if any(len(c) < 3 for c in ring):
            # Z is what the whole calculation rests on. A 2D ring here means
            # the geometry was stored without its floor levels, and a volume
            # computed from it would be silently wrong rather than absent.
            continue
        c = vol.compare(ring, float(row["surface_rl_m"] or 0.0),
                        row["mean_depth_m"], float(row["lat0"]))
        out.append({
            "survey_date": row["survey_date"], "source": row["source"],
            "plan_area_ha": c["plan_area_ha"],
            "surveyed_mcum": c["surveyed_mcum"],
            "flat_floor_mcum": c["flat_floor_mcum"],
            "difference_pct": c["difference_pct"],
            "mean_depth_m": float(row["mean_depth_m"]) if row["mean_depth_m"] else None,
            "max_depth_m": float(row["max_depth_m"]) if row["max_depth_m"] else None,
            "surface_rl_m": float(row["surface_rl_m"]) if row["surface_rl_m"] else None,
        })
    return out


def _clearance_m(mine_id: int):
    """
    Metres from the current pit edge to the sanctioned boundary.

    Zero when the pit is already outside. How far outside is answered in
    hectares by the pit-beyond analysis, and answering it again here in
    metres would only invite the two to disagree.
    """
    row = fetch_one("""
        WITH pit AS (
            SELECT ST_Force2D(geom) AS g FROM spatial.working_pit
            WHERE mine_id = %s ORDER BY survey_date DESC LIMIT 1
        ), bnd AS (
            SELECT ST_Force2D(geom) AS g FROM spatial.mine_boundary
            WHERE mine_id = %s AND is_current LIMIT 1
        )
        SELECT ST_Within(pit.g, bnd.g) AS inside,
               ST_Distance(pit.g::geography,
                           ST_Boundary(bnd.g)::geography) AS gap
        FROM pit, bnd
    """, (mine_id, mine_id))
    if not row:
        return None
    return float(row["gap"]) if row["inside"] else 0.0


def _pit_mine_ids() -> list[int]:
    return [r["mine_id"] for r in fetch(
        "SELECT DISTINCT mine_id FROM spatial.working_pit ORDER BY mine_id")]


@app.get("/api/v1/analytics/pit-volumetry")
def pit_volumetry():
    """
    The surveyed void, measured from the survey rather than assumed flat.

    Both figures are returned. The flat-floor number is what the SQL view
    still computes and what the platform reported before; a number that
    changes without the old one visible beside it is a number nobody can
    check.
    """
    meta = {r["mine_id"]: r for r in fetch("""
        SELECT m.id AS mine_id, m.mine_code, m.mine_name,
               mn.name AS mineral, d.name AS district
        FROM mine_master.mine m
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        JOIN mine_master.district d ON d.id = m.district_id
    """)}
    out = []
    for mid in _pit_mine_ids():
        sv = _pit_surveys(mid)
        if not sv:
            continue
        last, m = sv[-1], meta.get(mid, {})
        out.append({
            "mine_id": mid, "mine_code": m.get("mine_code"),
            "mine_name": m.get("mine_name"), "mineral": m.get("mineral"),
            "district": m.get("district"),
            "survey_date": str(last["survey_date"]), "source": last["source"],
            "plan_area_ha": last["plan_area_ha"],
            "surveyed_mcum": last["surveyed_mcum"],
            "flat_floor_mcum": last["flat_floor_mcum"],
            "difference_pct": last["difference_pct"],
            "mean_depth_m": last["mean_depth_m"],
            "max_depth_m": last["max_depth_m"],
            "method": "TIN prism between the surveyed floor and the recorded "
                      "pre-mining surface RL",
            "caveat": "Reference surface is a plane at the recorded surface "
                      "RL, not a pre-mining DEM.",
        })
    out.sort(key=lambda x: -abs(x["difference_pct"] or 0))
    return out


@app.get("/api/v1/analytics/pit-expansion")
def pit_expansion():
    """
    How fast each pit is growing, and when it reaches its own boundary.

    The only forward-looking number here. Every row carries its method: a
    projected date without one is a date somebody will quote without it.
    """
    meta = {r["mine_id"]: r for r in fetch("""
        SELECT m.id AS mine_id, m.mine_code, m.mine_name, m.status,
               m.lease_area_ha, mn.name AS mineral, d.name AS district
        FROM mine_master.mine m
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        JOIN mine_master.district d ON d.id = m.district_id
    """)}
    out = []
    for mid in _pit_mine_ids():
        sv = _pit_surveys(mid)
        if len(sv) < 2:
            continue
        t = vol.trajectory(sv, boundary_clearance_m=_clearance_m(mid))
        if not t:
            continue
        band, why = vol.urgency(t)
        m = meta.get(mid, {})
        out.append({
            "mine_id": mid, "mine_code": m.get("mine_code"),
            "mine_name": m.get("mine_name"), "mineral": m.get("mineral"),
            "district": m.get("district"), "status": m.get("status"),
            "lease_area_ha": float(m["lease_area_ha"]) if m.get("lease_area_ha") else None,
            "current_area_ha": sv[-1]["plan_area_ha"],
            "current_volume_mcum": sv[-1]["surveyed_mcum"],
            "urgency": band, "reason": why, **t,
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


@app.get("/api/v1/mines/{mine_id}/pit-history")
def pit_history(mine_id: int):
    m = fetch_one("SELECT id, mine_code, mine_name FROM mine_master.mine "
                  "WHERE id = %s", (mine_id,))
    if not m:
        raise HTTPException(404, "mine not found")
    sv = _pit_surveys(mine_id)
    if not sv:
        return {"mine_id": mine_id, "mine_code": m["mine_code"],
                "mine_name": m["mine_name"], "surveys": [],
                "detail": "no pit survey on record for this mine"}
    t = vol.trajectory(sv, boundary_clearance_m=_clearance_m(mine_id))
    band, why = vol.urgency(t) if t else (None, None)
    return {"mine_id": mine_id, "mine_code": m["mine_code"],
            "mine_name": m["mine_name"],
            "surveys": [{**x, "survey_date": str(x["survey_date"])} for x in sv],
            "trajectory": t, "urgency": band, "reason": why}


# ======================================================================
# OGC API - Features + STAC
#
# Documents come from api/ogc.py -- the same module the preview server and
# the static exporter use -- so a collection added to the catalogue appears
# on every backend or on none. SQL here does one job: fetch rows.
# ======================================================================

OGC_BASE = os.environ.get("OGC_BASE_URL", "/api/v1/ogc")
# The catalogue links to things OUTSIDE /ogc -- exports, map services -- so it
# needs the API root rather than the OGC subtree. Derived from OGC_BASE so a
# deployment that moves one moves both.
API_V1 = OGC_BASE[:-len("/ogc")] if OGC_BASE.endswith("/ogc") else "/api/v1"


def _col_or_404(cid: str) -> dict:
    c = ogc.BY_ID.get(cid)
    if not c:
        raise HTTPException(404, f"no such collection: {cid}")
    return c


def _where(c: dict, extra: list[str]) -> str:
    parts = ([c["sql_where"]] if c["sql_where"] else []) + extra
    return (" WHERE " + " AND ".join(parts)) if parts else ""


def _extent(c: dict):
    """Count, bbox and temporal interval for one collection."""
    tkey, skey = c.get("temporal"), c.get("temporal_start") or c.get("temporal")
    tsel = (f", min({skey}) AS t_lo, max({tkey}) AS t_hi" if tkey else "")
    row = fetch_one(f"""
        SELECT count(*) AS n,
               ST_XMin(ST_Extent({c['sql_geom']})) AS x1,
               ST_YMin(ST_Extent({c['sql_geom']})) AS y1,
               ST_XMax(ST_Extent({c['sql_geom']})) AS x2,
               ST_YMax(ST_Extent({c['sql_geom']})) AS y2{tsel}
        FROM {c['table']}{_where(c, [])}
    """)
    if not row:
        return 0, None, None
    bbox = None
    if row["x1"] is not None:
        bbox = (float(row["x1"]), float(row["y1"]),
                float(row["x2"]), float(row["y2"]))
    interval = None
    if tkey and row.get("t_lo") and row.get("t_hi"):
        interval = (ogc._iso(row["t_lo"]), ogc._iso(row["t_hi"]))
    return row["n"], bbox, interval


@app.get("/api/v1/ogc")
@app.get("/api/v1/ogc/")
def ogc_landing():
    return ogc.landing(OGC_BASE, "MineWatch OGC API - Features",
                       "Mineral monitoring reference data for Telangana, "
                       "Odisha and Andhra Pradesh. Synthetic demonstration "
                       "data throughout.")


@app.get("/api/v1/ogc/conformance")
def ogc_conformance():
    return ogc.conformance()


@app.get("/api/v1/ogc/api")
def ogc_openapi():
    # The oas30 conformance class is only honest if this actually resolves.
    return ogc.openapi(OGC_BASE, "MineWatch OGC API - Features")


@app.get("/api/v1/ogc/collections")
def ogc_collections():
    docs = []
    for c in ogc.COLLECTIONS:
        n, bbox, interval = _extent(c)
        docs.append(ogc.collection_doc(c, OGC_BASE, count=n, bbox=bbox,
                                       interval=interval))
    return ogc.collections_doc(OGC_BASE, docs)


@app.get("/api/v1/ogc/collections/{collection_id}")
def ogc_collection(collection_id: str):
    c = _col_or_404(collection_id)
    n, bbox, interval = _extent(c)
    return ogc.collection_doc(c, OGC_BASE, count=n, bbox=bbox,
                              interval=interval)


@app.get("/api/v1/ogc/collections/{collection_id}/items")
def ogc_items(collection_id: str, request: Request,
              limit: int = Query(ogc.DEFAULT_LIMIT), offset: int = Query(0)):
    c = _col_or_404(collection_id)
    limit = ogc.parse_limit(limit)
    offset = ogc.parse_offset(offset)

    conds: list[str] = []
    params: list = []
    q = dict(request.query_params)

    bbox = ogc.parse_bbox(q.get("bbox"))
    if bbox:
        conds.append(f"ST_Intersects({c['sql_geom']}, "
                     f"ST_MakeEnvelope(%s, %s, %s, %s, 4326))")
        params.extend(bbox)

    # Exact-match filters on declared properties only. Column names come from
    # the catalogue, never from the request, so the query string cannot reach
    # the SQL; values stay parameterised.
    for k in c["props"]:
        if q.get(k) not in (None, ""):
            conds.append(f"{k}::text = %s")
            params.append(str(q[k]))

    where = _where(c, conds)
    total = fetch_one(f"SELECT count(*) AS n FROM {c['table']}{where}",
                      tuple(params))["n"]

    cols = ", ".join(c["props"])
    rows = fetch(f"""
        SELECT {c['id_col']} AS __id, {cols},
               ST_AsGeoJSON({c['sql_geom']})::json AS __geom
        FROM {c['table']}{where}
        ORDER BY {c['id_col']}
        LIMIT %s OFFSET %s
    """, tuple(params) + (limit, offset))

    feats = []
    for r in rows:
        props = {k: (v.isoformat() if hasattr(v, "isoformat") else
                     (float(v) if isinstance(v, Decimal) else v))
                 for k, v in r.items() if k not in ("__id", "__geom")}
        feats.append(ogc.feature(collection_id, r["__id"], r["__geom"],
                                 props, OGC_BASE))

    keep = [f"{k}={q[k]}" for k in c["props"] if q.get(k) not in (None, "")]
    if q.get("bbox"):
        keep.append(f"bbox={q['bbox']}")
    out = ogc.item_collection(collection_id, feats, OGC_BASE, matched=total,
                              returned=len(feats), limit=limit, offset=offset,
                              query="&".join(keep))
    out["timeStamp"] = dt.datetime.now(dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    return out


@app.get("/api/v1/ogc/collections/{collection_id}/items/{feature_id}")
def ogc_item(collection_id: str, feature_id: str):
    c = _col_or_404(collection_id)
    cols = ", ".join(c["props"])
    r = fetch_one(f"""
        SELECT {c['id_col']} AS __id, {cols},
               ST_AsGeoJSON({c['sql_geom']})::json AS __geom
        FROM {c['table']}{_where(c, [f"{c['id_col']}::text = %s"])}
    """, (str(feature_id),))
    if not r:
        raise HTTPException(404, "feature not found")
    props = {k: (v.isoformat() if hasattr(v, "isoformat") else
                 (float(v) if isinstance(v, Decimal) else v))
             for k, v in r.items() if k not in ("__id", "__geom")}
    return ogc.feature(collection_id, r["__id"], r["__geom"], props, OGC_BASE)


# ---- STAC ----------------------------------------------------------------

def _stac_rows(bbox=None, datetime_=None, ids=None, limit=100, offset=0):
    conds, params = [], []
    if bbox:
        conds.append("ST_Intersects(ST_Force2D(c.geom), "
                     "ST_MakeEnvelope(%s, %s, %s, %s, 4326))")
        params.extend(bbox)
    if datetime_:
        lo, sep, hi = str(datetime_).partition("/")
        lo = lo if lo and lo != ".." else None
        if not sep:
            hi = lo
        hi = hi if hi and hi != ".." else None
        # An interval product overlaps the query window if it starts before
        # the window ends and ends after it begins. Testing only to_date
        # would miss a detection whose acquisition window straddles it.
        if lo:
            conds.append("c.to_date >= %s")
            params.append(lo[:10])
        if hi:
            conds.append("c.from_date <= %s")
            params.append(hi[:10])
    if ids:
        conds.append("c.id = ANY(%s)")
        params.append([int(i) for i in ids])
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    total = fetch_one(f"SELECT count(*) AS n FROM spatial.change_detection c{where}",
                      tuple(params))["n"]
    rows = fetch(f"""
        SELECT c.*, m.mine_code,
               ST_AsGeoJSON(ST_Force2D(c.geom))::json AS __geom,
               ST_XMin(c.geom) AS x1, ST_YMin(c.geom) AS y1,
               ST_XMax(c.geom) AS x2, ST_YMax(c.geom) AS y2
        FROM spatial.change_detection c
        JOIN mine_master.mine m ON m.id = c.mine_id{where}
        ORDER BY c.id
        LIMIT %s OFFSET %s
    """, tuple(params) + (limit, offset))
    return total, rows


def _stac_feats(rows):
    return [ogc.stac_item(r, r["__geom"],
                          (float(r["x1"]), float(r["y1"]),
                           float(r["x2"]), float(r["y2"])),
                          OGC_BASE, mine_code=r["mine_code"]) for r in rows]


def _stac_extent():
    c = ogc.BY_ID["change-detections"]
    return _extent(c)


@app.get("/api/v1/ogc/stac")
@app.get("/api/v1/ogc/stac/")
def stac_root():
    return ogc.stac_catalog(OGC_BASE, "MineWatch change-detection catalogue",
                            "Surface change products derived from paired "
                            "scenes over monitored mining leases.")


@app.get("/api/v1/ogc/stac/collections")
def stac_collections():
    n, bbox, interval = _stac_extent()
    return {"collections": [ogc.stac_collection(OGC_BASE, bbox=bbox,
                                                interval=interval, count=n)],
            "links": [ogc.link("self", f"{OGC_BASE}/stac/collections"),
                      ogc.link("root", f"{OGC_BASE}/stac")]}


@app.get("/api/v1/ogc/stac/collections/{collection_id}")
def stac_collection(collection_id: str):
    if collection_id != ogc.STAC_COLLECTION_ID:
        raise HTTPException(404, "no such STAC collection")
    n, bbox, interval = _stac_extent()
    return ogc.stac_collection(OGC_BASE, bbox=bbox, interval=interval, count=n)


@app.get("/api/v1/ogc/stac/collections/{collection_id}/items")
def stac_items(collection_id: str, bbox: Optional[str] = None,
               datetime_: Optional[str] = Query(None, alias="datetime"),
               limit: int = Query(100), offset: int = Query(0)):
    if collection_id != ogc.STAC_COLLECTION_ID:
        raise HTTPException(404, "no such STAC collection")
    limit = ogc.parse_limit(limit, 100)
    offset = ogc.parse_offset(offset)
    total, rows = _stac_rows(ogc.parse_bbox(bbox), datetime_, None, limit, offset)
    links = [ogc.link("self",
                      f"{OGC_BASE}/stac/collections/{collection_id}/items"),
             ogc.link("root", f"{OGC_BASE}/stac")]
    if offset + len(rows) < total:
        links.append(ogc.link(
            "next", f"{OGC_BASE}/stac/collections/{collection_id}/items"
                    f"?limit={limit}&offset={offset + limit}"))
    return {"type": "FeatureCollection", "stac_version": ogc.STAC_VERSION,
            "features": _stac_feats(rows), "numberMatched": total,
            "numberReturned": len(rows), "links": links}


@app.get("/api/v1/ogc/stac/collections/{collection_id}/items/{item_id}")
def stac_item(collection_id: str, item_id: str):
    if collection_id != ogc.STAC_COLLECTION_ID:
        raise HTTPException(404, "no such STAC collection")
    raw = str(item_id).replace("change-", "")
    if not raw.isdigit():
        raise HTTPException(404, "item not found")
    _t, rows = _stac_rows(ids=[raw], limit=1)
    if not rows:
        raise HTTPException(404, "item not found")
    return _stac_feats(rows)[0]


@app.get("/api/v1/ogc/stac/search")
def stac_search(bbox: Optional[str] = None,
                datetime_: Optional[str] = Query(None, alias="datetime"),
                ids: Optional[str] = None, limit: int = Query(100)):
    limit = ogc.parse_limit(limit, 100)
    id_list = None
    if ids:
        id_list = [i.strip().replace("change-", "") for i in ids.split(",")]
        id_list = [i for i in id_list if i.isdigit()]
    total, rows = _stac_rows(ogc.parse_bbox(bbox), datetime_, id_list, limit, 0)
    return {"type": "FeatureCollection", "stac_version": ogc.STAC_VERSION,
            "features": _stac_feats(rows), "numberMatched": total,
            "numberReturned": len(rows),
            "links": [ogc.link("self", f"{OGC_BASE}/stac/search")]}


# ======================================================================
# Real Sentinel-2 detections
#
# Read from the file data/detect_real.py writes rather than from the
# database: these are observations of real ground, not records about the
# synthetic leases this schema describes, and giving them a table would
# invite someone to join the two.
# ======================================================================

_REAL_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "data", "real_change.json")
_real_cache: Optional[dict] = None


def _real() -> dict:
    global _real_cache
    if _real_cache is None:
        try:
            with open(_REAL_PATH, encoding="utf-8") as fh:
                _real_cache = json.load(fh)
        except (OSError, ValueError):
            _real_cache = {"detections": [], "skipped": [], "unavailable": True}
    return _real_cache


@app.get("/api/v1/analytics/real-change")
def real_change():
    d = _real()
    return {
        "generated": d.get("generated"),
        "source": d.get("source"),
        "early_window": d.get("early_window"),
        "late_window": d.get("late_window"),
        "detections": [{k: v for k, v in r.items() if k != "geometry"}
                       for r in d.get("detections", [])],
        "skipped": d.get("skipped", []),
        "disclaimer": d.get("disclaimer"),
        "available": not d.get("unavailable", False),
    }


@app.get("/api/v1/spatial/real-change.geojson")
def real_change_layer():
    feats = []
    for r in _real().get("detections", []):
        if not r.get("geometry"):
            continue
        feats.append({
            "type": "Feature", "geometry": r["geometry"],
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
    return {"type": "FeatureCollection", "features": feats}


# ======================================================================
# Show-cause drafts
#
# The statutory mapping lives in api/notices.py, shared with the preview
# server so a ground added there appears on both or on neither.
# ======================================================================

@app.get("/api/v1/notices/grounds")
def notice_grounds():
    return {"grounds": notices.available_grounds(),
            "response_days": notices.RESPONSE_DAYS}


_RELIEF_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "data", "terrain_relief.json")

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


def _finding_for(ground: str, mine_id: int):
    """
    The finding as its own detector produced it.

    Re-deriving the number here would invite an argument about which version
    is correct, which is precisely the argument a notice must not invite.
    """
    if ground == "pit_beyond":
        # pct_beyond is what the notice states alongside the hectares; the
        # analysis endpoint already computed it and the notice did not.
        return fetch_one("SELECT *, ROUND((100.0 * beyond_ha / NULLIF(pit_ha, 0))"
                         "::numeric, 1) AS pct_beyond "
                         "FROM spatial.v_pit_beyond_boundary "
                         "WHERE mine_id = %s", (mine_id,))
    if ground == "dump_outside":
        return fetch_one("SELECT * FROM spatial.v_dump_outside_lease "
                         "WHERE mine_id = %s", (mine_id,))
    if ground == "forest_violation":
        return fetch_one("SELECT * FROM spatial.v_forest_violation "
                         "WHERE mine_id = %s AND undiverted_ha > 0.01",
                         (mine_id,))
    if ground == "volumetric":
        row = fetch_one("SELECT * FROM spatial.v_volumetric_reconciliation "
                        "WHERE mine_id = %s "
                        "AND ratio_surveyed_to_accounted > 1.3", (mine_id,))
        if row:
            d = fetch_one("SELECT d.name FROM mine_master.mine m "
                          "JOIN mine_master.district d ON d.id = m.district_id "
                          "WHERE m.id = %s", (mine_id,))
            relief, matched = _relief_for(d["name"] if d else None)
            row = dict(row)
            row["terrain_uncertainty"] = vol.terrain_uncertainty(
                row.get("mean_depth_m"), relief,
                district=matched or (d["name"] if d else None))
        return row
    if ground == "change_detection":
        return fetch_one("SELECT * FROM spatial.v_change_alert "
                         "WHERE mine_id = %s ORDER BY to_date DESC LIMIT 1",
                         (mine_id,))
    if ground == "encroachment":
        return fetch_one("SELECT * FROM spatial.v_protected_conflict "
                         "WHERE mine_id = %s LIMIT 1", (mine_id,))
    return None


@app.get("/api/v1/notices/{ground}/{mine_id}")
def notice(ground: str, mine_id: int, authority: Optional[str] = None):
    import datetime as _dt
    # Ground first: a misspelt one must not come back as "no finding on
    # record", which reads as a clean bill of health.
    if ground not in notices.GROUNDS:
        raise HTTPException(404, f"no such ground: {ground}")
    m = fetch_one("""
        SELECT m.mine_code, m.mine_name, m.lease_area_ha,
               c.name AS company, d.name AS district, st.name AS state,
               v.name AS village, mn.name AS mineral
        FROM mine_master.mine m
        JOIN mine_master.company c  ON c.id = m.company_id
        JOIN mine_master.district d ON d.id = m.district_id
        JOIN mine_master.state st   ON st.id = d.state_id
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        LEFT JOIN mine_master.village v ON v.id = m.village_id
        WHERE m.id = %s
    """, (mine_id,))
    if not m:
        raise HTTPException(404, "mine not found")
    finding = _finding_for(ground, mine_id)
    if finding is None:
        return {"detail": f"no {ground} finding on record for this mine - "
                          f"a notice cannot be drafted without one"}
    doc = notices.compose(ground, mine=dict(m), finding=dict(finding),
                          today=_dt.date.today(), authority=authority)
    if doc is None:
        raise HTTPException(404, f"no such ground: {ground}")
    doc["finding"] = dict(finding)
    return doc


# ======================================================================
# Imported boundaries
#
# Read from the file data/ingest.py writes, not from the database. These are
# claims from outside about real ground; the schema here describes a lease
# register. Giving them a table would invite somebody to join the two.
# ======================================================================

_IMPORTED_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "data", "imported_boundaries.json")
_imported_cache: Optional[dict] = None


def _imported() -> dict:
    global _imported_cache
    if _imported_cache is None:
        try:
            with open(_IMPORTED_PATH, encoding="utf-8") as fh:
                _imported_cache = json.load(fh)
        except (OSError, ValueError):
            _imported_cache = {"report": None, "boundaries": [],
                               "unavailable": True}
    return _imported_cache


@app.get("/api/v1/imported/report")
def imported_report():
    d = _imported()
    b = d.get("boundaries", [])
    by_source: dict = {}
    named = mineralled = 0
    for r in b:
        by_source[r["source"]] = by_source.get(r["source"], 0) + 1
        named += 1 if r.get("name") else 0
        mineralled += 1 if r.get("mineral") else 0
    return {"available": not d.get("unavailable", False),
            "report": d.get("report"), "count": len(b),
            "by_source": by_source, "named": named,
            "with_mineral": mineralled}


@app.get("/api/v1/spatial/imported.geojson")
def imported_layer():
    feats = []
    for r in _imported().get("boundaries", []):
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
    return {"type": "FeatureCollection", "features": feats}


# ======================================================================
# The worklist
#
# The severity model lives in api/worklist.py, shared with the preview
# server, so a band threshold changed there moves both backends or neither.
# ======================================================================

@app.get("/api/v1/worklist")
def worklist_endpoint(band: Optional[str] = None, kind: Optional[str] = None,
                      district: Optional[str] = None, limit: int = 200):
    briefs = {r["id"]: r for r in fetch("""
        SELECT m.id, m.mine_code, m.mine_name, c.name AS company,
               d.name AS district, st.name AS state, mn.name AS mineral
        FROM mine_master.mine m
        JOIN mine_master.company c  ON c.id = m.company_id
        JOIN mine_master.district d ON d.id = m.district_id
        JOIN mine_master.state st   ON st.id = d.state_id
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
    """)}

    sources = [
        ("pit_beyond",
         "SELECT * FROM spatial.v_pit_beyond_boundary"),
        ("volumetric",
         "SELECT * FROM spatial.v_volumetric_reconciliation "
         "WHERE ratio_surveyed_to_accounted > 1.3"),
        ("forest",
         "SELECT * FROM spatial.v_forest_violation WHERE undiverted_ha > 0.01"),
        ("dump_outside",
         "SELECT * FROM spatial.v_dump_outside_lease"),
        ("subsidence",
         "SELECT * FROM spatial.v_subsidence_exposure"),
        ("encroachment",
         "SELECT * FROM spatial.v_protected_conflict WHERE intersects"),
        ("change",
         "SELECT * FROM spatial.v_change_alert"),
    ]
    items = []
    for kind_name, sql in sources:
        for r in fetch(sql):
            a = worklist.assess(kind_name, dict(r),
                                mine=briefs.get(r.get("mine_id"), {}))
            if a:
                items.append(a)

    ranked = worklist.rank(items)
    if band:
        ranked = [a for a in ranked if a["band"] == band]
    if kind:
        ranked = [a for a in ranked if a["kind"] == kind]
    if district:
        ranked = [a for a in ranked if a["district"] == district]

    return {"summary": worklist.summarise(ranked),
            "items": ranked[:max(1, limit)],
            "ordering": ("band, then kind, then size within kind - "
                         "written down in api/worklist.py")}


# ======================================================================
# Real sites: observed change inside a mapped working
#
# From the file data/detect_real_sites.py writes. The only findings here
# with nothing generated in them, which is why they are kept out of the
# database entirely: this schema describes a lease register, and these are
# observations about ground it does not contain.
# ======================================================================

_REAL_SITES_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "data", "real_sites.json")
_real_sites_cache: Optional[dict] = None


def _real_sites() -> dict:
    global _real_sites_cache
    if _real_sites_cache is None:
        try:
            with open(_REAL_SITES_PATH, encoding="utf-8") as fh:
                _real_sites_cache = json.load(fh)
        except (OSError, ValueError):
            _real_sites_cache = {"findings": [], "unavailable": True}
    return _real_sites_cache


@app.get("/api/v1/real-sites")
def real_sites():
    d = _real_sites()
    rows = [{k: v for k, v in f.items() if k != "geometry"}
            for f in d.get("findings", [])]
    by_site: dict = {}
    for f in d.get("findings", []):
        by_site.setdefault(f["site_id"], set()).add(
            "radar" if "SAR" in (f.get("sensor") or "") else "optical")
    return {
        "available": not d.get("unavailable", False),
        "generated": d.get("generated"), "inputs": d.get("inputs"),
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


@app.get("/api/v1/spatial/real-sites.geojson")
def real_sites_layer():
    feats = []
    for f in _real_sites().get("findings", []):
        if not f.get("geometry"):
            continue
        feats.append({"type": "Feature", "geometry": f["geometry"],
                      "properties": {k: v for k, v in f.items()
                                     if k != "geometry"}})
    return {"type": "FeatureCollection", "features": feats}


# ======================================================================
# Archive watch
#
# Reads the same watch module and the same state file as the preview
# server. Deliberately not backed by the database: this is about what the
# satellite catalogues have published, which is not a fact about the lease
# register.
# ======================================================================

@app.get("/api/v1/watch/status")
def watch_status():
    return watch.status()


@app.get("/api/v1/watch/poll")
def watch_poll(lookback: int = 21):
    try:
        events, _ = watch.poll(lookback_days=lookback)
    except Exception as e:                                  # noqa: BLE001
        return {"detail": f"{type(e).__name__}: {e}"}
    return {"new_events": len(events),
            "usable": sum(1 for e in events if e.get("usable")),
            "events": events[:40],
            "status": watch.status()}


# ======================================================================
# Street-level 360 panoramas
#
# Field photographs pinned where they were taken, opened in an in-browser
# 360 viewer. Read from disk through api/streetview.py -- the same module
# the preview server imports -- rather than the database: pictures of
# ground, not records about a lease. The image itself is served under
# /api/v1 so the existing /api/ proxy carries it in the Docker stack too.
# ======================================================================

@app.get("/api/v1/streetview/panoramas.geojson")
def streetview_panoramas():
    return streetview.geojson()


@app.get("/api/v1/streetview/image/{name}")
def streetview_image(name: str):
    from fastapi.responses import FileResponse
    path = streetview.image_path(name)
    if not path:
        raise HTTPException(404, "no such panorama")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=3600"})


# ======================================================================
# Locally supplied imagery
#
# Drone orthophotos and purchased scenes as Cloud-Optimized GeoTIFFs. Read
# from disk rather than the database: these are pictures of ground, not
# records about a lease.
# ======================================================================

_IMAGERY_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "data", "imagery")


@app.get("/api/v1/imagery/local")
def local_imagery():
    described = {}
    try:
        with open(os.path.join(_IMAGERY_DIR, "manifest.json"),
                  encoding="utf-8") as fh:
            for r in json.load(fh)["rasters"]:
                described[r["file"]] = r
    except (OSError, ValueError, KeyError):
        pass

    rasters = []
    try:
        # A leading underscore marks working files: the raw download, and
        # the temporary name a COG is written under until it is complete.
        names = sorted(n for n in os.listdir(_IMAGERY_DIR)
                       if n.lower().endswith((".tif", ".tiff"))
                       and not n.startswith("_"))
    except OSError:
        names = []
    for n in names:
        d = described.get(n, {})
        full = os.path.join(_IMAGERY_DIR, n)
        rasters.append({
            "file": n,
            # An absolute URL in the manifest wins, so the heavy rasters can
            # live on object storage rather than on the app server. Range
            # requests work the same either way; the bucket must send CORS.
            "url": d.get("url") or f"/imagery/{n}",
            "remote": bool(d.get("url")),
            "label": d.get("label") or os.path.splitext(n)[0].replace("_", " "),
            "resolution_m": d.get("resolution_m"),
            "acquired": d.get("acquired"), "source": d.get("source"),
            "crs": d.get("crs", "EPSG:3857"),
            "bbox": d.get("bbox"),
            # CC-BY permits reuse and requires credit. This is displayed.
            "attribution": d.get("attribution"),
            "licence": d.get("licence"),
            "note": d.get("note"),
            # What the source file said before reprojection, so a reader can
            # see the Web Mercator scale correction rather than wonder why
            # two numbers disagree.
            # Whether the pixels are a lossy re-encode. Geometry is exact
            # either way; this says whether COLOUR is approximate, which
            # is provenance a reader is entitled to before relying on it.
            "compression": d.get("compression"),
            "resolution_source_m": d.get("resolution_source_m"),
            "mining_features_within_2km": d.get("mining_features_within_2km"),
            "size_mb": round(os.path.getsize(full) / 1e6, 1),
            "described": n in described,
        })
    return {"rasters": rasters, "folder": _IMAGERY_DIR,
            "note": ("Cloud-Optimized GeoTIFFs served with HTTP range requests "
                     "and drawn at native resolution. Nothing is upscaled: "
                     "these are real pixels from a real sensor or they are not "
                     "shown.")}


# ======================================================================
# Enforcement — the write side
#
# WHERE THE ACTOR COMES FROM, AND WHY IT IS NOT THE BODY. The preview server
# has no identity and has to believe whatever the request claims. This backend
# does not: `identity.session_claims()["user"]` is the validated token's
# subject, so an officer cannot open a case in someone else's name by editing
# JSON. An `actor` field in the body is IGNORED here rather than rejected --
# the same client code has to work against both backends, and the one that can
# verify simply does.
#
# The workflow rules are not restated in this file. db/05_enforcement.sql
# enforces them in triggers, so psql is held to them too, and api/cases.py
# holds the preview server to the same table. A third copy here would be a
# third thing to keep in step.
# ======================================================================

def _actor() -> str:
    who = (identity.session_claims() or {}).get("user")
    if not who:
        raise HTTPException(401, "no identified user; cannot write a case")
    return who


def _case_or_404(case_id: str) -> dict:
    row = fetch_one("SELECT * FROM enforcement.case WHERE case_id = %s",
                    (case_id,))
    if row is None:
        raise HTTPException(404, f"no case {case_id}")
    return row


@app.get("/api/v1/enforcement/cases")
def enforcement_cases(state: Optional[str] = None,
                      subject_id: Optional[str] = None,
                      assigned_to: Optional[str] = None,
                      limit: int = Query(200, ge=1, le=1000)):
    rows = fetch("""
        SELECT * FROM enforcement.v_case_summary
        -- The casts are load-bearing; see the note on enforcement_audit.
        -- Unfiltered -- which is how the portal opens this page -- all three
        -- parameters are NULL and PostgreSQL cannot type them.
        WHERE (%s::text IS NULL OR state = %s::text)
          AND (%s::text IS NULL OR subject_id = %s::text)
          AND (%s::text IS NULL OR assigned_to = %s::text)
        ORDER BY opened_at DESC
        LIMIT %s
    """, (state, state, subject_id, subject_id, assigned_to, assigned_to,
          limit))
    summary = fetch_one("""
        SELECT count(*) AS total,
               count(*) FILTER (WHERE is_open) AS open_total
        FROM enforcement.v_case_summary
    """)
    by_state = {r["state"]: r["n"] for r in fetch(
        "SELECT state, count(*) AS n FROM enforcement.case GROUP BY state")}
    return {"summary": {"total": summary["total"],
                        "open_total": summary["open_total"],
                        "by_state": by_state},
            "cases": rows,
            "actor_is_unverified": not identity.ENABLED}


@app.get("/api/v1/enforcement/transitions")
def enforcement_transitions():
    rows = fetch("SELECT from_state, to_state FROM enforcement.transition "
                 "ORDER BY from_state, to_state")
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(r["from_state"], []).append(r["to_state"])
    for terminal in ("closed", "dismissed"):
        out.setdefault(terminal, [])
    return {"transitions": out, "reason_required": list(cases.REASON_REQUIRED)}


@app.get("/api/v1/enforcement/audit")
def enforcement_audit(case_id: Optional[str] = None,
                      limit: int = Query(500, ge=1, le=5000)):
    return {"entries": fetch("""
        SELECT id, actor, action, entity, entity_id, after_value,
               occurred_at, prev_hash, row_hash
        FROM governance.audit_log
        WHERE entity = 'enforcement.case'
          -- Cast required. Unfiltered, both parameters are NULL, and
          -- PostgreSQL cannot infer a type for `$1 IS NULL` on its own --
          -- it raises "could not determine data type of parameter $1" and
          -- the route 500s for every caller who did not pass a case_id,
          -- which is the portal's default view of the audit trail.
          AND (%s::text IS NULL OR entity_id = %s::text)
        ORDER BY id DESC
        LIMIT %s
    """, (case_id, case_id, limit))}


@app.get("/api/v1/enforcement/audit/verify")
def enforcement_audit_verify():
    # governance.verify_audit_chain() is the one implementation; see the
    # note at the end of db/05_enforcement.sql.
    problems = fetch("SELECT broken_id, reason "
                     "FROM governance.verify_audit_chain()")
    head = fetch_one("SELECT row_hash FROM governance.audit_log "
                     "ORDER BY id DESC LIMIT 1")
    total = fetch_one("SELECT count(*) AS n FROM governance.audit_log")
    return {"entries": total["n"], "intact": not problems,
            "problems": problems,
            "head": (head or {}).get("row_hash") or cases.GENESIS}


@app.get("/api/v1/enforcement/cases/{case_id:path}")
def enforcement_case(case_id: str):
    case = _case_or_404(case_id)
    case["history"] = fetch("""
        SELECT from_state, to_state AS state, actor, note,
               occurred_at AS at
        FROM enforcement.case_event WHERE case_id = %s ORDER BY id
    """, (case_id,))
    case["audit"] = fetch("""
        SELECT id, actor, action, entity_id, after_value, occurred_at,
               prev_hash, row_hash
        FROM governance.audit_log
        WHERE entity = 'enforcement.case' AND entity_id = %s ORDER BY id
    """, (case_id,))
    case["actor_is_unverified"] = not identity.ENABLED
    return case


@app.post("/api/v1/enforcement/cases", status_code=201)
async def enforcement_open_case(request: Request):
    body = await request.json()
    actor = _actor()
    try:
        # Validated by the shared module so the preview server and this one
        # refuse the same inputs for the same stated reasons.
        ref = cases.validate_finding_ref(body)
        evidence = body.get("evidence")
        if not isinstance(evidence, dict) or not evidence:
            raise cases.CaseError("evidence is required: a case with no "
                                  "figures in it cannot be defended")
    except cases.CaseError as e:
        raise HTTPException(400, str(e))

    case_id = body.get("case_id") or (
        f"C-{cases.slug(ref['subject_id'])}-{dt.date.today().isoformat()}")
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            # A repeat finding on the same day is a real situation; suffix
            # rather than collide, exactly as the preview store does.
            cur.execute("""
                SELECT count(*) AS n FROM enforcement.case
                WHERE case_id = %s OR case_id LIKE %s
            """, (case_id, case_id + "-%"))
            n = cur.fetchone()["n"]
            if n:
                case_id = f"{case_id}-{n + 1}"
            try:
                cur.execute("""
                    INSERT INTO enforcement.case
                        (case_id, subject_type, subject_id, finding_kind,
                         severity, opened_by, evidence, note)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                    RETURNING *
                """, (case_id, ref["subject_type"], ref["subject_id"],
                      ref["finding_kind"], body.get("severity"), actor,
                      json.dumps(evidence), body.get("note")))
            except psycopg.errors.RaiseException as e:
                raise HTTPException(400, str(e).split("\n")[0])
            row = cur.fetchone()
        conn.commit()
    row["actor_is_unverified"] = not identity.ENABLED
    return row


@app.post("/api/v1/enforcement/cases/{case_id:path}/events")
async def enforcement_advance_case(case_id: str, request: Request):
    body = await request.json()
    actor = _actor()
    to_state = (body.get("to_state") or "").strip()
    note = body.get("note")
    if not to_state:
        raise HTTPException(400, "to_state is required")
    if to_state in cases.REASON_REQUIRED and not (note and note.strip()):
        raise HTTPException(400, f"a note is required to move a case to "
                                 f"{to_state}")
    _case_or_404(case_id)

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            try:
                # The trigger owns the rules: it writes the event row, refuses
                # an illegal transition and refuses a terminal case. Anything
                # this handler checked as well would be a second opinion that
                # can disagree.
                cur.execute("""
                    UPDATE enforcement.case
                       SET state = %s,
                           assigned_to = COALESCE(%s, assigned_to),
                           note = COALESCE(%s, note),
                           closed_at = CASE WHEN %s IN ('closed','dismissed')
                                            THEN now() ELSE closed_at END
                     WHERE case_id = %s
                 RETURNING *
                """, (to_state, body.get("assigned_to"), note, to_state,
                      case_id))
            except psycopg.errors.RaiseException as e:
                raise HTTPException(400, str(e).split("\n")[0])
            row = cur.fetchone()

            cur.execute("""
                INSERT INTO governance.audit_log
                       (actor, action, entity, entity_id, after_value)
                VALUES (%s, %s, 'enforcement.case', %s, %s::jsonb)
            """, (actor, f"case.{to_state}", case_id, json.dumps({
                "case_id": case_id,
                "subject_id": row["subject_id"],
                "finding_kind": row["finding_kind"],
                "state": row["state"],
                "assigned_to": row["assigned_to"],
                "evidence_sha256": hashlib.sha256(json.dumps(
                    row["evidence"], sort_keys=True,
                    separators=(",", ":")).encode()).hexdigest(),
            })))

            # Told, in the same transaction as the move. See _queue().
            cur.execute("SELECT id FROM mine_master.mine WHERE mine_code = %s",
                        (row["subject_id"],))
            subject_mine = cur.fetchone()
            notified = 0
            if subject_mine:
                subj, text = notify.case_assigned(
                    case_id, to_state, row["subject_id"], note, actor)
                notified = _queue(
                    cur, entity="enforcement.case", entity_id=case_id,
                    mine_id=subject_mine["id"], subject=subj, body=text,
                    actor=actor)
        conn.commit()
    row["actor_is_unverified"] = not identity.ENABLED
    # Said out loud. An officer who advances a case and is told nothing about
    # who was notified has to assume somebody was, which is the assumption
    # this whole schema exists to stop being necessary.
    row["notified"] = notified
    return row


# ======================================================================
# Document binaries and OCR
#
# `documents.document` has carried `object_key` and `ocr_status` since the
# first schema and nothing read either: the platform held metadata, page text
# and extracted fields, and not one byte of any actual PDF. An officer could
# search a mine plan and not open it.
#
# The vendor is not decided here. api/objectstore.py speaks file:// and the
# S3 API, MINEWATCH_OBJECT_STORE selects which, and DECISIONS.md's open
# question (MinIO's AGPL versus an Apache-2.0 alternative) stays open.
# ======================================================================

_STORE = None
_STORE_ERROR = None
try:
    _STORE = objectstore.from_env()
except objectstore.ObjectStoreError as _e:
    # Not fatal at import: a deployment that serves no binaries should still
    # start. It becomes an error the moment somebody asks for a file.
    _STORE_ERROR = str(_e)


@app.get("/api/v1/storage/status")
def storage_status():
    return {
        "object_store": {
            "configured": _STORE is not None,
            "backend": getattr(_STORE, "scheme", None),
            "why_not": _STORE_ERROR,
        },
        "ocr": ocr.status(),
    }


@app.get("/api/v1/documents/{document_id}/file")
def document_file(document_id: int):
    row = fetch_one("""
        SELECT id, title, object_key FROM documents.document WHERE id = %s
    """, (document_id,))
    if row is None:
        raise HTTPException(404, f"no document {document_id}")
    key = row.get("object_key")
    if not key:
        raise HTTPException(404, f"document {document_id} has no object_key: "
                                 f"this platform holds its metadata and page "
                                 f"text, and its bytes were never stored")
    if _STORE is None:
        raise HTTPException(503, f"no object store is configured: {_STORE_ERROR}")
    try:
        meta = _STORE.stat(key)
        body = _STORE.open(key)
    except objectstore.ObjectStoreError as e:
        raise HTTPException(404, str(e))

    import mimetypes as _mt
    from fastapi.responses import StreamingResponse

    def _chunks():
        with body as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                yield chunk

    ctype, _ = _mt.guess_type(key)
    return StreamingResponse(
        _chunks(), media_type=ctype or "application/octet-stream",
        headers={
            # Evidence: attach rather than render, and never cache a record
            # an officer may be shown a newer version of.
            "Content-Disposition":
                f'attachment; filename="{os.path.basename(key)}"',
            "Content-Length": str(meta["bytes"]),
            "Cache-Control": "no-store, must-revalidate",
        })


def _mine_or_404(cur, mine_code):
    """
    Resolve a mine code through the policies, not around them.

    Out of scope and nonexistent deliberately give the same answer: telling an
    officer which codes exist in districts they cannot read is itself a leak,
    and a smaller one is still one.
    """
    cur.execute("SELECT id, mine_code, mine_name FROM mine_master.mine "
                "WHERE mine_code = %s", (mine_code,))
    mine = cur.fetchone()
    if mine is None:
        raise HTTPException(404, f"no mine {mine_code!r} in your districts")
    return mine


def _file_returns(rows, entry_mode, actor):
    """
    Write a batch of monthly returns, all of them or none.

    ALL OR NONE IS THE POINT. A bulk upload of twelve months that files seven
    and reports five failures leaves the register in a state nobody chose, and
    the clerk cannot tell which months to re-file without reading the whole
    response. A register takes the filing or refuses it.
    """
    filed = []
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            for row in rows:
                where = (f" (row {row['_row']})" if row.get("_row") else "")
                try:
                    r = rtn.validate_return(row)
                except rtn.ReturnError as e:
                    raise HTTPException(400, f"{e}{where}")
                mine = _mine_or_404(cur, r["mine_code"])
                try:
                    cur.execute("""
                        INSERT INTO operations.production_period
                            (mine_id, period_start, period_end, rom_tonne,
                             ob_removed_cum, beneficiated_tonne,
                             closing_stock_t, working_days, entry_mode,
                             created_by)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING *
                    """, (mine["id"], r["period_start"], r["period_end"],
                          r["rom_tonne"], r["ob_removed_cum"],
                          r["beneficiated_tonne"], r["closing_stock_t"],
                          r["working_days"], entry_mode, actor))
                except psycopg.errors.UniqueViolation:
                    # The register already holds that month. Correcting a
                    # filed return is a revision workflow and there is not
                    # one; saying so is better than overwriting.
                    raise HTTPException(
                        409, f"a return for {r['mine_code']} beginning "
                             f"{r['period_start']} has already been filed"
                             f"{where}; this platform does not overwrite a "
                             f"filed return")
                except psycopg.errors.InsufficientPrivilege:
                    raise HTTPException(
                        403, f"{r['mine_code']} is outside your districts{where}")
                except psycopg.errors.CheckViolation as e:
                    raise HTTPException(400, str(e).split("\n")[0] + where)
                out = cur.fetchone()
                out["mine_code"] = mine["mine_code"]
                filed.append(out)

            cur.execute("""
                INSERT INTO governance.audit_log
                       (actor, action, entity, entity_id, after_value)
                VALUES (%s, 'production.file', 'operations.production_period',
                        %s, %s::jsonb)
            """, (actor, ",".join(str(f["id"]) for f in filed),
                  json.dumps({"entry_mode": entry_mode, "returns": len(filed),
                              "mines": sorted({f["mine_code"] for f in filed}),
                              "periods": sorted({str(f["period_start"])
                                                 for f in filed})})))
        conn.commit()
    return {"filed": len(filed), "entry_mode": entry_mode, "returns": filed,
            "actor_is_unverified": not identity.ENABLED}


@app.post("/api/v1/production", status_code=201)
async def production_file(request: Request):
    """
    File monthly production returns. One object, or a list of them.

    The figures land in operations.production_period, which
    v_stripping_anomaly, v_despatch_reconciliation and revenue.v_demand_basis
    all read -- so a return filed here is a royalty demand that can be raised
    and an anomaly that can be detected, rather than a number in a form.
    """
    actor = _actor()
    body = await request.json()
    rows = body if isinstance(body, list) else [body]
    if not isinstance(rows, list) or not rows or \
            not all(isinstance(r, dict) for r in rows):
        raise HTTPException(400, "send a return object, or a list of them")
    if len(rows) > rtn.MAX_ROWS:
        raise HTTPException(400, f"more than {rtn.MAX_ROWS} returns in one "
                                 f"request; split it")
    return _file_returns(rows, "form" if len(rows) == 1 else "api", actor)


@app.post("/api/v1/production/bulk", status_code=201)
async def production_bulk(file: UploadFile = File(...)):
    """
    The same filing, from the spreadsheet a department already keeps.

    CSV and .xlsx, because "export to CSV first" is a step that gets skipped
    and a column that gets mangled. Headings are matched case- and
    separator-insensitively against api/returns.py's table, and an unknown
    heading is REFUSED by name rather than ignored -- a misspelt "rom_tonnes"
    that silently files zeros is the failure this is written against.
    """
    actor = _actor()
    name = (file.filename or "").lower()
    if not name.endswith((".csv", ".xlsx")):
        raise HTTPException(400, "upload a .csv or .xlsx file")
    data = await file.read(rtn.MAX_ROWS * 2000)
    if not data:
        raise HTTPException(400, "the upload is empty")
    try:
        rows = (rtn.rows_from_csv(data) if name.endswith(".csv")
                else rtn.rows_from_xlsx(data))
    except rtn.ReturnError as e:
        raise HTTPException(400, str(e))
    return _file_returns(rows, "bulk_upload", actor)


@app.get("/api/v1/revenue/demands")
def revenue_demands(mine_code: Optional[str] = None,
                    unpaid_only: bool = False,
                    limit: int = Query(200, ge=1, le=2000)):
    """
    Raised demands, with what has been paid against each.

    THE PAYMENT ROUTE NEEDS AN ID AND NOTHING ELSE RETURNED ONE. A demand is
    identified by its id, the portal has to let an officer pick one, and
    /mines/{id} carries only the per-mine totals from revenue.v_outstanding.
    Without this, recording a payment meant knowing a number that was not on
    any screen.

    Outstanding is computed here rather than stored, because a stored balance
    is a second copy of the payment rows that can disagree with them.
    """
    return {"demands": fetch("""
        SELECT d.id, d.mine_id, m.mine_code, m.mine_name, mn.name AS mineral,
               mn.royalty_basis, d.period_start, d.period_end, d.quantity_t,
               d.basic_price, d.royalty_pct, d.royalty_amount, d.dmf_amount,
               d.nmet_amount, d.cess_amount, d.total_due, d.due_date,
               COALESCE(p.paid, 0) AS paid,
               ROUND(d.total_due - COALESCE(p.paid, 0), 2) AS outstanding,
               (d.due_date < CURRENT_DATE
                AND COALESCE(p.paid, 0) < d.total_due) AS overdue
        FROM revenue.royalty_demand d
        JOIN mine_master.mine m     ON m.id = d.mine_id
        JOIN mine_master.mineral mn ON mn.id = m.mineral_id
        LEFT JOIN (SELECT demand_id, SUM(paid_amount) AS paid
                     FROM revenue.payment GROUP BY demand_id) p
               ON p.demand_id = d.id
        WHERE (%s::text IS NULL OR m.mine_code = %s::text)
          AND (NOT %s OR COALESCE(p.paid, 0) < d.total_due)
        ORDER BY d.due_date DESC, d.id DESC
        LIMIT %s
    """, (mine_code, mine_code, unpaid_only, limit))}


@app.post("/api/v1/revenue/demands/generate", status_code=201)
async def revenue_generate_demands(request: Request):
    """
    Raise the royalty demands a mine's filed production implies.

    THE ARITHMETIC IS NOT HERE AND MUST NOT BE. revenue.v_demand_basis in
    db/01_schema.sql is the one definition of what a quarter owes -- ad
    valorem on the notified price of the declared band or a flat rate per
    unit, DMF and NMET riding on royalty, a flat per-unit cess -- and
    data/generate_seed.py fills the table from the same view. A copy of that
    CASE expression in this handler is DECISIONS.md D5 for the third time.

    Already-raised quarters are reported, not re-raised: a demand that has
    been served is a demand.
    """
    actor = _actor()
    body = await request.json()
    mine_code = str((body or {}).get("mine_code") or "").strip()
    if not mine_code:
        raise HTTPException(400, "mine_code is required")
    quarter = (body or {}).get("quarter_start")
    q_start = None
    if quarter:
        try:
            q_start = rtn.quarter_of(dt.date.fromisoformat(str(quarter)))[0]
        except ValueError:
            raise HTTPException(400, f"quarter_start {quarter!r} is not a date")

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            mine = _mine_or_404(cur, mine_code)
            cur.execute("""
                SELECT period_start FROM revenue.royalty_demand
                WHERE mine_id = %s
            """, (mine["id"],))
            already = {r["period_start"] for r in cur.fetchall()}
            notified = 0
            try:
                cur.execute("""
                    INSERT INTO revenue.royalty_demand
                        (mine_id, period_start, period_end, quantity_t,
                         grade_id, basic_price, royalty_pct, royalty_amount,
                         dmf_amount, nmet_amount, cess_amount, total_due,
                         due_date)
                    SELECT mine_id, period_start, period_end, quantity_t,
                           grade_id, basic_price, royalty_pct, royalty_amount,
                           dmf_amount, nmet_amount, cess_amount, total_due,
                           due_date
                    FROM revenue.v_demand_basis
                    WHERE mine_id = %s
                      AND (%s::date IS NULL OR period_start = %s::date)
                      AND period_start NOT IN (
                            SELECT period_start FROM revenue.royalty_demand
                             WHERE mine_id = %s)
                    ORDER BY period_start
                    RETURNING *
                """, (mine["id"], q_start, q_start, mine["id"]))
            except psycopg.errors.InsufficientPrivilege:
                raise HTTPException(
                    403, f"{mine_code} is outside your districts")
            raised = cur.fetchall()

            # A quarter whose demand was raised before all its returns were
            # filed. The UNIQUE constraint means the demand cannot be
            # re-raised and nothing re-opens it, so those tonnes are simply
            # never charged -- a revenue leak that is invisible unless
            # something looks for it. A supplementary-demand workflow is a
            # decision, not a handler; until there is one this at least
            # refuses to be quiet about it.
            cur.execute("""
                SELECT d.period_start,
                       d.quantity_t + COALESCE(sup.already_t, 0) AS demanded_t,
                       b.quantity_t AS filed_t,
                       ROUND(b.quantity_t - d.quantity_t
                             - COALESCE(sup.already_t, 0), 2) AS uncharged_t
                FROM revenue.royalty_demand d
                JOIN revenue.v_demand_basis b
                  ON b.mine_id = d.mine_id AND b.period_start = d.period_start
                LEFT JOIN (SELECT supplements_id, SUM(quantity_t) AS already_t
                             FROM revenue.royalty_demand
                            WHERE supplements_id IS NOT NULL
                            GROUP BY supplements_id) sup
                       ON sup.supplements_id = d.id
                WHERE d.mine_id = %s AND d.supplements_id IS NULL
                  AND b.quantity_t > d.quantity_t + COALESCE(sup.already_t, 0)
                ORDER BY d.period_start
            """, (mine["id"],))
            understated = cur.fetchall()

            if raised:
                cur.execute("""
                    INSERT INTO governance.audit_log
                           (actor, action, entity, entity_id, after_value)
                    VALUES (%s, 'revenue.demand.raise',
                            'revenue.royalty_demand', %s, %s::jsonb)
                """, (actor, ",".join(str(d["id"]) for d in raised),
                      json.dumps({
                          "mine_code": mine["mine_code"],
                          "quarters": [str(d["period_start"]) for d in raised],
                          "total_due": str(sum(d["total_due"] for d in raised)),
                      })))

                # One message per demand, not one per batch: a quarter is what
                # falls due, and a single "3 demands raised" note gives an
                # officer nothing to diarise.
                for d in raised:
                    subj, text = notify.demand_due(
                        mine["mine_code"], d["period_start"], d["total_due"],
                        d["due_date"], d["total_due"])
                    notified += _queue(
                        cur, entity="revenue.royalty_demand",
                        entity_id=d["id"], mine_id=mine["id"],
                        subject=subj, body=text, actor=actor)
        conn.commit()

    return {"mine_code": mine["mine_code"], "raised": len(raised),
            "demands": raised,
            "already_raised": sorted(str(p) for p in already),
            "understated": understated,
            "notified": notified,
            "actor_is_unverified": not identity.ENABLED}


def _actor_role(cur, actor):
    """
    The acting officer's role, from governance.app_user.

    FROM THE REGISTER, NOT FROM THE TOKEN. The realm issues jurisdiction
    claims -- mw_scope, mw_districts, mw_sensitive -- and deliberately not a
    role, because a role is an appointment the Department makes and revokes in
    its own records. Reading it here means an officer removed from the
    register loses the authority at the next request rather than at the next
    token refresh.
    """
    cur.execute("""
        SELECT r.name FROM governance.app_user u
        JOIN governance.app_role r ON r.id = u.role_id
        WHERE u.username = %s AND u.is_active
    """, (actor,))
    row = cur.fetchone()
    return row["name"] if row else None


@app.post("/api/v1/documents/{document_id}/decision", status_code=201)
async def document_decision(document_id: int, request: Request):
    """
    Approve, reject or return a filed document.

    THE MECHANISM IS HERE AND THE APPOINTMENT IS NOT. Which roles may decide
    is a row in documents.approver_role, and which officers hold those roles
    is the Department's register -- so neither is a constant in this file and
    neither needs a release to change. DECISIONS.md D11 left this open on the
    grounds that who approves is not an engineering question; the role existed
    in governance.app_role from the first schema, so the mechanism always was.

    THE TRANSITION IS CHECKED BY THE DATABASE, not here. documents.
    review_transition holds the legal moves and the trigger writes the review
    row and the audit entry, so psql is held to the same rules as this
    handler. Approved and rejected are terminal on purpose: changing a
    decision means filing a new version, which leaves both on the record.
    """
    actor = _actor()
    body = await request.json()
    to_status = str((body or {}).get("to_status") or "").strip()
    note = ((body or {}).get("note") or "").strip() or None
    if not to_status:
        raise HTTPException(400, "to_status is required")
    if to_status == "rejected" and not note:
        raise HTTPException(
            400, "a note is required to reject a document; the officer who "
                 "filed it has to be told what was wrong with it")

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            role = _actor_role(cur, actor)
            cur.execute("SELECT role FROM documents.approver_role")
            allowed = {r["role"] for r in cur.fetchall()}
            if role not in allowed:
                raise HTTPException(
                    403, f"{actor} is {role or 'not in the register'}, and "
                         f"deciding a document needs one of "
                         f"{', '.join(sorted(allowed))}")
            cur.execute("SELECT set_config('minewatch.actor_role', %s, false),"
                        "       set_config('minewatch.review_note', %s, false)",
                        (role, note or ""))

            cur.execute("SELECT id, status, title, version, mine_id "
                        "FROM documents.document WHERE id = %s", (document_id,))
            doc = cur.fetchone()
            if doc is None:
                raise HTTPException(
                    404, f"no document {document_id} in your districts")
            # Said here as well as in the trigger, because the trigger's
            # wording is about transitions and this one is about the request:
            # an officer who clicks approve twice should be told the document
            # is already approved, not that it cannot go there.
            if doc["status"] == to_status:
                raise HTTPException(
                    409, f"document {document_id} is already "
                         f"{to_status.replace('_', ' ')}")
            try:
                cur.execute("UPDATE documents.document SET status = %s "
                            "WHERE id = %s RETURNING *", (to_status, document_id))
            except psycopg.errors.RaiseException as e:
                raise HTTPException(400, str(e).split("\n")[0])
            except psycopg.errors.CheckViolation:
                raise HTTPException(
                    400, f"{to_status!r} is not a status a document may hold")
            except psycopg.errors.InsufficientPrivilege:
                raise HTTPException(
                    403, f"document {document_id} is outside your districts")
            row = cur.fetchone()

            subj, text = notify.document_decided(
                document_id, doc["title"], doc["status"], to_status, actor, note)
            notified = _queue(cur, entity="documents.document",
                              entity_id=document_id, mine_id=doc["mine_id"],
                              subject=subj, body=text, actor=actor)
        conn.commit()

    row["decided_by"] = actor
    row["decided_as"] = role
    row["from_status"] = doc["status"]
    row["notified"] = notified
    row["actor_is_unverified"] = not identity.ENABLED
    return row


@app.get("/api/v1/documents/{document_id}/reviews")
def document_reviews(document_id: int):
    """How a document reached the status it holds."""
    return {"document_id": document_id, "reviews": fetch("""
        SELECT id, from_status, to_status, actor, actor_role, note, decided_at
        FROM documents.document_review
        WHERE document_id = %s ORDER BY id
    """, (document_id,))}


@app.post("/api/v1/despatch", status_code=201)
async def despatch_file(request: Request):
    """
    A consignment leaving a mine.

    Despatch is what v_despatch_reconciliation measures production against:
    closing stock should equal opening stock plus production minus despatch,
    and the gap is the finding. Until now the production half could be filed
    and this half could not, so the reconciliation ran over figures only the
    seed could supply.
    """
    actor = _actor()
    body = await request.json()
    rows = body if isinstance(body, list) else [body]
    if not rows or not all(isinstance(r, dict) for r in rows):
        raise HTTPException(400, "send a despatch object, or a list of them")
    if len(rows) > rtn.MAX_ROWS:
        raise HTTPException(400, f"more than {rtn.MAX_ROWS} consignments in "
                                 f"one request; split it")

    filed = []
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            for raw in rows:
                try:
                    d = rtn.validate_despatch(raw)
                except rtn.ReturnError as e:
                    raise HTTPException(400, str(e))
                mine = _mine_or_404(cur, d["mine_code"])
                try:
                    cur.execute("""
                        INSERT INTO operations.despatch
                            (mine_id, despatch_date, quantity_t, grade_id,
                             mode, destination, consumer_type, permit_no)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
                    """, (mine["id"], d["despatch_date"], d["quantity_t"],
                          d["grade_id"], d["mode"], d["destination"],
                          d["consumer_type"], d["permit_no"]))
                except psycopg.errors.ForeignKeyViolation:
                    raise HTTPException(
                        400, f"grade_id {d['grade_id']} is not a grade band "
                             f"this platform holds")
                except psycopg.errors.InsufficientPrivilege:
                    raise HTTPException(
                        403, f"{d['mine_code']} is outside your districts")
                out = cur.fetchone()
                out["mine_code"] = mine["mine_code"]
                filed.append(out)

            cur.execute("""
                INSERT INTO governance.audit_log
                       (actor, action, entity, entity_id, after_value)
                VALUES (%s, 'despatch.file', 'operations.despatch', %s,
                        %s::jsonb)
            """, (actor, ",".join(str(f["id"]) for f in filed),
                  json.dumps({"consignments": len(filed),
                              "tonnes": str(sum(f["quantity_t"] for f in filed)),
                              "mines": sorted({f["mine_code"] for f in filed})})))
        conn.commit()
    return {"filed": len(filed), "despatches": filed,
            "actor_is_unverified": not identity.ENABLED}


@app.post("/api/v1/revenue/demands/supplement", status_code=201)
async def revenue_supplement_demands(request: Request):
    """
    Charge the tonnage that arrived after a quarter was demanded.

    WHAT THIS CLOSES. /revenue/demands/generate has reported `understated`
    quarters since it was written -- production filed after the demand was
    raised, which revenue.royalty_demand's UNIQUE constraint made impossible
    to charge. Reporting a revenue leak is better than hiding one and worse
    than fixing it. On the seeded register one mine showed 119,000 tonnes
    filed after its demand and never charged.

    THE ARITHMETIC IS THE SAME ONE, on the difference. The supplement is
    computed from revenue.v_demand_basis exactly as the original was, then
    scaled to the uncharged tonnage -- so a supplement cannot be charged at a
    rate the original was not, and DECISIONS.md D5 does not happen again in a
    fourth place.

    IT DOES NOT DECIDE WHETHER TO RAISE ONE. That is D12 and it is the
    Department's: a supplementary demand restarts a clock and may need a
    hearing. This raises the ones it is told to raise, for the mine and
    quarters named, and refuses to invent the list itself.
    """
    actor = _actor()
    body = await request.json()
    mine_code = str((body or {}).get("mine_code") or "").strip()
    if not mine_code:
        raise HTTPException(400, "mine_code is required")
    quarters = (body or {}).get("quarters")
    if not isinstance(quarters, list) or not quarters:
        raise HTTPException(
            400, "quarters is required: a list of quarter start dates to "
                 "supplement. GET the understated list from "
                 "/revenue/demands/generate rather than guessing.")
    try:
        wanted = [dt.date.fromisoformat(str(q)) for q in quarters]
    except ValueError as e:
        raise HTTPException(400, f"quarters must be YYYY-MM-DD dates: {e}")

    raised, skipped = [], []
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            mine = _mine_or_404(cur, mine_code)
            for q in wanted:
                # ALREADY-SUPPLEMENTED TONNAGE IS SUBTRACTED. Comparing the
                # filed quantity against the ORIGINAL demand alone made this
                # route raise the same supplement every time it was called:
                # the first run charged 119,000 t, the second charged the same
                # 119,000 t again, and an operator would have been billed
                # twice for one quarter's production. What is uncharged is
                # what has been filed minus everything demanded for that
                # quarter, original and supplements together.
                cur.execute("""
                    SELECT d.id, d.quantity_t AS demanded_t,
                           b.quantity_t AS filed_t,
                           COALESCE(sup.already_t, 0) AS supplemented_t,
                           b.quantity_t - d.quantity_t
                                        - COALESCE(sup.already_t, 0)
                                                     AS uncharged_t,
                           b.grade_id, b.basic_price, b.royalty_pct,
                           b.period_end, b.due_date,
                           b.royalty_amount, b.dmf_amount, b.nmet_amount,
                           b.cess_amount, b.total_due
                    FROM revenue.royalty_demand d
                    JOIN revenue.v_demand_basis b
                      ON b.mine_id = d.mine_id
                     AND b.period_start = d.period_start
                    LEFT JOIN (SELECT supplements_id,
                                      SUM(quantity_t) AS already_t
                                 FROM revenue.royalty_demand
                                WHERE supplements_id IS NOT NULL
                                GROUP BY supplements_id) sup
                           ON sup.supplements_id = d.id
                    WHERE d.mine_id = %s AND d.period_start = %s
                      AND d.supplements_id IS NULL
                """, (mine["id"], q))
                base = cur.fetchone()
                if base is None:
                    skipped.append({"period_start": str(q),
                                    "why": "no original demand for that quarter"})
                    continue
                if base["uncharged_t"] <= 0:
                    skipped.append({"period_start": str(q),
                                    "why": "nothing is uncharged for that "
                                           "quarter"})
                    continue
                # Scale the basis by the share of the quarter's tonnage that
                # was never charged. Recomputing from scratch would double
                # count; charging a flat rate would use arithmetic the
                # original did not.
                share = (Decimal(str(base["uncharged_t"]))
                         / Decimal(str(base["filed_t"])))

                def part(key):
                    return (Decimal(str(base[key])) * share).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP)

                cur.execute("""
                    INSERT INTO revenue.royalty_demand
                        (mine_id, period_start, period_end, quantity_t,
                         grade_id, basic_price, royalty_pct, royalty_amount,
                         dmf_amount, nmet_amount, cess_amount, total_due,
                         due_date, supplements_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s)
                    RETURNING *
                """, (mine["id"], q, base["period_end"],
                      round(base["uncharged_t"], 2), base["grade_id"],
                      base["basic_price"], base["royalty_pct"],
                      part("royalty_amount"), part("dmf_amount"),
                      part("nmet_amount"), part("cess_amount"),
                      part("total_due"), base["due_date"], base["id"]))
                row = cur.fetchone()
                row["supplements"] = base["id"]
                row["uncharged_t"] = round(base["uncharged_t"], 2)
                raised.append(row)

            if raised:
                cur.execute("""
                    INSERT INTO governance.audit_log
                           (actor, action, entity, entity_id, after_value)
                    VALUES (%s, 'revenue.demand.supplement',
                            'revenue.royalty_demand', %s, %s::jsonb)
                """, (actor, ",".join(str(d["id"]) for d in raised),
                      json.dumps({
                          "mine_code": mine["mine_code"],
                          "quarters": [str(d["period_start"]) for d in raised],
                          "uncharged_t": str(sum(d["uncharged_t"]
                                                 for d in raised)),
                          "total_due": str(sum(d["total_due"]
                                               for d in raised))})))
        conn.commit()

    return {"mine_code": mine["mine_code"], "raised": len(raised),
            "demands": raised, "skipped": skipped,
            "actor_is_unverified": not identity.ENABLED}


@app.post("/api/v1/revenue/payments", status_code=201)
async def revenue_record_payment(request: Request):
    """
    Record a payment against a raised demand. Recording, not taking: this
    platform never touches money, and the treasury reference is the evidence.
    """
    actor = _actor()
    try:
        pay = rtn.validate_payment(await request.json())
    except rtn.ReturnError as e:
        raise HTTPException(400, str(e))

    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            cur.execute("""
                SELECT d.id, d.mine_id, d.total_due, d.due_date, m.mine_code,
                       COALESCE((SELECT SUM(paid_amount) FROM revenue.payment p
                                  WHERE p.demand_id = d.id), 0) AS paid
                FROM revenue.royalty_demand d
                JOIN mine_master.mine m ON m.id = d.mine_id
                WHERE d.id = %s
            """, (pay["demand_id"],))
            demand = cur.fetchone()
            if demand is None:
                raise HTTPException(
                    404, f"no demand {pay['demand_id']} in your districts")
            try:
                cur.execute("""
                    INSERT INTO revenue.payment
                        (demand_id, paid_amount, paid_on, txn_ref)
                    VALUES (%s, %s, %s, %s) RETURNING *
                """, (pay["demand_id"], pay["paid_amount"], pay["paid_on"],
                      pay["txn_ref"]))
            except psycopg.errors.InsufficientPrivilege:
                raise HTTPException(
                    403, f"demand {pay['demand_id']} is outside your districts")
            row = cur.fetchone()

            cur.execute("""
                INSERT INTO governance.audit_log
                       (actor, action, entity, entity_id, after_value)
                VALUES (%s, 'revenue.payment.record', 'revenue.payment', %s,
                        %s::jsonb)
            """, (actor, str(row["id"]), json.dumps({
                "demand_id": pay["demand_id"],
                "mine_code": demand["mine_code"],
                "paid_amount": str(pay["paid_amount"]),
                "paid_on": str(pay["paid_on"]),
                "txn_ref": pay["txn_ref"]})))
        conn.commit()

    outstanding = float(demand["total_due"]) - float(demand["paid"]) \
        - pay["paid_amount"]
    row["mine_code"] = demand["mine_code"]
    row["total_due"] = demand["total_due"]
    row["outstanding_after"] = round(outstanding, 2)
    # Said plainly rather than left for the caller to work out, because
    # "settled" and "short by eleven rupees" look identical in a 201.
    row["settles_the_demand"] = outstanding <= 0
    row["actor_is_unverified"] = not identity.ENABLED
    return row


@app.get("/api/v1/documents")
def documents_list(status: Optional[str] = None,
                   mine_code: Optional[str] = None,
                   category: Optional[str] = None,
                   limit: int = Query(200, ge=1, le=2000)):
    """
    The register, filtered. What an approval queue is built on.

    THERE WAS NO WAY TO LIST DOCUMENTS BY STATUS. /documents/search looks
    inside page text, /documents/coverage counts per mine, and
    /documents/{id} needs an id you already have -- so "what is waiting for me
    to approve" could not be asked. A decision route nobody can find the work
    for is a decision route nobody uses.

    `awaiting` is counted across the whole register in scope, not just the
    page returned, because a queue that says "12" when it means "12 on this
    page" is how a backlog gets missed.
    """
    rows = fetch("""
        SELECT d.id, d.mine_id, m.mine_code, m.mine_name, di.name AS district,
               d.category, d.title, d.version, d.status, d.valid_until,
               d.page_count, d.ocr_status, d.uploaded_by, d.uploaded_at,
               (d.object_key IS NOT NULL) AS has_file,
               (SELECT count(*) FROM documents.document_review r
                 WHERE r.document_id = d.id) AS decisions
        FROM documents.document d
        JOIN mine_master.mine m     ON m.id = d.mine_id
        JOIN mine_master.district di ON di.id = m.district_id
        WHERE (%s::text IS NULL OR d.status = %s::text)
          AND (%s::text IS NULL OR m.mine_code = %s::text)
          AND (%s::text IS NULL OR d.category = %s::text)
        ORDER BY d.uploaded_at DESC, d.id DESC
        LIMIT %s
    """, (status, status, mine_code, mine_code, category, category, limit))
    by_status = {r["status"]: r["n"] for r in fetch(
        "SELECT status, count(*) AS n FROM documents.document GROUP BY status")}
    return {"documents": rows, "by_status": by_status,
            "awaiting": by_status.get("pending_approval", 0)}


@app.post("/api/v1/documents", status_code=201)
async def document_upload(file: UploadFile = File(...),
                          mine_code: str = Form(...),
                          category: str = Form(...),
                          title: str = Form(...),
                          valid_until: Optional[str] = Form(None)):
    """
    File a document against a mine.

    THE ORDER OF OPERATIONS IS THE DESIGN. The rows go in first, inside a
    transaction, and the bytes are written last, before the commit. Put the
    bytes first and a failed INSERT -- an officer uploading into a district
    they cannot read, say -- leaves an object nobody can reach and nothing
    refers to, and api/objectstore.py has no delete to tidy it with, on
    purpose: an evidence store that can remove objects is an evidence store
    that can be made to. This way the only lost race is a store write that
    succeeds and a commit that then fails, which leaves an orphan object and
    no false record, rather than a record pointing at nothing.

    WHAT THE DATABASE DECIDES, NOT THIS HANDLER. The mine lookup goes through
    the same policies as every other read, so a mine outside the caller's
    districts is simply not found -- and db/06_document_intake.sql's INSERT
    policy refuses the write as well, so the handler could be wrong about the
    lookup and the row still would not land.
    """
    actor = _actor()
    if _STORE is None:
        raise HTTPException(503, f"no object store is configured: {_STORE_ERROR}")

    category = (category or "").strip()
    title = (title or "").strip()
    if not category or not title:
        raise HTTPException(400, "category and title are both required")
    if len(category) > 120 or len(title) > 300:
        raise HTTPException(400, "category or title is implausibly long")

    valid = None
    if valid_until:
        try:
            valid = dt.date.fromisoformat(valid_until.strip())
        except ValueError:
            raise HTTPException(400, f"valid_until {valid_until!r} is not a "
                                     f"date in YYYY-MM-DD form")

    try:
        ext, media = intake.validate(file.filename, None)
    except intake.IntakeError as e:
        raise HTTPException(400, str(e))

    # Streamed to disk with a running cap rather than read into memory: the
    # limit has to stop a 2 GB upload before it is in RAM, not after.
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    size = 0
    try:
        try:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > intake.MAX_BYTES:
                    raise HTTPException(
                        413, f"the upload exceeds the "
                             f"{intake.MAX_BYTES}-byte limit")
                tmp.write(chunk)
        finally:
            tmp.close()
        if size == 0:
            raise HTTPException(400, "the upload is empty")

        try:
            read = intake.read(tmp.name, ext)
        except intake.IntakeError as e:
            raise HTTPException(400, str(e))

        with db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                            (actor,))
                mine = _mine_or_404(cur, mine_code)

                cur.execute("""
                    SELECT COALESCE(max(version), 0) + 1 AS next
                    FROM documents.document
                    WHERE mine_id = %s AND category = %s AND title = %s
                """, (mine["id"], category, title))
                version = cur.fetchone()["next"]

                # The id is reserved before the key is built because the key
                # names it, and nothing may ever rewrite object_key.
                cur.execute("SELECT nextval('documents.document_id_seq') AS id")
                doc_id = cur.fetchone()["id"]
                try:
                    key = objectstore.key_for(mine_code=mine["mine_code"],
                                              document_id=doc_id,
                                              version=version,
                                              filename=file.filename)
                except objectstore.KeyError_ as e:
                    raise HTTPException(400, str(e))

                try:
                    cur.execute("""
                        INSERT INTO documents.document
                            (id, mine_id, category, title, object_key, version,
                             status, valid_until, page_count, ocr_status,
                             ocr_engine, uploaded_by)
                        VALUES (%s, %s, %s, %s, %s, %s, 'pending_approval',
                                %s, %s, %s, %s, %s)
                        RETURNING *
                    """, (doc_id, mine["id"], category, title, key, version,
                          valid, read["page_count"], read["ocr_status"],
                          read["ocr_engine"], actor))
                except psycopg.errors.InsufficientPrivilege:
                    # The INSERT policy, not the lookup. Reached only if the
                    # two ever disagree, which is why it is not an assertion.
                    raise HTTPException(
                        403, f"mine {mine_code!r} is outside your districts")
                row = cur.fetchone()

                for pg in read["pages"]:
                    cur.execute("""
                        INSERT INTO documents.document_page
                            (document_id, page_no, text, ocr_confidence)
                        VALUES (%s, %s, %s, %s)
                    """, (doc_id, pg["page_no"], pg["text"],
                          pg["ocr_confidence"]))

                cur.execute("""
                    INSERT INTO governance.audit_log
                           (actor, action, entity, entity_id, after_value)
                    VALUES (%s, 'document.file', 'documents.document', %s,
                            %s::jsonb)
                """, (actor, str(doc_id), json.dumps({
                    "document_id": doc_id, "mine_code": mine["mine_code"],
                    "category": category, "title": title, "version": version,
                    "object_key": key, "bytes": size,
                    "sha256": objectstore.sha256_of(tmp.name),
                    "ocr_status": read["ocr_status"]})))

            # Last, and still inside the transaction.
            try:
                stored = _STORE.put(key, tmp.name)
            except objectstore.ObjectStoreError as e:
                conn.rollback()
                raise HTTPException(502, f"the document was not stored: {e}")
            conn.commit()
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    row["bytes"] = stored["bytes"]
    row["sha256"] = stored["sha256"]
    row["media_type"] = media
    row["pages_stored"] = read["page_count"]
    # Why it is not searchable, when it is not. An officer who uploads a scan
    # and is told nothing will assume the search covers it.
    row["note"] = read["note"]
    row["actor_is_unverified"] = not identity.ENABLED
    return row


@app.get("/api/v1/enforcement/review-queue")
def enforcement_review_queue(state: Optional[str] = None,
                             limit: int = Query(100, ge=1, le=1000)):
    """
    What data/monitor.py found and nobody has looked at yet.

    The queue is a file the watcher writes, not a table: it is one
    deployment's backlog, rebuilt by re-running the monitor, and putting it in
    PostGIS would make it look like a record when it is a worklist. A case --
    which IS a record -- is opened from an entry here and lands in
    enforcement.case.
    """
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        "data", "review_queue.json")
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {
            "entries": [], "runs": [], "ran": False,
            "note": ("data/review_queue.json does not exist yet. Run "
                     "`python data/monitor.py --register <register>`. An "
                     "empty queue after a run means no lease crossed the "
                     "alert threshold; no run at all means nothing has "
                     "looked."),
        }
    entries = doc.get("entries") or []
    if state:
        entries = [e for e in entries if e.get("state") == state]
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


def _calibration_doc(filename, how):
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        "data", filename)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {"measured": False,
                "note": (f"data/{filename} does not exist. Run `{how}`. Until "
                         f"then the detector's discriminating power on this "
                         f"ground is unmeasured, which is not the same as "
                         f"good.")}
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


@app.get("/api/v1/detector/calibration")
def detector_calibration():
    """
    How well each detector separates mining from everything else.

    The measurement lives in data/calibration*.json because it is produced by
    running real scenes, not by querying the database. Served so the figure
    that qualifies every satellite finding is reachable from the same place
    the findings are.

    BOTH SENSORS, BECAUSE THEY DISAGREE ABOUT WHICH GROUND IS READABLE, and
    that disagreement is the useful part. Optical cannot interpret Ib Valley
    -- nothing on its mapped workings changed across the window -- and radar
    separates there at 5.2x. Neither can interpret Ramagundam, because the
    irrigated Godavari valley saturates both controls. Reporting a single
    headline figure would hide which of those is which.
    """
    optical = _calibration_doc("calibration.json", "python data/calibrate.py")
    sar = _calibration_doc("calibration_sar.json",
                           "python data/calibrate.py --sar")
    doc_path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            "data", "calibration.json")
    try:
        with open(doc_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return {**optical, "sensors": {"optical": optical, "sar": sar}}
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
        # The optical figures stay at the top level so every existing client
        # keeps working; the radar ones arrive beside them rather than
        # replacing anything.
        "sensors": {"optical": optical, "sar": sar},
    }


# ======================================================================
# Export
#
# WHY THE REGISTRY CALLS THE HANDLERS. Each entry below is the function that
# already serves that dataset over HTTP, so an export cannot drift from what
# the portal shows: there is no second query, no second filter and no second
# idea of which rows are in scope. The handlers go through db(), so an export
# is scoped to the officer asking for it exactly as the screen is.
# ======================================================================

SPATIAL_EXPORTS = {
    # bbox is explicit. Calling a FastAPI handler directly does not unwrap its
    # defaults, so an omitted Query(None, ...) parameter arrives as the Query
    # OBJECT and the handler fails on it -- "'Query' object has no attribute
    # 'split'". Every parameter a registry entry does not want is passed as
    # None rather than left to a default that is only a default over HTTP.
    "mines":       (lambda: mines_geojson(bbox=None),
                    "mine boundaries, current version"),
    "pits":        (pits_geojson,            "worked pit outlines"),
    "dumps":       (dumps_geojson,           "overburden dumps"),
    "subsidence":  (subsidence_geojson,      "subsidence zones (needs clearance)"),
    "change":      (change_geojson,          "detected change polygons"),
    "imported":    (imported_layer,          "boundaries imported from OSM"),
    "real-sites":  (real_sites_layer,        "real monitored sites"),
}

TABULAR_EXPORTS = {
    "demands":        (lambda: revenue_demands(limit=2000)["demands"],
                       "royalty demands with what has been paid"),
    "grade-slippage": (lambda: grade_slippage(limit=2000),
                       "declared grade below third-party analysis"),
    "watchlist":      (lambda: risk_watchlist(limit=2000),
                       "mines ranked by risk"),
    "cases":          (lambda: enforcement_cases(limit=1000)["cases"],
                       "enforcement cases and their state"),
}


def _queue(cur, *, entity, entity_id, mine_id, subject, body, actor,
           channel="email"):
    """
    One row per officer who should be told, written inside the caller's
    transaction.

    IN THE SAME TRANSACTION AS THE THING IT IS ABOUT, deliberately. A case
    that advanced and a notification that did not get queued is the silent
    half of the problem this platform exists for; rolling both back together
    means an officer never believes somebody was told when nobody was.

    Nothing is SENT here. Delivery is POST /api/v1/notifications/dispatch, so
    advancing a case never waits on somebody else's mail server.
    """
    if mine_id is None:
        return 0
    cur.execute("""
        SELECT username, email, phone FROM governance.v_notify_recipients
        WHERE mine_id = %s
    """, (mine_id,))
    people = cur.fetchall()
    for who in people:
        to = who["email"] if channel == "email" else who["phone"]
        cur.execute("""
            INSERT INTO governance.notification
                (channel, recipient, entity, entity_id, mine_id, subject,
                 body, queued_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (channel, to or "", entity, str(entity_id), mine_id, subject,
              body, actor))
    return len(people)


@app.get("/api/v1/notifications/status")
def notifications_status():
    return notify.status()


@app.get("/api/v1/notifications")
def notifications_list(state: Optional[str] = None,
                       entity: Optional[str] = None,
                       limit: int = Query(200, ge=1, le=2000)):
    """
    What this platform has told whom. Scoped like everything else: a message
    about another district's mine is not readable here, because its body
    quotes the finding.
    """
    rows = fetch("""
        SELECT n.id, n.channel, n.recipient, n.entity, n.entity_id, n.mine_id,
               m.mine_code, n.subject, n.state, n.backend, n.queued_at,
               n.queued_by, n.attempted_at, n.detail
        FROM governance.notification n
        LEFT JOIN mine_master.mine m ON m.id = n.mine_id
        WHERE (%s::text IS NULL OR n.state = %s::text)
          AND (%s::text IS NULL OR n.entity = %s::text)
        ORDER BY n.id DESC
        LIMIT %s
    """, (state, state, entity, entity, limit))
    by_state = {r["state"]: r["n"] for r in fetch(
        "SELECT state, count(*) AS n FROM governance.notification "
        "GROUP BY state")}
    return {"notifications": rows, "by_state": by_state,
            "delivery": notify.status()}


@app.post("/api/v1/notifications/dispatch")
def notifications_dispatch(limit: int = Query(50, ge=1, le=500)):
    """
    Attempt every queued message, and record what happened to each.

    THIS IS NOT A RETRY LOOP. One attempt per call; a message that failed
    stays failed with the reason on the row, and re-queuing is a decision
    somebody makes after reading why. A platform that retried silently would
    turn a wrong address into a thousand log lines and no information.
    """
    actor = _actor()
    attempted = {"sent": 0, "failed": 0, "unsendable": 0}
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('minewatch.actor', %s, false)",
                        (actor,))
            cur.execute("""
                SELECT id, channel, recipient, subject, body
                FROM governance.notification
                WHERE state = 'queued' ORDER BY id LIMIT %s
            """, (limit,))
            for n in cur.fetchall():
                state, backend, detail = notify.deliver(
                    n["recipient"], n["subject"], n["body"], n["channel"])
                attempted[state] = attempted.get(state, 0) + 1
                cur.execute("""
                    UPDATE governance.notification
                       SET state = %s, backend = %s, attempted_at = now(),
                           detail = %s
                     WHERE id = %s
                """, (state, backend, detail, n["id"]))
        conn.commit()
    return {"attempted": sum(attempted.values()), **attempted,
            "delivery": notify.status()}

# The layers geoserver/init-geoserver.sh publishes. Named here because the
# catalogue has to describe them and this service does not talk to GeoServer;
# data/check_api_parity.py already asserts that every layer that script
# publishes is a table in spatial, so the two cannot silently diverge.
WMS_LAYERS = ("mine_boundary", "reference_layer", "working_pit", "ob_dump",
              "subsidence_zone", "ore_seam", "forest_diversion",
              "dgps_survey")


def _export_entries():
    """(name, about, formats) for every exportable dataset, from the registry."""
    tabular = [f for f in xp.FORMATS
               if f not in xp.SPATIAL_ONLY and f != "geojson"]
    return ([(n, a, list(xp.FORMATS)) for n, (_f, a) in sorted(SPATIAL_EXPORTS.items())]
            + [(n, a, tabular) for n, (_f, a) in sorted(TABULAR_EXPORTS.items())])


def _records():
    return ogc.records(API_V1, exports=_export_entries(),
                       wms_layers=WMS_LAYERS)


@app.get("/api/v1/ogc/records")
def records_landing():
    """
    The catalogue. OGC API - Records, which is what OGC published to replace
    CSW -- the standard an evaluator usually means by "no catalogue", and one
    GeoServer serves only with an extension this image does not carry.

    What it answers is the question nobody could ask: WHAT DOES THIS PLATFORM
    PUBLISH? Ten feature collections, a STAC collection, eleven export
    datasets and eight map layers were each reachable only by knowing their
    own endpoint.
    """
    return ogc.records_landing(API_V1)


@app.get("/api/v1/ogc/records/conformance")
def records_conformance():
    return {"conformsTo": ogc.RECORDS_CONFORMANCE}


@app.get("/api/v1/ogc/records/collections")
def records_collections():
    return {"collections": [ogc.records_catalogue(API_V1, len(_records()))],
            "links": [{"rel": "self", "type": "application/json",
                       "href": f"{API_V1}/ogc/records/collections"}]}


@app.get("/api/v1/ogc/records/collections/{catalogue_id}")
def records_collection(catalogue_id: str):
    if catalogue_id != ogc.CATALOGUE_ID:
        raise HTTPException(404, f"no catalogue {catalogue_id!r}; this "
                                 f"platform offers {ogc.CATALOGUE_ID!r}")
    return ogc.records_catalogue(API_V1, len(_records()))


@app.get("/api/v1/ogc/records/collections/{catalogue_id}/items")
def records_items(catalogue_id: str,
                  q: Optional[str] = None,
                  type_: Optional[str] = Query(None, alias="type"),
                  limit: int = Query(ogc.DEFAULT_LIMIT, ge=1, le=ogc.MAX_LIMIT),
                  offset: int = Query(0, ge=0)):
    """
    The records themselves.

    `q` is a plain substring over title, description and keywords rather than
    a full-text index. The catalogue has tens of records, not millions, and a
    ranked index over thirty rows would be machinery pretending to be
    capability.
    """
    if catalogue_id != ogc.CATALOGUE_ID:
        raise HTTPException(404, f"no catalogue {catalogue_id!r}")
    rows = _records()
    if type_:
        rows = [r for r in rows if r["properties"]["type"] == type_]
    if q:
        needle = q.lower()
        rows = [r for r in rows
                if needle in (r["properties"]["title"] or "").lower()
                or needle in (r["properties"]["description"] or "").lower()
                or any(needle in k.lower() for k in r["properties"]["keywords"])]
    page = rows[offset:offset + limit]
    return {
        "type": "FeatureCollection",
        "features": page,
        "numberMatched": len(rows),
        "numberReturned": len(page),
        "links": [{"rel": "self", "type": "application/geo+json",
                   "href": f"{API_V1}/ogc/records/collections/"
                           f"{catalogue_id}/items"}],
    }


@app.get("/api/v1/ogc/records/collections/{catalogue_id}/items/{record_id}")
def records_item(catalogue_id: str, record_id: str):
    if catalogue_id != ogc.CATALOGUE_ID:
        raise HTTPException(404, f"no catalogue {catalogue_id!r}")
    row = next((r for r in _records() if r["id"] == record_id), None)
    if row is None:
        raise HTTPException(404, f"no record {record_id!r} in the catalogue")
    return row


@app.get("/api/v1/export/datasets")
def export_datasets():
    """What can be exported, in which formats, and what each one is."""
    return {
        "formats": list(xp.FORMATS),
        "spatial_only": list(xp.SPATIAL_ONLY),
        "datasets": (
            [{"name": n, "kind": "spatial", "about": a,
              "formats": list(xp.FORMATS)}
             for n, (_f, a) in sorted(SPATIAL_EXPORTS.items())]
            + [{"name": n, "kind": "tabular", "about": a,
                "formats": [f for f in xp.FORMATS
                            if f not in xp.SPATIAL_ONLY and f != "geojson"]}
               for n, (_f, a) in sorted(TABULAR_EXPORTS.items())]),
        "note": ("Shapefile is not offered. It is still what most Indian "
                 "government GIS exchanges use, so this is a real gap: it "
                 "needs a binary writer and a DBF sidecar with a "
                 "10-character field-name limit, and GeoPackage is the format "
                 "OGC published to replace it."),
    }


@app.get("/api/v1/export/{dataset}.{fmt}")
def export_dataset(dataset: str, fmt: str):
    from fastapi.responses import Response

    fmt = fmt.lower()
    if fmt not in xp.FORMATS:
        raise HTTPException(400, f"{fmt!r} is not a format this platform "
                                 f"writes; try {', '.join(xp.FORMATS)}")
    spatial = dataset in SPATIAL_EXPORTS
    if not spatial and dataset not in TABULAR_EXPORTS:
        raise HTTPException(
            404, f"{dataset!r} is not an exportable dataset; "
                 f"GET /api/v1/export/datasets lists them")
    if not spatial and fmt in xp.SPATIAL_ONLY:
        raise HTTPException(
            400, f"{dataset} has no geometry, so it cannot be written as "
                 f"{fmt}. Try csv or xlsx.")

    produce = (SPATIAL_EXPORTS if spatial else TABULAR_EXPORTS)[dataset][0]
    data = produce()

    try:
        if fmt == "geojson":
            if not spatial:
                raise HTTPException(400, f"{dataset} has no geometry")
            body = json.dumps(data, default=str).encode()
        elif fmt == "kml":
            body = xp.to_kml(data, name=f"MineWatch — {dataset}")
        elif fmt == "gpkg":
            body = xp.to_gpkg(data, table=dataset.replace("-", "_"))
        else:
            rows = xp.flatten(data) if spatial else data
            body = (xp.to_csv(rows) if fmt == "csv"
                    else xp.to_xlsx(rows, sheet=dataset))
    except xp.ExportError as e:
        raise HTTPException(400, str(e))

    stamp = dt.date.today().isoformat()
    return Response(
        content=body, media_type=xp.MEDIA[fmt],
        headers={
            "Content-Disposition":
                f'attachment; filename="minewatch-{dataset}-{stamp}.{fmt}"',
            # An export is a snapshot of a register that changes. Caching one
            # is how two officers compare figures from different days and
            # conclude the platform disagrees with itself.
            "Cache-Control": "no-store",
        })
