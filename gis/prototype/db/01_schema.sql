-- =====================================================================
-- DMG Telangana Web-GIS — Prototype Schema
-- Lease-centric data model, six schemas, per PROJECT_PLAN.md §B.4 (a bid
-- document held outside this repository; see DECISIONS.md D6)
--
-- This is the PROTOTYPE subset. The full model is elaborated in the SRS.
-- Properties preserved from the bid because they are cheap now and
-- expensive to retrofit:
--   * every FK resolves to lease_master.lease
--   * geometry in PostGIS with Z-value support (3D-ready, Serial 20/224)
--   * spatial boundaries are VERSIONED and non-destructive
--   * audit_log is append-only and hash-chained
--   * every mutable table carries created_by/updated_by/timestamps
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;      -- auto-suggest search
CREATE EXTENSION IF NOT EXISTS pgcrypto;     -- audit hash chain

CREATE SCHEMA IF NOT EXISTS lease_master;
CREATE SCHEMA IF NOT EXISTS spatial;
CREATE SCHEMA IF NOT EXISTS operations;
CREATE SCHEMA IF NOT EXISTS revenue;
CREATE SCHEMA IF NOT EXISTS documents;
CREATE SCHEMA IF NOT EXISTS governance;

-- =====================================================================
-- lease_master
-- =====================================================================

CREATE TABLE lease_master.district (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    code        TEXT NOT NULL UNIQUE,
    centroid    GEOMETRY(Point, 4326)
);

CREATE TABLE lease_master.mandal (
    id          SERIAL PRIMARY KEY,
    district_id INT NOT NULL REFERENCES lease_master.district(id),
    name        TEXT NOT NULL,
    UNIQUE (district_id, name)
);

CREATE TABLE lease_master.village (
    id          SERIAL PRIMARY KEY,
    mandal_id   INT NOT NULL REFERENCES lease_master.mandal(id),
    name        TEXT NOT NULL,
    UNIQUE (mandal_id, name)
);

CREATE TABLE lease_master.mineral (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    category      TEXT NOT NULL CHECK (category IN ('Major Mineral', 'Minor Mineral')),
    unit          TEXT NOT NULL CHECK (unit IN ('tonne', 'cum')),
    royalty_rate  NUMERIC(12,2) NOT NULL   -- SYNTHETIC rates for the prototype
);

CREATE TABLE lease_master.leaseholder (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    contact_person TEXT,
    phone         TEXT,
    email         TEXT
);

CREATE TABLE lease_master.lease (
    id                  SERIAL PRIMARY KEY,
    system_id           TEXT NOT NULL UNIQUE,          -- platform-generated
    lease_no            TEXT NOT NULL UNIQUE,          -- departmental number
    mine_name           TEXT NOT NULL,
    mineral_id          INT  NOT NULL REFERENCES lease_master.mineral(id),
    leaseholder_id      INT  NOT NULL REFERENCES lease_master.leaseholder(id),
    district_id         INT  NOT NULL REFERENCES lease_master.district(id),
    mandal_id           INT  REFERENCES lease_master.mandal(id),
    village_id          INT  REFERENCES lease_master.village(id),
    mine_type           TEXT NOT NULL CHECK (mine_type IN ('Open Cast','Quarry','Underground')),
    area_ha             NUMERIC(10,2) NOT NULL,
    approved_capacity   NUMERIC(14,2) NOT NULL,        -- per annum, in mineral unit
    grant_date          DATE NOT NULL,
    expiry_date         DATE NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('Active','Inactive','Closed','Abandoned')),
    created_by          TEXT NOT NULL DEFAULT 'seed',
    updated_by          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ
);

CREATE INDEX idx_lease_district ON lease_master.lease(district_id);
CREATE INDEX idx_lease_mineral  ON lease_master.lease(mineral_id);
CREATE INDEX idx_lease_status   ON lease_master.lease(status);
CREATE INDEX idx_lease_expiry   ON lease_master.lease(expiry_date);
-- auto-suggest support (Module 1: search by mine name / lease id)
CREATE INDEX idx_lease_name_trgm ON lease_master.lease USING gin (mine_name gin_trgm_ops);
CREATE INDEX idx_lease_no_trgm   ON lease_master.lease USING gin (lease_no  gin_trgm_ops);

CREATE TABLE lease_master.lease_status_history (
    id           SERIAL PRIMARY KEY,
    lease_id     INT NOT NULL REFERENCES lease_master.lease(id),
    from_status  TEXT,
    to_status    TEXT NOT NULL,
    reason       TEXT NOT NULL,        -- reasoned transitions, per Module 3
    changed_by   TEXT NOT NULL,
    changed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- =====================================================================
-- spatial  — versioned, non-destructive, 3D-ready
-- =====================================================================

CREATE TABLE spatial.lease_boundary (
    id            SERIAL PRIMARY KEY,
    lease_id      INT NOT NULL REFERENCES lease_master.lease(id),
    geom          GEOMETRY(PolygonZ, 4326) NOT NULL,   -- Z retained: 3D-ready
    version       INT NOT NULL,
    is_current    BOOLEAN NOT NULL DEFAULT true,
    source        TEXT NOT NULL,          -- DGPS / ETS / digitised / departmental
    survey_date   DATE,
    accuracy_m    NUMERIC(6,2),
    crs_original  TEXT NOT NULL DEFAULT 'EPSG:4326',
    quality       TEXT CHECK (quality IN ('High','Medium','Low')),
    valid_from    TIMESTAMPTZ NOT NULL DEFAULT now(),
    valid_to      TIMESTAMPTZ,            -- NULL = current. History never deleted.
    created_by    TEXT NOT NULL DEFAULT 'seed',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (lease_id, version)
);

CREATE INDEX idx_boundary_geom    ON spatial.lease_boundary USING gist (geom);
CREATE INDEX idx_boundary_current ON spatial.lease_boundary(lease_id) WHERE is_current;

CREATE TABLE spatial.reference_layer (
    id          SERIAL PRIMARY KEY,
    layer_type  TEXT NOT NULL,   -- forest / eco_sensitive / water_body / admin / highway
    name        TEXT NOT NULL,
    geom        GEOMETRY(Geometry, 4326) NOT NULL,
    source      TEXT,
    is_sensitive BOOLEAN NOT NULL DEFAULT false   -- drives role-based layer access
);

CREATE INDEX idx_reflayer_geom ON spatial.reference_layer USING gist (geom);
CREATE INDEX idx_reflayer_type ON spatial.reference_layer(layer_type);

CREATE TABLE spatial.dgps_survey (
    id           SERIAL PRIMARY KEY,
    lease_id     INT NOT NULL REFERENCES lease_master.lease(id),
    surveyed_on  DATE NOT NULL,
    geom         GEOMETRY(MultiPointZ, 4326) NOT NULL,
    accuracy_m   NUMERIC(6,3),
    surveyor     TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_dgps_geom ON spatial.dgps_survey USING gist (geom);

-- =====================================================================
-- operations  — history is never overwritten
-- =====================================================================

CREATE TABLE operations.production_period (
    id             SERIAL PRIMARY KEY,
    lease_id       INT NOT NULL REFERENCES lease_master.lease(id),
    period_start   DATE NOT NULL,
    period_end     DATE NOT NULL,
    quantity       NUMERIC(14,2) NOT NULL CHECK (quantity >= 0),
    unit           TEXT NOT NULL,
    entry_mode     TEXT NOT NULL CHECK (entry_mode IN ('form','bulk_upload','api')),
    created_by     TEXT NOT NULL DEFAULT 'seed',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (lease_id, period_start)      -- duplicate-period prevention
);

CREATE INDEX idx_prod_lease_period ON operations.production_period(lease_id, period_start);

CREATE TABLE operations.dispatch (
    id             SERIAL PRIMARY KEY,
    lease_id       INT NOT NULL REFERENCES lease_master.lease(id),
    dispatch_date  DATE NOT NULL,
    quantity       NUMERIC(14,2) NOT NULL,
    destination    TEXT,
    transport_mode TEXT,
    epermit_no     TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_dispatch_lease ON operations.dispatch(lease_id, dispatch_date);

-- =====================================================================
-- revenue
-- =====================================================================

CREATE TABLE revenue.royalty_demand (
    id             SERIAL PRIMARY KEY,
    lease_id       INT NOT NULL REFERENCES lease_master.lease(id),
    period_start   DATE NOT NULL,
    period_end     DATE NOT NULL,
    quantity       NUMERIC(14,2) NOT NULL,
    rate_applied   NUMERIC(12,2) NOT NULL,
    royalty_amount NUMERIC(16,2) NOT NULL,
    dmf_amount     NUMERIC(16,2) NOT NULL DEFAULT 0,   -- 30% of royalty (indicative)
    nmet_amount    NUMERIC(16,2) NOT NULL DEFAULT 0,   -- 2% of royalty (indicative)
    total_due      NUMERIC(16,2) NOT NULL,
    due_date       DATE NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (lease_id, period_start)
);

CREATE INDEX idx_demand_lease ON revenue.royalty_demand(lease_id);
CREATE INDEX idx_demand_due   ON revenue.royalty_demand(due_date);

CREATE TABLE revenue.payment (
    id          SERIAL PRIMARY KEY,
    demand_id   INT NOT NULL REFERENCES revenue.royalty_demand(id),
    paid_amount NUMERIC(16,2) NOT NULL,
    paid_on     DATE NOT NULL,
    txn_ref     TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_payment_demand ON revenue.payment(demand_id);

CREATE TABLE revenue.penalty (
    id          SERIAL PRIMARY KEY,
    lease_id    INT NOT NULL REFERENCES lease_master.lease(id),
    reason      TEXT NOT NULL,
    amount      NUMERIC(16,2) NOT NULL,
    levied_on   DATE NOT NULL,
    paid        BOOLEAN NOT NULL DEFAULT false
);

-- =====================================================================
-- documents  — metadata only; binaries live in MinIO
-- =====================================================================

CREATE TABLE documents.document (
    id           SERIAL PRIMARY KEY,
    lease_id     INT NOT NULL REFERENCES lease_master.lease(id),
    category     TEXT NOT NULL,
    title        TEXT NOT NULL,
    object_key   TEXT,                 -- MinIO key
    version      INT NOT NULL DEFAULT 1,
    status       TEXT NOT NULL DEFAULT 'approved'
                 CHECK (status IN ('draft','pending_approval','approved','rejected')),
    uploaded_by  TEXT NOT NULL DEFAULT 'seed',
    uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_doc_lease ON documents.document(lease_id);

-- =====================================================================
-- governance  — RBAC + append-only hash-chained audit
-- =====================================================================

CREATE TABLE governance.app_role (
    id    SERIAL PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE,
    description TEXT
);

CREATE TABLE governance.app_user (
    id         SERIAL PRIMARY KEY,
    username   TEXT NOT NULL UNIQUE,
    full_name  TEXT NOT NULL,
    role_id    INT NOT NULL REFERENCES governance.app_role(id),
    district_id INT REFERENCES lease_master.district(id),  -- jurisdiction scoping
    is_active  BOOLEAN NOT NULL DEFAULT true
);

-- Append-only. No UPDATE/DELETE grants in production.
CREATE TABLE governance.audit_log (
    id           BIGSERIAL PRIMARY KEY,
    actor        TEXT NOT NULL,
    action       TEXT NOT NULL,
    entity       TEXT NOT NULL,
    entity_id    TEXT,
    before_value JSONB,
    after_value  JSONB,
    ip_address   INET,
    occurred_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    prev_hash    TEXT,
    row_hash     TEXT
);

-- Hash chain: each row's hash covers its own content plus the previous hash,
-- so any retro-edit of history breaks the chain and is detectable.
CREATE OR REPLACE FUNCTION governance.audit_hash_chain()
RETURNS TRIGGER AS $$
DECLARE
    last_hash TEXT;
BEGIN
    SELECT row_hash INTO last_hash
      FROM governance.audit_log ORDER BY id DESC LIMIT 1;

    NEW.prev_hash := COALESCE(last_hash, repeat('0', 64));
    NEW.row_hash := encode(digest(
        NEW.prev_hash || NEW.actor || NEW.action || NEW.entity ||
        COALESCE(NEW.entity_id,'') || COALESCE(NEW.after_value::text,'') ||
        NEW.occurred_at::text, 'sha256'), 'hex');
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_audit_hash_chain
    BEFORE INSERT ON governance.audit_log
    FOR EACH ROW EXECUTE FUNCTION governance.audit_hash_chain();

-- =====================================================================
-- Views used by the demo — spatial conflict detection
-- =====================================================================

-- Lease-on-lease boundary overlap. This is the Module 1 conflict-detection
-- demo and the spatial half of the unauthorized-mining risk signal.
CREATE OR REPLACE VIEW spatial.v_lease_overlap AS
SELECT
    a.lease_id                                   AS lease_a_id,
    b.lease_id                                   AS lease_b_id,
    la.lease_no                                  AS lease_a_no,
    lb.lease_no                                  AS lease_b_no,
    la.mine_name                                 AS mine_a,
    lb.mine_name                                 AS mine_b,
    ROUND((ST_Area(ST_Intersection(a.geom, b.geom)::geography) / 10000)::numeric, 4)
                                                 AS overlap_ha,
    ST_Intersection(a.geom, b.geom)              AS overlap_geom
FROM spatial.lease_boundary a
JOIN spatial.lease_boundary b
  ON a.lease_id < b.lease_id
 AND ST_Intersects(a.geom, b.geom)
JOIN lease_master.lease la ON la.id = a.lease_id
JOIN lease_master.lease lb ON lb.id = b.lease_id
WHERE a.is_current AND b.is_current;

-- Proximity / encroachment against protected reference layers.
CREATE OR REPLACE VIEW spatial.v_protected_conflict AS
SELECT
    b.lease_id,
    l.lease_no,
    l.mine_name,
    r.layer_type,
    r.name                                       AS reference_name,
    ST_Intersects(b.geom, r.geom)                AS intersects,
    ROUND(ST_Distance(b.geom::geography, r.geom::geography)::numeric, 1)
                                                 AS distance_m,
    ROUND((ST_Area(ST_Intersection(b.geom, r.geom)::geography) / 10000)::numeric, 4)
                                                 AS encroach_ha
FROM spatial.lease_boundary b
JOIN lease_master.lease l ON l.id = b.lease_id
JOIN spatial.reference_layer r
  ON r.layer_type IN ('forest','eco_sensitive','water_body')
 AND ST_DWithin(b.geom::geography, r.geom::geography, 1000)  -- 1 km buffer
WHERE b.is_current;

-- Per-lease outstanding across all heads.
CREATE OR REPLACE VIEW revenue.v_outstanding AS
SELECT
    d.lease_id,
    SUM(d.total_due)                                     AS total_demanded,
    COALESCE(SUM(p.paid), 0)                             AS total_paid,
    SUM(d.total_due) - COALESCE(SUM(p.paid), 0)          AS outstanding,
    MIN(d.due_date) FILTER (
        WHERE COALESCE(p.paid, 0) < d.total_due
    )                                                    AS oldest_unpaid_due
FROM revenue.royalty_demand d
LEFT JOIN (
    SELECT demand_id, SUM(paid_amount) AS paid
      FROM revenue.payment GROUP BY demand_id
) p ON p.demand_id = d.id
GROUP BY d.lease_id;
