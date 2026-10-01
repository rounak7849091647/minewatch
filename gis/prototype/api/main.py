"""
DMG Telangana Web-GIS — Prototype API

FastAPI over PostGIS. Serves the demo endpoints for the TEC session:
lease search, GeoJSON layers, spatial analysis (buffer / overlap / proximity),
consolidated lease view, dashboard aggregates, and anomaly detection.

NOTE ON STACK: the bid names Java 21 + Spring Boot 3.x for delivery (§3.2).
This prototype uses FastAPI because §15.3 scopes the demonstration stack to
"PostgreSQL/PostGIS, GeoServer, OpenLayers and a React front end" — the API
language is not part of what the Committee is shown, and Python buys us two
weeks. The AI/ML inference service is Python in the delivery architecture
anyway, so none of this code is throwaway. Flag this consciously; do not let
it drift into the delivery baseline by accident.
"""

import os
from contextlib import contextmanager
from typing import Optional

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

DSN = os.environ.get(
    "DATABASE_URL",
    "postgresql://dmg:dmg@localhost:5432/dmg_gis",
)

app = FastAPI(
    title="DMG Telangana Web-GIS — Prototype API",
    version="0.1.0",
    description="Prototype API for the TEC technical demonstration. Synthetic data.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # prototype only — locked down in delivery
    allow_methods=["*"],
    allow_headers=["*"],
)


@contextmanager
def db():
    with psycopg.connect(DSN, row_factory=dict_row) as conn:
        yield conn


def fetch(sql: str, params: tuple = ()) -> list[dict]:
    with db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()


def fetch_one(sql: str, params: tuple = ()) -> Optional[dict]:
    rows = fetch(sql, params)
    return rows[0] if rows else None


# ======================================================================
# Health
# ======================================================================

@app.get("/api/v1/health")
def health():
    row = fetch_one("SELECT count(*) AS leases FROM lease_master.lease")
    return {"status": "ok", "leases": row["leases"]}


# ======================================================================
# Lease master
# ======================================================================

@app.get("/api/v1/leases")
def list_leases(
    q: Optional[str] = None,
    district_id: Optional[int] = None,
    mineral_id: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = Query(100, le=1000),
    offset: int = 0,
):
    where, params = ["1=1"], []
    if q:
        where.append("(l.mine_name ILIKE %s OR l.lease_no ILIKE %s OR l.system_id ILIKE %s "
                     "OR h.name ILIKE %s)")
        params += [f"%{q}%"] * 4
    if district_id:
        where.append("l.district_id = %s")
        params.append(district_id)
    if mineral_id:
        where.append("l.mineral_id = %s")
        params.append(mineral_id)
    if status:
        where.append("l.status = %s")
        params.append(status)

    params += [limit, offset]
    return fetch(f"""
        SELECT l.id, l.system_id, l.lease_no, l.mine_name, l.status, l.mine_type,
               l.area_ha, l.approved_capacity, l.grant_date, l.expiry_date,
               m.name AS mineral, m.unit, d.name AS district, h.name AS leaseholder,
               (l.expiry_date - CURRENT_DATE) AS days_to_expiry
        FROM lease_master.lease l
        JOIN lease_master.mineral m     ON m.id = l.mineral_id
        JOIN lease_master.district d    ON d.id = l.district_id
        JOIN lease_master.leaseholder h ON h.id = l.leaseholder_id
        WHERE {' AND '.join(where)}
        ORDER BY l.id
        LIMIT %s OFFSET %s
    """, tuple(params))


@app.get("/api/v1/leases/suggest")
def suggest(q: str, limit: int = 10):
    """Auto-suggest for the map search box (Module 1)."""
    return fetch("""
        SELECT l.id, l.lease_no, l.mine_name, d.name AS district,
               similarity(l.mine_name, %s) AS score
        FROM lease_master.lease l
        JOIN lease_master.district d ON d.id = l.district_id
        WHERE l.mine_name ILIKE %s OR l.lease_no ILIKE %s
        ORDER BY score DESC NULLS LAST, l.mine_name
        LIMIT %s
    """, (q, f"%{q}%", f"%{q}%", limit))


@app.get("/api/v1/leases/{lease_id}")
def lease_detail(lease_id: int):
    """
    Consolidated lease view (Module 1): spatial + operational + financial +
    compliance + documents in one payload. This is the side-panel the demo
    opens on any map click.
    """
    lease = fetch_one("""
        SELECT l.*, m.name AS mineral, m.unit, m.royalty_rate, m.category AS mineral_category,
               d.name AS district, md.name AS mandal, v.name AS village,
               h.name AS leaseholder, h.phone, h.email,
               (l.expiry_date - CURRENT_DATE) AS days_to_expiry
        FROM lease_master.lease l
        JOIN lease_master.mineral m     ON m.id = l.mineral_id
        JOIN lease_master.district d    ON d.id = l.district_id
        LEFT JOIN lease_master.mandal md ON md.id = l.mandal_id
        LEFT JOIN lease_master.village v ON v.id = l.village_id
        JOIN lease_master.leaseholder h ON h.id = l.leaseholder_id
        WHERE l.id = %s
    """, (lease_id,))
    if not lease:
        raise HTTPException(404, "Lease not found")

    production = fetch("""
        SELECT period_start, period_end, quantity, unit, entry_mode
        FROM operations.production_period
        WHERE lease_id = %s ORDER BY period_start
    """, (lease_id,))

    revenue = fetch_one("""
        SELECT total_demanded, total_paid, outstanding, oldest_unpaid_due
        FROM revenue.v_outstanding WHERE lease_id = %s
    """, (lease_id,)) or {"total_demanded": 0, "total_paid": 0, "outstanding": 0,
                          "oldest_unpaid_due": None}

    boundaries = fetch("""
        SELECT id, version, is_current, source, survey_date, accuracy_m, quality,
               valid_from, valid_to,
               ROUND((ST_Area(geom::geography) / 10000)::numeric, 2) AS computed_ha
        FROM spatial.lease_boundary WHERE lease_id = %s ORDER BY version
    """, (lease_id,))

    conflicts = fetch("""
        SELECT lease_b_id AS other_lease_id, lease_b_no AS other_lease_no,
               mine_b AS other_mine, overlap_ha
        FROM spatial.v_lease_overlap WHERE lease_a_id = %s
        UNION ALL
        SELECT lease_a_id, lease_a_no, mine_a, overlap_ha
        FROM spatial.v_lease_overlap WHERE lease_b_id = %s
    """, (lease_id, lease_id))

    protected = fetch("""
        SELECT layer_type, reference_name, intersects, distance_m, encroach_ha
        FROM spatial.v_protected_conflict
        WHERE lease_id = %s ORDER BY intersects DESC, distance_m
    """, (lease_id,))

    docs = fetch("""
        SELECT id, category, title, version, status, uploaded_at
        FROM documents.document WHERE lease_id = %s ORDER BY category
    """, (lease_id,))

    penalties = fetch("""
        SELECT reason, amount, levied_on, paid
        FROM revenue.penalty WHERE lease_id = %s ORDER BY levied_on DESC
    """, (lease_id,))

    return {
        "lease": lease,
        "production": production,
        "revenue": revenue,
        "boundaries": boundaries,
        "conflicts": conflicts,
        "protected_proximity": protected,
        "documents": docs,
        "penalties": penalties,
    }


# ======================================================================
# Spatial — GeoJSON layers
# ======================================================================

def _geojson(sql: str, params: tuple = ()) -> dict:
    row = fetch_one(f"""
        SELECT json_build_object(
            'type', 'FeatureCollection',
            'features', COALESCE(json_agg(f.feature), '[]'::json)
        ) AS fc
        FROM ({sql}) f
    """, params)
    return row["fc"]


@app.get("/api/v1/spatial/leases.geojson")
def leases_geojson(
    district_id: Optional[int] = None,
    status: Optional[str] = None,
    bbox: Optional[str] = Query(None, description="minLon,minLat,maxLon,maxLat"),
):
    where, params = ["b.is_current"], []
    if district_id:
        where.append("l.district_id = %s")
        params.append(district_id)
    if status:
        where.append("l.status = %s")
        params.append(status)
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
            'id', l.id,
            'geometry', ST_AsGeoJSON(ST_Force2D(b.geom))::json,
            'properties', json_build_object(
                'id', l.id, 'lease_no', l.lease_no, 'mine_name', l.mine_name,
                'status', l.status, 'mineral', m.name, 'district', d.name,
                'area_ha', l.area_ha, 'mine_type', l.mine_type,
                'days_to_expiry', (l.expiry_date - CURRENT_DATE)
            )
        ) AS feature
        FROM spatial.lease_boundary b
        JOIN lease_master.lease l    ON l.id = b.lease_id
        JOIN lease_master.mineral m  ON m.id = l.mineral_id
        JOIN lease_master.district d ON d.id = l.district_id
        WHERE {' AND '.join(where)}
    """, tuple(params))


@app.get("/api/v1/spatial/reference/{layer_type}.geojson")
def reference_geojson(layer_type: str):
    valid = {"forest", "eco_sensitive", "water_body", "admin", "highway"}
    if layer_type not in valid:
        raise HTTPException(400, f"layer_type must be one of {sorted(valid)}")
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'id', r.id,
            'geometry', ST_AsGeoJSON(r.geom)::json,
            'properties', json_build_object(
                'id', r.id, 'name', r.name, 'layer_type', r.layer_type,
                'is_sensitive', r.is_sensitive, 'source', r.source
            )
        ) AS feature
        FROM spatial.reference_layer r WHERE r.layer_type = %s
    """, (layer_type,))


@app.get("/api/v1/spatial/boundary-versions/{lease_id}.geojson")
def boundary_versions_geojson(lease_id: int):
    """Version history overlay — supports the 'compare and rollback' demo."""
    return _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'id', b.id,
            'geometry', ST_AsGeoJSON(ST_Force2D(b.geom))::json,
            'properties', json_build_object(
                'version', b.version, 'is_current', b.is_current,
                'source', b.source, 'survey_date', b.survey_date,
                'accuracy_m', b.accuracy_m, 'quality', b.quality,
                'valid_from', b.valid_from, 'valid_to', b.valid_to
            )
        ) AS feature
        FROM spatial.lease_boundary b WHERE b.lease_id = %s ORDER BY b.version
    """, (lease_id,))


# ======================================================================
# Spatial analysis
# ======================================================================

@app.get("/api/v1/spatial/analysis/buffer")
def buffer_analysis(lease_id: int, distance_m: float = Query(500, ge=1, le=20000)):
    """Buffer a lease boundary and report everything caught inside it."""
    buf = _geojson("""
        SELECT json_build_object(
            'type', 'Feature',
            'geometry', ST_AsGeoJSON(
                ST_Buffer(ST_Force2D(b.geom)::geography, %s)::geometry
            )::json,
            'properties', json_build_object('lease_id', b.lease_id, 'distance_m', %s)
        ) AS feature
        FROM spatial.lease_boundary b WHERE b.lease_id = %s AND b.is_current
    """, (distance_m, distance_m, lease_id))

    caught_leases = fetch("""
        SELECT l2.id, l2.lease_no, l2.mine_name, l2.status,
               ROUND(ST_Distance(b1.geom::geography, b2.geom::geography)::numeric, 1) AS distance_m
        FROM spatial.lease_boundary b1
        JOIN spatial.lease_boundary b2
          ON b2.lease_id <> b1.lease_id AND b2.is_current
         AND ST_DWithin(b1.geom::geography, b2.geom::geography, %s)
        JOIN lease_master.lease l2 ON l2.id = b2.lease_id
        WHERE b1.lease_id = %s AND b1.is_current
        ORDER BY distance_m
    """, (distance_m, lease_id))

    caught_refs = fetch("""
        SELECT r.id, r.name, r.layer_type, r.is_sensitive,
               ROUND(ST_Distance(b.geom::geography, r.geom::geography)::numeric, 1) AS distance_m,
               ST_Intersects(b.geom, r.geom) AS intersects
        FROM spatial.lease_boundary b
        JOIN spatial.reference_layer r
          ON ST_DWithin(b.geom::geography, r.geom::geography, %s)
        WHERE b.lease_id = %s AND b.is_current
        ORDER BY distance_m
    """, (distance_m, lease_id))

    return {"buffer": buf, "leases_within": caught_leases, "reference_within": caught_refs}


@app.get("/api/v1/spatial/analysis/overlap")
def overlap_analysis(min_ha: float = 0.0):
    """Lease-on-lease boundary conflicts, largest first."""
    return fetch("""
        SELECT lease_a_id, lease_b_id, lease_a_no, lease_b_no, mine_a, mine_b, overlap_ha
        FROM spatial.v_lease_overlap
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
                'lease_a_id', lease_a_id, 'lease_b_id', lease_b_id,
                'lease_a_no', lease_a_no, 'lease_b_no', lease_b_no,
                'overlap_ha', overlap_ha
            )
        ) AS feature
        FROM spatial.v_lease_overlap
        WHERE GeometryType(overlap_geom) IN ('POLYGON','MULTIPOLYGON')
    """)


@app.get("/api/v1/spatial/analysis/proximity")
def proximity_analysis(only_encroaching: bool = False):
    """Proximity / encroachment against forest, eco-sensitive and water layers."""
    clause = "WHERE intersects" if only_encroaching else ""
    return fetch(f"""
        SELECT lease_id, lease_no, mine_name, layer_type, reference_name,
               intersects, distance_m, encroach_ha
        FROM spatial.v_protected_conflict
        {clause}
        ORDER BY intersects DESC, encroach_ha DESC NULLS LAST, distance_m
        LIMIT 200
    """)


# ======================================================================
# Dashboards / MIS
# ======================================================================

@app.get("/api/v1/mis/summary")
def mis_summary():
    totals = fetch_one("""
        SELECT
            (SELECT count(*) FROM lease_master.lease)                         AS total_leases,
            (SELECT count(*) FROM lease_master.lease WHERE status='Active')   AS active_leases,
            (SELECT ROUND(SUM(area_ha)::numeric, 2) FROM lease_master.lease)  AS total_area_ha,
            (SELECT count(*) FROM lease_master.lease
              WHERE expiry_date BETWEEN CURRENT_DATE AND CURRENT_DATE + 180)  AS expiring_180d,
            (SELECT count(*) FROM spatial.v_lease_overlap)                    AS overlap_conflicts,
            (SELECT count(*) FROM spatial.v_protected_conflict WHERE intersects)
                                                                              AS protected_encroachments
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
               count(l.id) AS leases,
               count(l.id) FILTER (WHERE l.status = 'Active') AS active,
               ROUND(SUM(l.area_ha)::numeric, 2) AS area_ha,
               ROUND(COALESCE(SUM(o.outstanding), 0)::numeric, 2) AS outstanding
        FROM lease_master.district d
        LEFT JOIN lease_master.lease l ON l.district_id = d.id
        LEFT JOIN revenue.v_outstanding o ON o.lease_id = l.id
        GROUP BY d.id, d.name ORDER BY leases DESC
    """)
    by_mineral = fetch("""
        SELECT m.name AS mineral, m.category, count(l.id) AS leases,
               ROUND(SUM(l.area_ha)::numeric, 2) AS area_ha
        FROM lease_master.mineral m
        LEFT JOIN lease_master.lease l ON l.mineral_id = m.id
        GROUP BY m.name, m.category ORDER BY leases DESC
    """)
    by_status = fetch("""
        SELECT status, count(*) AS leases FROM lease_master.lease
        GROUP BY status ORDER BY leases DESC
    """)
    production_trend = fetch("""
        SELECT period_start AS month, ROUND(SUM(quantity)::numeric, 0) AS quantity
        FROM operations.production_period
        GROUP BY period_start ORDER BY period_start
    """)
    return {
        "totals": totals,
        "revenue": revenue,
        "by_district": by_district,
        "by_mineral": by_mineral,
        "by_status": by_status,
        "production_trend": production_trend,
    }


# ======================================================================
# Analytics — anomaly detection
# ======================================================================

@app.get("/api/v1/analytics/anomalies")
def anomalies(threshold: float = Query(3.5, ge=1.0), limit: int = 50):
    """
    Robust (MAD-based) z-score anomaly detection on monthly production.

    Deliberately NOT a black box. Every flag returns the observed quantity, the
    lease's own median, the deviation multiple, and utilisation against approved
    capacity — because §6.3 promises "explanation of deviation vs history and
    capacity", and because an officer has to be able to justify acting on it.

    The delivery implementation adds STL seasonal decomposition and an
    IsolationForest ensemble (see AI_ML_STACK.md §1); the explanation contract
    stays exactly the same.
    """
    return fetch("""
        WITH stats AS (
            SELECT lease_id,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY quantity) AS median_qty,
                   percentile_cont(0.5) WITHIN GROUP (
                       ORDER BY abs(quantity - (
                           SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p2.quantity)
                           FROM operations.production_period p2
                           WHERE p2.lease_id = p.lease_id))
                   ) AS mad
            FROM operations.production_period p
            GROUP BY lease_id
            HAVING count(*) >= 6
        )
        SELECT p.lease_id, l.lease_no, l.mine_name, d.name AS district,
               m.name AS mineral, p.period_start, p.quantity,
               ROUND(s.median_qty::numeric, 2) AS median_qty,
               ROUND((0.6745 * (p.quantity - s.median_qty)
                      / NULLIF(s.mad, 0))::numeric, 2)              AS robust_z,
               ROUND((p.quantity / NULLIF(s.median_qty, 0))::numeric, 2) AS times_median,
               l.approved_capacity,
               ROUND((100.0 * p.quantity
                      / NULLIF(l.approved_capacity / 12.0, 0))::numeric, 1)
                                                                    AS pct_of_monthly_capacity
        FROM operations.production_period p
        JOIN stats s                 ON s.lease_id = p.lease_id
        JOIN lease_master.lease l    ON l.id = p.lease_id
        JOIN lease_master.mineral m  ON m.id = l.mineral_id
        JOIN lease_master.district d ON d.id = l.district_id
        WHERE s.mad > 0
          AND abs(0.6745 * (p.quantity - s.median_qty) / s.mad) >= %s
        ORDER BY abs(0.6745 * (p.quantity - s.median_qty) / s.mad) DESC
        LIMIT %s
    """, (threshold, limit))


@app.get("/api/v1/analytics/risk-watchlist")
def risk_watchlist(limit: int = 25):
    """
    Unauthorized-mining risk: fuses the SPATIAL signal (boundary overlap,
    protected-area encroachment) with the OPERATIONAL signal (production
    anomalies) — exactly the fusion described in §6.3.

    Weights are deliberately visible and tunable rather than learned, so the
    Department can adjust them and every score decomposes into its inputs.
    """
    return fetch("""
        WITH prod_stats AS (
            SELECT lease_id,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY quantity) AS median_qty,
                   max(quantity) AS max_qty
            FROM operations.production_period GROUP BY lease_id
        ),
        op_signal AS (
            SELECT ps.lease_id,
                   LEAST(100, GREATEST(0,
                       (ps.max_qty / NULLIF(ps.median_qty, 0) - 1) * 25)) AS op_score
            FROM prod_stats ps
        ),
        overlap_signal AS (
            SELECT lease_id, SUM(overlap_ha) AS overlap_ha FROM (
                SELECT lease_a_id AS lease_id, overlap_ha FROM spatial.v_lease_overlap
                UNION ALL
                SELECT lease_b_id, overlap_ha FROM spatial.v_lease_overlap
            ) x GROUP BY lease_id
        ),
        protected_signal AS (
            SELECT lease_id, SUM(COALESCE(encroach_ha, 0)) AS encroach_ha
            FROM spatial.v_protected_conflict WHERE intersects GROUP BY lease_id
        )
        SELECT l.id AS lease_id, l.lease_no, l.mine_name, d.name AS district, l.status,
               ROUND(COALESCE(o.overlap_ha, 0)::numeric, 3)   AS overlap_ha,
               ROUND(COALESCE(pr.encroach_ha, 0)::numeric, 3) AS encroach_ha,
               ROUND(COALESCE(op.op_score, 0)::numeric, 1)    AS production_signal,
               ROUND((
                     LEAST(40, COALESCE(o.overlap_ha, 0) * 8)      -- boundary conflict
                   + LEAST(35, COALESCE(pr.encroach_ha, 0) * 7)    -- protected encroachment
                   + LEAST(25, COALESCE(op.op_score, 0) * 0.25)    -- operational anomaly
               )::numeric, 1) AS risk_score
        FROM lease_master.lease l
        JOIN lease_master.district d ON d.id = l.district_id
        LEFT JOIN overlap_signal o    ON o.lease_id = l.id
        LEFT JOIN protected_signal pr ON pr.lease_id = l.id
        LEFT JOIN op_signal op        ON op.lease_id = l.id
        WHERE COALESCE(o.overlap_ha,0) > 0
           OR COALESCE(pr.encroach_ha,0) > 0
           OR COALESCE(op.op_score,0) > 40
        ORDER BY risk_score DESC
        LIMIT %s
    """, (limit,))


@app.get("/api/v1/analytics/expiring")
def expiring(days: int = 365):
    return fetch("""
        SELECT l.id, l.lease_no, l.mine_name, d.name AS district, l.expiry_date,
               (l.expiry_date - CURRENT_DATE) AS days_to_expiry, l.status
        FROM lease_master.lease l
        JOIN lease_master.district d ON d.id = l.district_id
        WHERE l.expiry_date BETWEEN CURRENT_DATE AND CURRENT_DATE + %s
        ORDER BY l.expiry_date
    """, (days,))


# ======================================================================
# Reference data
# ======================================================================

@app.get("/api/v1/ref/districts")
def districts():
    return fetch("SELECT id, name, code FROM lease_master.district ORDER BY name")


@app.get("/api/v1/ref/minerals")
def minerals():
    return fetch("SELECT id, name, category, unit, royalty_rate "
                 "FROM lease_master.mineral ORDER BY name")


@app.get("/api/v1/ref/roles")
def roles():
    return fetch("""
        SELECT u.id, u.username, u.full_name, r.name AS role, u.district_id
        FROM governance.app_user u
        JOIN governance.app_role r ON r.id = u.role_id
        ORDER BY u.id
    """)
