-- =====================================================================
-- CoalWatch — Coalfield Monitoring & Decision Support Platform
-- Prototype schema. Mine-centric data model, six schemas.
--
-- Structural properties that are cheap now and expensive to retrofit:
--   * every FK resolves to mine_master.mine
--   * geometry in PostGIS with Z-value support (3D-ready)
--   * mine boundaries are VERSIONED and non-destructive
--   * audit_log is append-only and hash-chained
--   * every mutable table carries created_by/updated_by/timestamps
--   * MANY grades per mine (junction table) — a coal mine works several
--     seams of different grade, and single-mineral-per-lease models break
--     the moment real data arrives
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;      -- auto-suggest search
CREATE EXTENSION IF NOT EXISTS pgcrypto;     -- audit hash chain

CREATE SCHEMA IF NOT EXISTS mine_master;
CREATE SCHEMA IF NOT EXISTS spatial;
CREATE SCHEMA IF NOT EXISTS operations;
CREATE SCHEMA IF NOT EXISTS revenue;
CREATE SCHEMA IF NOT EXISTS documents;
CREATE SCHEMA IF NOT EXISTS governance;

-- =====================================================================
-- mine_master
-- =====================================================================

-- Administrative hierarchy (revenue geography)
CREATE TABLE mine_master.state (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE,
    code          TEXT NOT NULL UNIQUE,
    -- The regulator differs by state, and so does the royalty notification
    -- that applies. Holding it here keeps "which rules apply" a data question.
    authority     TEXT NOT NULL,
    centroid      GEOMETRY(Point, 4326)
);

CREATE TABLE mine_master.district (
    id          SERIAL PRIMARY KEY,
    state_id    INT NOT NULL REFERENCES mine_master.state(id),
    name        TEXT NOT NULL,
    code        TEXT NOT NULL UNIQUE,
    centroid    GEOMETRY(Point, 4326),
    UNIQUE (state_id, name)
);

CREATE INDEX idx_district_state ON mine_master.district(state_id);

CREATE TABLE mine_master.mandal (
    id          SERIAL PRIMARY KEY,
    district_id INT NOT NULL REFERENCES mine_master.district(id),
    name        TEXT NOT NULL,
    UNIQUE (district_id, name)
);

CREATE TABLE mine_master.village (
    id          SERIAL PRIMARY KEY,
    mandal_id   INT NOT NULL REFERENCES mine_master.mandal(id),
    name        TEXT NOT NULL,
    population  INT,                     -- drives subsidence exposure analysis
    UNIQUE (mandal_id, name)
);

-- Mining hierarchy (operational geography) — runs alongside the admin
-- hierarchy, not inside it. An Area routinely spans two districts.
-- A named mining field: a coalfield, an iron ore belt, a barytes deposit.
CREATE TABLE mine_master.mining_field (
    id          SERIAL PRIMARY KEY,
    state_id    INT REFERENCES mine_master.state(id),
    name        TEXT NOT NULL UNIQUE,
    basin       TEXT NOT NULL,
    field_type  TEXT NOT NULL DEFAULT 'Coalfield'
);

CREATE TABLE mine_master.area (
    id           SERIAL PRIMARY KEY,
    mining_field_id INT NOT NULL REFERENCES mine_master.mining_field(id),
    name         TEXT NOT NULL UNIQUE,
    code         TEXT NOT NULL UNIQUE,
    hq_district_id INT REFERENCES mine_master.district(id)
);

-- Mineral master.
--
-- The platform started coal-only and the coal assumptions were baked in: a
-- density of 1.35, a stripping ratio in cum per tonne, calorific bands driving
-- price. Every one of those has an analogue in the other minerals — iron ore
-- is graded on Fe%, bauxite on Al2O3%, barytes on specific gravity — so rather
-- than special-casing per mineral, the mineral row CARRIES its own constants
-- and the arithmetic downstream stays identical.
CREATE TABLE mine_master.mineral (
    id                SERIAL PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    category          TEXT NOT NULL CHECK (category IN ('Major Mineral','Minor Mineral')),
    unit              TEXT NOT NULL CHECK (unit IN ('tonne','cum')),
    -- In-situ bulk density. Drives the stripping ratio, the volumetric
    -- reconciliation and every resource estimate. Assumed, not measured.
    density_t_per_m3  NUMERIC(6,3) NOT NULL,
    -- What the grade of this mineral is measured IN. Coal: kcal/kg. Iron ore:
    -- % Fe. Barytes: specific gravity. Naming the unit is what lets one grade
    -- table serve all of them without anyone misreading a number.
    quality_unit      TEXT,
    quality_label     TEXT,                   -- 'GCV', '% Fe', 'SG'
    -- Royalty basis: a percentage of the notified sale price, or a flat rate.
    royalty_basis     TEXT NOT NULL
                      CHECK (royalty_basis IN ('ad_valorem','per_unit')),
    royalty_pct       NUMERIC(6,3),           -- when ad valorem
    royalty_rate      NUMERIC(12,2),          -- when per unit, INR per unit
    -- Levies that ride on royalty. DMF and NMET apply to all major minerals;
    -- the per-tonne cess is coal-only, which is why it lives here and not in
    -- the royalty engine.
    dmf_pct           NUMERIC(6,3) NOT NULL DEFAULT 30.0,
    nmet_pct          NUMERIC(6,3) NOT NULL DEFAULT 2.0,
    cess_per_unit     NUMERIC(12,2) NOT NULL DEFAULT 0,
    -- Prospectivity constants, per mineral rather than per hard-coded coal.
    recovery_opencast     NUMERIC(4,3) NOT NULL DEFAULT 0.90,
    recovery_underground  NUMERIC(4,3) NOT NULL DEFAULT 0.45,
    min_workable_m        NUMERIC(6,2) NOT NULL DEFAULT 1.5,
    sr_viable             NUMERIC(6,2),       -- cum overburden per unit, opencast
    sr_marginal           NUMERIC(6,2)
);

-- Grade bands. One row per band per mineral: coal's G1..G17 by calorific
-- value, iron ore's lumps by Fe percentage, barytes by specific gravity. The
-- notified price follows the band, royalty is charged on that price, and so
-- declaring a lower band than the material assays is revenue leakage — for
-- every mineral, not just coal.
CREATE TABLE mine_master.mineral_grade (
    id            SERIAL PRIMARY KEY,
    mineral_id    INT NOT NULL REFERENCES mine_master.mineral(id) ON DELETE CASCADE,
    code          TEXT NOT NULL,
    quality_min   NUMERIC(10,2) NOT NULL,
    quality_max   NUMERIC(10,2) NOT NULL,
    basic_price   NUMERIC(12,2) NOT NULL,     -- INR per unit — SYNTHETIC
    UNIQUE (mineral_id, code),
    CHECK (quality_min <= quality_max)
);

CREATE INDEX idx_grade_mineral ON mine_master.mineral_grade(mineral_id);

CREATE TABLE mine_master.company (
    id             SERIAL PRIMARY KEY,
    name           TEXT NOT NULL,
    company_type   TEXT NOT NULL CHECK (company_type IN ('PSU','Private','Captive','JV')),
    contact_person TEXT,
    phone          TEXT,
    email          TEXT
);

CREATE TABLE mine_master.mine (
    id                  SERIAL PRIMARY KEY,
    system_id           TEXT NOT NULL UNIQUE,          -- platform-generated
    mine_code           TEXT NOT NULL UNIQUE,          -- departmental identifier
    mine_name           TEXT NOT NULL,
    block_name          TEXT NOT NULL,
    company_id          INT  NOT NULL REFERENCES mine_master.company(id),
    area_id             INT  NOT NULL REFERENCES mine_master.area(id),
    district_id         INT  NOT NULL REFERENCES mine_master.district(id),
    mandal_id           INT  REFERENCES mine_master.mandal(id),
    village_id          INT  REFERENCES mine_master.village(id),
    mineral_id          INT  NOT NULL REFERENCES mine_master.mineral(id),
    mine_type           TEXT NOT NULL CHECK (mine_type IN ('Opencast','Underground','Mixed')),
    mining_method       TEXT NOT NULL,                 -- Shovel-Dumper / Bord & Pillar / Longwall / Highwall
    lease_area_ha       NUMERIC(10,2) NOT NULL,
    rated_capacity_mtpa NUMERIC(8,3) NOT NULL,         -- million tonnes per annum
    peak_ob_capacity_mcum NUMERIC(10,3),               -- million cum OB per annum (opencast)
    grant_date          DATE NOT NULL,
    expiry_date         DATE NOT NULL,
    status              TEXT NOT NULL
                        CHECK (status IN ('Producing','Developing','Suspended','Closed','Abandoned')),
    created_by          TEXT NOT NULL DEFAULT 'seed',
    updated_by          TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ
);

CREATE INDEX idx_mine_district ON mine_master.mine(district_id);
CREATE INDEX idx_mine_area     ON mine_master.mine(area_id);
CREATE INDEX idx_mine_status   ON mine_master.mine(status);
CREATE INDEX idx_mine_expiry   ON mine_master.mine(expiry_date);
CREATE INDEX idx_mine_type     ON mine_master.mine(mine_type);
CREATE INDEX idx_mine_mineral  ON mine_master.mine(mineral_id);
-- auto-suggest support
CREATE INDEX idx_mine_name_trgm  ON mine_master.mine USING gin (mine_name gin_trgm_ops);
CREATE INDEX idx_mine_code_trgm  ON mine_master.mine USING gin (mine_code gin_trgm_ops);
CREATE INDEX idx_mine_block_trgm ON mine_master.mine USING gin (block_name gin_trgm_ops);

-- MANY grades per mine. A mine working three seams produces three grades,
-- each with its own price and therefore its own royalty rate. `is_primary`
-- marks the declared headline grade.
CREATE TABLE mine_master.mine_grade (
    mine_id      INT NOT NULL REFERENCES mine_master.mine(id) ON DELETE CASCADE,
    grade_id     INT NOT NULL REFERENCES mine_master.mineral_grade(id),
    is_primary   BOOLEAN NOT NULL DEFAULT false,
    share_pct    NUMERIC(5,2) NOT NULL CHECK (share_pct > 0 AND share_pct <= 100),
    PRIMARY KEY (mine_id, grade_id)
);

CREATE UNIQUE INDEX idx_mine_one_primary_grade
    ON mine_master.mine_grade(mine_id) WHERE is_primary;

CREATE TABLE mine_master.mine_status_history (
    id           SERIAL PRIMARY KEY,
    mine_id      INT NOT NULL REFERENCES mine_master.mine(id),
    from_status  TEXT,
    to_status    TEXT NOT NULL,
    reason       TEXT NOT NULL,
    changed_by   TEXT NOT NULL,
    changed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- =====================================================================
-- spatial  — versioned, non-destructive, 3D-ready
-- =====================================================================

CREATE TABLE spatial.mine_boundary (
    id            SERIAL PRIMARY KEY,
    mine_id       INT NOT NULL REFERENCES mine_master.mine(id),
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
    UNIQUE (mine_id, version)
);

CREATE INDEX idx_mboundary_geom    ON spatial.mine_boundary USING gist (geom);
CREATE INDEX idx_mboundary_current ON spatial.mine_boundary(mine_id) WHERE is_current;

-- Working pit / excavation footprint as surveyed. The boundary is what was
-- SANCTIONED; the pit is what was actually DUG. The difference between them
-- is the whole point of the platform.
CREATE TABLE spatial.working_pit (
    id            SERIAL PRIMARY KEY,
    mine_id       INT NOT NULL REFERENCES mine_master.mine(id),
    -- Z on these vertices is the pit FLOOR reduced level, not a depth. Storing
    -- a depth would be storing a difference and losing the datum; the floor RL
    -- against the original surface RL is what a survey actually records.
    geom          GEOMETRY(PolygonZ, 4326) NOT NULL,
    survey_date   DATE NOT NULL,
    source        TEXT NOT NULL,          -- DGPS / drone / satellite
    surface_rl_m  NUMERIC(7,2),           -- original ground level before mining
    mean_depth_m  NUMERIC(7,2),           -- surface RL minus mean floor RL
    max_depth_m   NUMERIC(7,2),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_pit_geom ON spatial.working_pit USING gist (geom);
CREATE INDEX idx_pit_mine ON spatial.working_pit(mine_id, survey_date DESC);

-- Coal seams. Extent polygons with thickness and depth — supports seam-wise
-- reserve reporting and the 3D path.
CREATE TABLE spatial.ore_seam (
    id            SERIAL PRIMARY KEY,
    mine_id       INT NOT NULL REFERENCES mine_master.mine(id),
    seam_name     TEXT NOT NULL,
    grade_id      INT REFERENCES mine_master.mineral_grade(id),
    geom          GEOMETRY(Polygon, 4326) NOT NULL,
    thickness_m   NUMERIC(6,2) NOT NULL,
    depth_m       NUMERIC(7,2) NOT NULL,
    gradient_deg  NUMERIC(5,2),
    workable      BOOLEAN NOT NULL DEFAULT true
);

CREATE INDEX idx_seam_geom ON spatial.ore_seam USING gist (geom);
CREATE INDEX idx_seam_mine ON spatial.ore_seam(mine_id);

-- Overburden dumps. External dumps routinely creep outside the sanctioned
-- lease — one of the most common and most detectable violations in opencast
-- coal, and invisible to any non-spatial system.
CREATE TABLE spatial.ob_dump (
    id             SERIAL PRIMARY KEY,
    mine_id        INT NOT NULL REFERENCES mine_master.mine(id),
    dump_name      TEXT NOT NULL,
    geom           GEOMETRY(Polygon, 4326) NOT NULL,
    dump_type      TEXT NOT NULL CHECK (dump_type IN ('External','Internal','Backfilled')),
    volume_mcum    NUMERIC(10,3),
    height_m       NUMERIC(6,2),
    slope_deg      NUMERIC(5,2),
    stability      TEXT CHECK (stability IN ('Stable','Monitored','At Risk')),
    reclaimed      BOOLEAN NOT NULL DEFAULT false,
    surveyed_on    DATE
);

CREATE INDEX idx_dump_geom ON spatial.ob_dump USING gist (geom);
CREATE INDEX idx_dump_mine ON spatial.ob_dump(mine_id);

-- Subsidence zones over underground workings. Intersecting habitation is a
-- public-safety trigger, not a compliance footnote.
CREATE TABLE spatial.subsidence_zone (
    id               SERIAL PRIMARY KEY,
    mine_id          INT NOT NULL REFERENCES mine_master.mine(id),
    geom             GEOMETRY(Polygon, 4326) NOT NULL,
    max_subsidence_m NUMERIC(6,3),
    risk_level       TEXT NOT NULL CHECK (risk_level IN ('Low','Moderate','High')),
    monitored_since  DATE,
    last_survey      DATE
);

CREATE INDEX idx_subs_geom ON spatial.subsidence_zone USING gist (geom);
CREATE INDEX idx_subs_mine ON spatial.subsidence_zone(mine_id);

-- Forest land diverted under the Forest (Conservation) Act. Mining forest
-- land OUTSIDE the Stage-II diverted area is an FC Act violation. This table
-- is what makes that computable rather than assertable.
CREATE TABLE spatial.forest_diversion (
    id             SERIAL PRIMARY KEY,
    mine_id        INT NOT NULL REFERENCES mine_master.mine(id),
    proposal_no    TEXT NOT NULL,
    geom           GEOMETRY(Polygon, 4326) NOT NULL,
    stage          TEXT NOT NULL CHECK (stage IN ('Stage-I','Stage-II')),
    diverted_ha    NUMERIC(10,2) NOT NULL,
    approved_on    DATE,
    ca_land_ha     NUMERIC(10,2)          -- compensatory afforestation committed
);

CREATE INDEX idx_fdiv_geom ON spatial.forest_diversion USING gist (geom);
CREATE INDEX idx_fdiv_mine ON spatial.forest_diversion(mine_id);

CREATE TABLE spatial.reference_layer (
    id           SERIAL PRIMARY KEY,
    layer_type   TEXT NOT NULL,   -- forest / eco_sensitive / water_body / habitation / railway
    name         TEXT NOT NULL,
    geom         GEOMETRY(Geometry, 4326) NOT NULL,
    source       TEXT,
    is_sensitive BOOLEAN NOT NULL DEFAULT false,  -- drives role-based layer access
    attributes   JSONB
);

CREATE INDEX idx_reflayer_geom ON spatial.reference_layer USING gist (geom);
CREATE INDEX idx_reflayer_type ON spatial.reference_layer(layer_type);

CREATE TABLE spatial.dgps_survey (
    id           SERIAL PRIMARY KEY,
    mine_id      INT NOT NULL REFERENCES mine_master.mine(id),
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

-- Monthly returns. Coal and overburden are reported TOGETHER because their
-- ratio is the physical constraint: you cannot extract coal from an opencast
-- pit without moving the rock above it. See v_stripping_anomaly.
CREATE TABLE operations.production_period (
    id                SERIAL PRIMARY KEY,
    mine_id           INT NOT NULL REFERENCES mine_master.mine(id),
    period_start      DATE NOT NULL,
    period_end        DATE NOT NULL,
    -- Run-of-mine output in the MINERAL'S unit: tonnes for coal and ores,
    -- cubic metres for dimension stone and road metal.
    rom_tonne         NUMERIC(14,2) NOT NULL CHECK (rom_tonne >= 0),
    ob_removed_cum    NUMERIC(16,2) NOT NULL DEFAULT 0 CHECK (ob_removed_cum >= 0),
    -- Washed coal, beneficiated ore, sized aggregate: the saleable fraction
    -- after processing, where the mineral has one.
    beneficiated_tonne NUMERIC(14,2) CHECK (beneficiated_tonne >= 0),
    closing_stock_t   NUMERIC(14,2) NOT NULL DEFAULT 0,
    working_days      INT,
    entry_mode        TEXT NOT NULL CHECK (entry_mode IN ('form','bulk_upload','api')),
    created_by        TEXT NOT NULL DEFAULT 'seed',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (mine_id, period_start)      -- duplicate-period prevention
);

CREATE INDEX idx_prod_mine_period ON operations.production_period(mine_id, period_start);

-- Third-party grade sampling against the declared grade. The gap between
-- declared and analysed GCV is straight revenue leakage, because royalty is
-- ad valorem on the notified price of the declared band.
CREATE TABLE operations.grade_analysis (
    id              SERIAL PRIMARY KEY,
    mine_id         INT NOT NULL REFERENCES mine_master.mine(id),
    sampled_on      DATE NOT NULL,
    declared_grade_id INT NOT NULL REFERENCES mine_master.mineral_grade(id),
    -- Third-party assay, in the mineral's own quality unit: kcal/kg for coal,
    -- % Fe for iron ore, specific gravity for barytes. NUMERIC because an SG
    -- of 4.15 is not an integer and rounding it would move the grade band.
    assayed_value   NUMERIC(10,2) NOT NULL,
    sample_ref      TEXT,
    lab             TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_grade_mine ON operations.grade_analysis(mine_id, sampled_on);

CREATE TABLE operations.despatch (
    id             SERIAL PRIMARY KEY,
    mine_id        INT NOT NULL REFERENCES mine_master.mine(id),
    despatch_date  DATE NOT NULL,
    quantity_t     NUMERIC(14,2) NOT NULL,
    grade_id       INT REFERENCES mine_master.mineral_grade(id),
    mode           TEXT NOT NULL CHECK (mode IN ('Rail','Road','MGR','Conveyor','Ropeway')),
    destination    TEXT,
    consumer_type  TEXT CHECK (consumer_type IN ('Power','Cement','Sponge Iron','Washery','Trader','Captive')),
    permit_no      TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_despatch_mine ON operations.despatch(mine_id, despatch_date);

CREATE TABLE operations.safety_incident (
    id            SERIAL PRIMARY KEY,
    mine_id       INT NOT NULL REFERENCES mine_master.mine(id),
    occurred_on   DATE NOT NULL,
    category      TEXT NOT NULL,   -- Roof Fall / Dump Slide / Inundation / HEMM / Fire / Other
    severity      TEXT NOT NULL CHECK (severity IN ('Reportable','Serious','Fatal')),
    description   TEXT,
    dgms_ref      TEXT,
    closed        BOOLEAN NOT NULL DEFAULT false
);

CREATE INDEX idx_incident_mine ON operations.safety_incident(mine_id, occurred_on);

-- =====================================================================
-- revenue  — coal is AD VALOREM, not a flat rate per tonne
-- =====================================================================

CREATE TABLE revenue.royalty_demand (
    id             SERIAL PRIMARY KEY,
    mine_id        INT NOT NULL REFERENCES mine_master.mine(id),
    period_start   DATE NOT NULL,
    period_end     DATE NOT NULL,
    quantity_t     NUMERIC(14,2) NOT NULL,
    grade_id       INT NOT NULL REFERENCES mine_master.mineral_grade(id),
    basic_price    NUMERIC(12,2) NOT NULL,   -- INR/tonne for the grade band
    royalty_pct    NUMERIC(5,2) NOT NULL,    -- ad valorem percentage
    royalty_amount NUMERIC(16,2) NOT NULL,
    dmf_amount     NUMERIC(16,2) NOT NULL DEFAULT 0,   -- % of royalty
    nmet_amount    NUMERIC(16,2) NOT NULL DEFAULT 0,   -- % of royalty
    cess_amount    NUMERIC(16,2) NOT NULL DEFAULT 0,   -- flat per tonne
    total_due      NUMERIC(16,2) NOT NULL,
    due_date       DATE NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (mine_id, period_start)
);

CREATE INDEX idx_demand_mine ON revenue.royalty_demand(mine_id);
CREATE INDEX idx_demand_due  ON revenue.royalty_demand(due_date);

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
    mine_id     INT NOT NULL REFERENCES mine_master.mine(id),
    reason      TEXT NOT NULL,
    amount      NUMERIC(16,2) NOT NULL,
    levied_on   DATE NOT NULL,
    paid        BOOLEAN NOT NULL DEFAULT false
);

-- =====================================================================
-- documents  — metadata only; binaries live in object storage
-- =====================================================================

CREATE TABLE documents.document (
    id           SERIAL PRIMARY KEY,
    mine_id      INT NOT NULL REFERENCES mine_master.mine(id),
    category     TEXT NOT NULL,
    title        TEXT NOT NULL,
    object_key   TEXT,
    version      INT NOT NULL DEFAULT 1,
    status       TEXT NOT NULL DEFAULT 'approved'
                 CHECK (status IN ('draft','pending_approval','approved','rejected')),
    valid_until  DATE,                  -- clearances expire; the platform must know
    page_count   INT NOT NULL DEFAULT 1,
    -- 'text_layer'  : born-digital, text extracted directly
    -- 'ocr_complete': scanned, put through OCR
    -- 'ocr_required': scanned, NOT yet processed - no searchable text
    ocr_status   TEXT NOT NULL DEFAULT 'text_layer'
                 CHECK (ocr_status IN ('text_layer','ocr_complete','ocr_required')),
    ocr_engine   TEXT,
    uploaded_by  TEXT NOT NULL DEFAULT 'seed',
    uploaded_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_doc_mine ON documents.document(mine_id);

-- Page text. Separate from the document row because a 40-page mine plan has
-- one status and forty pages, and full-text search needs to return the page.
--
-- `text` is NULL until the page has been through OCR. That is not an oversight
-- state to be tidied away: a repository mid-ingestion genuinely has pages it
-- cannot search yet, and hiding that behind an empty string makes the search
-- silently incomplete instead of visibly so.
CREATE TABLE documents.document_page (
    id             SERIAL PRIMARY KEY,
    document_id    INT NOT NULL REFERENCES documents.document(id) ON DELETE CASCADE,
    page_no        INT NOT NULL,
    text           TEXT,
    ocr_confidence NUMERIC(5,2),
    UNIQUE (document_id, page_no)
);

CREATE INDEX idx_page_doc ON documents.document_page(document_id);
-- Full-text search over whatever text exists. English config here; a bilingual
-- deployment adds a Telugu configuration and searches both.
CREATE INDEX idx_page_fts ON documents.document_page
    USING gin (to_tsvector('english', COALESCE(text, '')));

-- Fields pulled out of the text by api/extraction.py. Stored with the page and
-- the snippet they came from, so a reviewer can see what was read rather than
-- being asked to trust it.
CREATE TABLE documents.extracted_field (
    id             SERIAL PRIMARY KEY,
    document_id    INT NOT NULL REFERENCES documents.document(id) ON DELETE CASCADE,
    page_no        INT NOT NULL,
    field_key      TEXT NOT NULL,
    field_value    TEXT NOT NULL,
    value_numeric  NUMERIC(16,4),
    value_date     DATE,
    unit           TEXT,
    method         TEXT NOT NULL DEFAULT 'regex',
    snippet        TEXT,
    extracted_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_extracted_doc ON documents.extracted_field(document_id);
CREATE INDEX idx_extracted_key ON documents.extracted_field(field_key);

-- Searchable page text with its document and mine context, so a hit carries
-- everything needed to act on it.
CREATE OR REPLACE VIEW documents.v_page_search AS
SELECT
    pg.id            AS page_id,
    pg.document_id,
    pg.page_no,
    pg.text,
    d.mine_id,
    d.category,
    d.title,
    d.status,
    d.ocr_status,
    m.mine_code,
    m.mine_name,
    dt.name          AS district,
    to_tsvector('english', COALESCE(pg.text, '')) AS tsv
FROM documents.document_page pg
JOIN documents.document d   ON d.id = pg.document_id
JOIN mine_master.mine m     ON m.id = d.mine_id
JOIN mine_master.district dt ON dt.id = m.district_id;

-- =====================================================================
-- governance  — RBAC + append-only hash-chained audit
-- =====================================================================

CREATE TABLE governance.app_role (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    description TEXT
);

CREATE TABLE governance.app_user (
    id          SERIAL PRIMARY KEY,
    username    TEXT NOT NULL UNIQUE,
    full_name   TEXT NOT NULL,
    role_id     INT NOT NULL REFERENCES governance.app_role(id),
    district_id INT REFERENCES mine_master.district(id),  -- jurisdiction scoping
    area_id     INT REFERENCES mine_master.area(id),
    is_active   BOOLEAN NOT NULL DEFAULT true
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
-- Analysis views
--
-- NOTE ON ST_Intersection: two polygons that merely touch along an edge
-- intersect in a LineString or a GeometryCollection, and ST_Area on a
-- geography collection raises. Every intersection below is therefore passed
-- through ST_CollectionExtract(..., 3) to keep only polygonal components.
-- Without that guard a single edge-touching pair takes out every view that
-- depends on it — which here is most of the dashboard.
--
-- NOTE ON Z: boundaries and pits are PolygonZ (3D-ready), reference layers
-- and dumps are 2D. PostGIS overlay operators work in 2D and interpolate Z
-- onto the result, which can produce NaN ordinates that then propagate into
-- ST_Union and ST_AsGeoJSON. Nothing below needs the Z ordinate, so every
-- 3D input is flattened with ST_Force2D before any overlay. Keep it that way:
-- the Z values are stored for the 3D path, not for area arithmetic.
-- =====================================================================

-- Mine-on-mine boundary overlap.
CREATE OR REPLACE VIEW spatial.v_mine_overlap AS
SELECT
    a.mine_id                                    AS mine_a_id,
    b.mine_id                                    AS mine_b_id,
    ma.mine_code                                 AS mine_a_code,
    mb.mine_code                                 AS mine_b_code,
    ma.mine_name                                 AS mine_a,
    mb.mine_name                                 AS mine_b,
    ROUND((ST_Area(ST_CollectionExtract(
        ST_Intersection(ST_Force2D(a.geom), ST_Force2D(b.geom)), 3)::geography)
        / 10000)::numeric, 4)                    AS overlap_ha,
    ST_CollectionExtract(
        ST_Intersection(ST_Force2D(a.geom), ST_Force2D(b.geom)), 3) AS overlap_geom
FROM spatial.mine_boundary a
JOIN spatial.mine_boundary b
  ON a.mine_id < b.mine_id
 AND ST_Intersects(a.geom, b.geom)
JOIN mine_master.mine ma ON ma.id = a.mine_id
JOIN mine_master.mine mb ON mb.id = b.mine_id
WHERE a.is_current AND b.is_current
  AND NOT ST_IsEmpty(ST_CollectionExtract(
      ST_Intersection(ST_Force2D(a.geom), ST_Force2D(b.geom)), 3));

-- Proximity / encroachment against protected reference layers.
CREATE OR REPLACE VIEW spatial.v_protected_conflict AS
SELECT
    b.mine_id,
    m.mine_code,
    m.mine_name,
    r.layer_type,
    r.name                                       AS reference_name,
    ST_Intersects(b.geom, r.geom)                AS intersects,
    ROUND(ST_Distance(ST_Force2D(b.geom)::geography, r.geom::geography)::numeric, 1)
                                                 AS distance_m,
    ROUND((ST_Area(ST_CollectionExtract(
        ST_Intersection(ST_Force2D(b.geom), r.geom), 3)::geography) / 10000)::numeric, 4)
                                                 AS encroach_ha
FROM spatial.mine_boundary b
JOIN mine_master.mine m ON m.id = b.mine_id
JOIN spatial.reference_layer r
  ON r.layer_type IN ('forest','eco_sensitive','water_body','habitation')
 AND ST_DWithin(b.geom::geography, r.geom::geography, 1500)
WHERE b.is_current;

-- FOREST (CONSERVATION) ACT COMPLIANCE.
-- Forest land inside the sanctioned boundary that is NOT covered by a
-- Stage-II diversion order. Sanction to mine is not sanction to mine forest.
CREATE OR REPLACE VIEW spatial.v_forest_violation AS
WITH mine_forest AS (
    SELECT b.mine_id,
           ST_Union(ST_CollectionExtract(
               ST_Intersection(ST_Force2D(b.geom), r.geom), 3)) AS forest_in_lease
    FROM spatial.mine_boundary b
    JOIN spatial.reference_layer r
      ON r.layer_type = 'forest' AND ST_Intersects(b.geom, r.geom)
    WHERE b.is_current
    GROUP BY b.mine_id
),
diverted AS (
    SELECT mine_id, ST_Union(geom) AS diverted_geom
    FROM spatial.forest_diversion
    WHERE stage = 'Stage-II'
    GROUP BY mine_id
)
SELECT
    mf.mine_id,
    m.mine_code,
    m.mine_name,
    ROUND((ST_Area(mf.forest_in_lease::geography) / 10000)::numeric, 3) AS forest_in_lease_ha,
    ROUND((COALESCE(ST_Area(d.diverted_geom::geography), 0) / 10000)::numeric, 3) AS diverted_ha,
    ROUND((ST_Area(ST_CollectionExtract(
        CASE WHEN d.diverted_geom IS NULL THEN mf.forest_in_lease
             ELSE ST_Difference(mf.forest_in_lease, d.diverted_geom) END, 3)::geography)
        / 10000)::numeric, 3) AS undiverted_ha,
    (d.diverted_geom IS NULL) AS no_diversion_on_record,
    ST_CollectionExtract(
        CASE WHEN d.diverted_geom IS NULL THEN mf.forest_in_lease
             ELSE ST_Difference(mf.forest_in_lease, d.diverted_geom) END, 3) AS violation_geom
FROM mine_forest mf
JOIN mine_master.mine m ON m.id = mf.mine_id
LEFT JOIN diverted d ON d.mine_id = mf.mine_id;

-- OVERBURDEN DUMPS OUTSIDE THE SANCTIONED BOUNDARY.
-- Common, expensive, and invisible without spatial data.
CREATE OR REPLACE VIEW spatial.v_dump_outside_lease AS
SELECT
    d.id                                          AS dump_id,
    d.mine_id,
    m.mine_code,
    m.mine_name,
    d.dump_name,
    d.dump_type,
    d.volume_mcum,
    d.stability,
    ROUND((ST_Area(d.geom::geography) / 10000)::numeric, 3)  AS dump_ha,
    ROUND((ST_Area(ST_CollectionExtract(
        ST_Difference(d.geom, ST_Force2D(b.geom)), 3)::geography) / 10000)::numeric, 3)
                                                             AS outside_ha,
    ST_CollectionExtract(ST_Difference(d.geom, ST_Force2D(b.geom)), 3) AS outside_geom
FROM spatial.ob_dump d
JOIN spatial.mine_boundary b ON b.mine_id = d.mine_id AND b.is_current
JOIN mine_master.mine m      ON m.id = d.mine_id
WHERE NOT ST_Within(d.geom, ST_Force2D(b.geom))
  AND NOT ST_IsEmpty(ST_CollectionExtract(
      ST_Difference(d.geom, ST_Force2D(b.geom)), 3));

-- SUBSIDENCE OVER HABITATION — a public-safety trigger.
CREATE OR REPLACE VIEW spatial.v_subsidence_exposure AS
SELECT
    s.id                                          AS zone_id,
    s.mine_id,
    m.mine_code,
    m.mine_name,
    s.risk_level,
    s.max_subsidence_m,
    r.name                                        AS habitation,
    COALESCE((r.attributes->>'population')::int, 0) AS population,
    ROUND((ST_Area(ST_CollectionExtract(
        ST_Intersection(s.geom, r.geom), 3)::geography) / 10000)::numeric, 3) AS exposed_ha
FROM spatial.subsidence_zone s
JOIN mine_master.mine m ON m.id = s.mine_id
JOIN spatial.reference_layer r
  ON r.layer_type = 'habitation' AND ST_Intersects(s.geom, r.geom)
WHERE NOT ST_IsEmpty(ST_CollectionExtract(ST_Intersection(s.geom, r.geom), 3));

-- PIT BEYOND SANCTIONED BOUNDARY — the surveyed excavation compared with
-- what was approved. This is the direct measure of unauthorised extraction.
CREATE OR REPLACE VIEW spatial.v_pit_beyond_boundary AS
WITH latest AS (
    SELECT DISTINCT ON (mine_id)
           mine_id, ST_Force2D(geom) AS geom, survey_date, source
    FROM spatial.working_pit ORDER BY mine_id, survey_date DESC
)
SELECT
    p.mine_id,
    m.mine_code,
    m.mine_name,
    p.survey_date,
    p.source,
    ROUND((ST_Area(p.geom::geography) / 10000)::numeric, 3) AS pit_ha,
    ROUND((ST_Area(ST_CollectionExtract(
        ST_Difference(p.geom, ST_Force2D(b.geom)), 3)::geography) / 10000)::numeric, 3)
                                                            AS beyond_ha,
    -- What share of the pit is outside the line. api/worklist.py states this
    -- next to the hectares and api/notices.py quotes it in the notice; the
    -- view did not expose it, so the PostGIS worklist rendered "—% of it
    -- outside the line" while the preview server showed the real figure.
    -- Nobody saw it until the two backends were run side by side.
    ROUND((100.0 * ST_Area(ST_CollectionExtract(
        ST_Difference(p.geom, ST_Force2D(b.geom)), 3)::geography)
        / NULLIF(ST_Area(p.geom::geography), 0))::numeric, 1)   AS pct_beyond,
    ST_CollectionExtract(ST_Difference(p.geom, ST_Force2D(b.geom)), 3) AS beyond_geom
FROM latest p
JOIN spatial.mine_boundary b ON b.mine_id = p.mine_id AND b.is_current
JOIN mine_master.mine m      ON m.id = p.mine_id
WHERE NOT ST_IsEmpty(ST_CollectionExtract(
    ST_Difference(p.geom, ST_Force2D(b.geom)), 3));

-- STRIPPING-RATIO ANOMALY.
-- Opencast coal cannot be won without moving the overburden above it. The
-- ratio of OB removed to coal produced is a physical property of the pit and
-- moves slowly. A sharp drop means the reported coal is not supported by the
-- rock actually moved — i.e. coal reported that was not mined here, or OB
-- under-reported. Either way it is worth an inspection, and unlike a black-box
-- score it states its own arithmetic.
CREATE OR REPLACE VIEW operations.v_stripping_anomaly AS
WITH ratios AS (
    SELECT p.mine_id, p.period_start,
           p.rom_tonne, p.ob_removed_cum,
           CASE WHEN p.rom_tonne > 0
                THEN p.ob_removed_cum / p.rom_tonne END AS sr
    FROM operations.production_period p
    JOIN mine_master.mine m ON m.id = p.mine_id
    WHERE m.mine_type IN ('Opencast','Mixed') AND p.ob_removed_cum > 0
),
stats AS (
    SELECT mine_id,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY sr) AS median_sr,
           count(*) AS n
    FROM ratios WHERE sr IS NOT NULL GROUP BY mine_id HAVING count(*) >= 6
)
SELECT r.mine_id, m.mine_code, m.mine_name, d.name AS district,
       r.period_start,
       ROUND(r.sr::numeric, 2)                        AS stripping_ratio,
       ROUND(s.median_sr::numeric, 2)                 AS median_ratio,
       ROUND((r.sr / NULLIF(s.median_sr, 0))::numeric, 2) AS ratio_of_median,
       r.rom_tonne,
       r.ob_removed_cum,
       -- coal the reported OB volume would support at the mine's own ratio
       ROUND((r.ob_removed_cum / NULLIF(s.median_sr, 0))::numeric, 2) AS implied_output_t,
       ROUND((r.rom_tonne - r.ob_removed_cum / NULLIF(s.median_sr, 0))::numeric, 2)
                                                      AS unexplained_output_t
FROM ratios r
JOIN stats s              ON s.mine_id = r.mine_id
JOIN mine_master.mine m   ON m.id = r.mine_id
JOIN mine_master.district d ON d.id = m.district_id
WHERE r.sr IS NOT NULL
  AND s.median_sr > 0
  AND r.sr < s.median_sr * 0.55;   -- ratio collapsed vs the mine's own norm

-- GRADE SLIPPAGE.
-- Royalty is ad valorem on the notified price of the DECLARED grade. If the
-- third-party analysed GCV lands in a higher band than declared, royalty was
-- short-levied — and the shortfall is computable to the rupee.
CREATE OR REPLACE VIEW revenue.v_grade_slippage AS
SELECT
    g.id                                          AS analysis_id,
    g.mine_id,
    m.mine_code,
    m.mine_name,
    d.name                                        AS district,
    g.sampled_on,
    dg.code                                       AS declared_grade,
    dg.quality_min || '-' || dg.quality_max       AS declared_band,
    g.assayed_value,
    ag.code                                       AS analysed_grade,
    dg.basic_price                                AS declared_price,
    ag.basic_price                                AS analysed_price,
    ROUND((ag.basic_price - dg.basic_price)::numeric, 2) AS price_gap_per_t,
    g.lab
FROM operations.grade_analysis g
JOIN mine_master.mine m       ON m.id = g.mine_id
JOIN mine_master.district d   ON d.id = m.district_id
JOIN mine_master.mineral_grade dg ON dg.id = g.declared_grade_id
-- The analysed band must belong to the SAME MINERAL as the declared one.
-- Without that constraint this joins every grade band in the table, and
-- "quality" is not one quantity: coal bands are kcal/kg in the thousands,
-- iron ore is % Fe, barytes is specific gravity around 4. A bare BETWEEN
-- can therefore price a shortfall against another mineral's notified rate,
-- in a view whose whole purpose is computing royalty owed. data/preview_server.py
-- has always looked bands up per mineral; this is the SQL catching up.
--
-- And the analysed band must be ONE band. Adjacent bands share an edge
-- (Barytes SG-4.0 is 4.00-4.20, SG-4.2+ is 4.20-4.50), so a plain BETWEEN
-- join matched an assay of exactly 4.2 to both, and the higher-priced one
-- produced a slippage row: mine MGP/OC/0047 was flagged twice for royalty
-- it did not owe. The rule, shared with api/grades.py: a value belongs to
-- the band it does not exceed, so at an edge the lowest quality_max wins.
JOIN LATERAL (
    SELECT b.*
    FROM mine_master.mineral_grade b
    WHERE b.mineral_id = dg.mineral_id
      AND g.assayed_value BETWEEN b.quality_min AND b.quality_max
    ORDER BY b.quality_max ASC
    LIMIT 1
) ag ON TRUE
WHERE ag.basic_price > dg.basic_price;

-- HOW A DEMAND IS COMPUTED. One definition, used by everything that raises
-- one: the seed generator fills revenue.royalty_demand straight from this
-- view, and so does POST /api/v1/revenue/demands/generate. The arithmetic
-- lived only inside data/generate_seed.py until the API needed it, and
-- copying it into a handler would have been DECISIONS.md D5 for the third
-- time -- the grade-band rule and the audit-chain verifier were both written
-- twice here, and both copies had drifted before anyone ran them together.
--
-- AD VALOREM, NOT A FLAT RATE. Coal royalty is a percentage of the notified
-- price of the DECLARED grade band, which is what makes grade slippage cost
-- money (see v_grade_slippage). Minerals charged per unit take the other
-- branch. DMF and NMET are percentages OF ROYALTY, not of value, so they
-- follow whichever branch applied; the cess is flat per tonne and rides on
-- quantity alone.
--
-- QUARTERLY, keyed on the quarter the production period starts in, and due
-- one month after the quarter closes.
CREATE OR REPLACE VIEW revenue.v_demand_basis AS
WITH q AS (
    SELECT
        p.mine_id,
        date_trunc('quarter', p.period_start)::date AS period_start,
        (date_trunc('quarter', p.period_start)
            + interval '3 months - 1 day')::date    AS period_end,
        SUM(p.rom_tonne)                            AS quantity_t,
        mg.grade_id,
        cg.basic_price,
        mn.royalty_basis, mn.royalty_pct, mn.royalty_rate,
        mn.dmf_pct, mn.nmet_pct, mn.cess_per_unit
    FROM operations.production_period p
    JOIN mine_master.mine m           ON m.id = p.mine_id
    JOIN mine_master.mineral mn       ON mn.id = m.mineral_id
    JOIN mine_master.mine_grade mg    ON mg.mine_id = p.mine_id AND mg.is_primary
    JOIN mine_master.mineral_grade cg ON cg.id = mg.grade_id
    GROUP BY p.mine_id, date_trunc('quarter', p.period_start), mg.grade_id,
             cg.basic_price, mn.royalty_basis, mn.royalty_pct, mn.royalty_rate,
             mn.dmf_pct, mn.nmet_pct, mn.cess_per_unit
), r AS (
    -- Royalty once, so the three figures that ride on it cannot disagree
    -- with it by a rounding step.
    SELECT q.*,
           CASE WHEN q.royalty_basis = 'ad_valorem'
                THEN q.quantity_t * q.basic_price * q.royalty_pct / 100.0
                ELSE q.quantity_t * q.royalty_rate END AS royalty_raw
    FROM q
)
SELECT
    mine_id, period_start, period_end, quantity_t, grade_id, basic_price,
    COALESCE(royalty_pct, 0)                            AS royalty_pct,
    ROUND(royalty_raw, 2)                               AS royalty_amount,
    ROUND(royalty_raw * dmf_pct  / 100.0, 2)            AS dmf_amount,
    ROUND(royalty_raw * nmet_pct / 100.0, 2)            AS nmet_amount,
    ROUND(quantity_t * cess_per_unit, 2)                AS cess_amount,
    ROUND(royalty_raw * (1 + dmf_pct / 100.0 + nmet_pct / 100.0)
          + quantity_t * cess_per_unit, 2)              AS total_due,
    (period_start + interval '4 months')::date          AS due_date
FROM r;

-- Per-mine outstanding across all revenue heads.
CREATE OR REPLACE VIEW revenue.v_outstanding AS
SELECT
    d.mine_id,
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
GROUP BY d.mine_id;

-- Despatch reconciliation. Closing stock must equal opening stock plus
-- production minus despatch. It rarely does exactly; the question is by how
-- much, and whether the gap is drifting one way.
CREATE OR REPLACE VIEW operations.v_despatch_reconciliation AS
WITH desp AS (
    SELECT mine_id, date_trunc('month', despatch_date)::date AS period_start,
           SUM(quantity_t) AS despatched_t
    FROM operations.despatch GROUP BY 1, 2
)
SELECT
    p.mine_id,
    m.mine_code,
    m.mine_name,
    p.period_start,
    p.rom_tonne,
    COALESCE(d.despatched_t, 0)                          AS despatched_t,
    LAG(p.closing_stock_t) OVER (PARTITION BY p.mine_id ORDER BY p.period_start)
                                                         AS opening_stock_t,
    p.closing_stock_t,
    ROUND((
        COALESCE(LAG(p.closing_stock_t) OVER (PARTITION BY p.mine_id ORDER BY p.period_start), 0)
        + p.rom_tonne
        - COALESCE(d.despatched_t, 0)
        - p.closing_stock_t
    )::numeric, 2)                                       AS unreconciled_t
FROM operations.production_period p
JOIN mine_master.mine m ON m.id = p.mine_id
LEFT JOIN desp d ON d.mine_id = p.mine_id AND d.period_start = p.period_start;

-- =====================================================================
-- exploration — prospectivity, not regulation
--
-- Everything above this line describes mines that EXIST. This schema
-- describes ground that might be worth mining: exploration boreholes and the
-- blocks delineated from them. It is deliberately separate, because the two
-- answer different questions and are owned by different people — the
-- regulator holds lease data, the geological survey holds drilling data.
--
-- The unit of truth here is the BOREHOLE. A prospect block is an
-- interpretation drawn over boreholes; the boreholes are the measurement.
-- Any resource figure must trace back to them, and to how densely they were
-- drilled, or it is a guess with a decimal point on it.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS exploration;

CREATE TABLE exploration.prospect_block (
    id             SERIAL PRIMARY KEY,
    block_code     TEXT NOT NULL UNIQUE,
    name           TEXT NOT NULL,
    geom           GEOMETRY(Polygon, 4326) NOT NULL,
    -- Which mineral this ground is prospective FOR. Without it every block
    -- gets scored against coal's density and stripping thresholds, and a
    -- chromite prospect comes back as a coal verdict.
    mineral_id     INT REFERENCES mine_master.mineral(id),
    area_id        INT REFERENCES mine_master.area(id),
    district_id    INT REFERENCES mine_master.district(id),
    delineated_on  DATE,
    source         TEXT,                    -- GSI / CMPDI / state DGM
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_pblock_geom ON exploration.prospect_block USING gist (geom);

CREATE TABLE exploration.borehole (
    id             SERIAL PRIMARY KEY,
    bh_code        TEXT NOT NULL UNIQUE,
    block_id       INT REFERENCES exploration.prospect_block(id),
    geom           GEOMETRY(Point, 4326) NOT NULL,
    collar_rl_m    NUMERIC(7,2),            -- reduced level of the collar
    total_depth_m  NUMERIC(7,2) NOT NULL,
    drilled_on     DATE,
    agency         TEXT,
    mineralised   BOOLEAN NOT NULL DEFAULT true,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_bh_geom  ON exploration.borehole USING gist (geom);
CREATE INDEX idx_bh_block ON exploration.borehole(block_id);

-- One row per seam intersected by one borehole. Thickness and depth here are
-- measurements, not estimates; everything downstream is arithmetic on them.
CREATE TABLE exploration.borehole_seam (
    id             SERIAL PRIMARY KEY,
    borehole_id    INT NOT NULL REFERENCES exploration.borehole(id) ON DELETE CASCADE,
    seam_name      TEXT NOT NULL,
    from_depth_m   NUMERIC(7,2) NOT NULL,
    to_depth_m     NUMERIC(7,2) NOT NULL,
    thickness_m    NUMERIC(6,2) NOT NULL CHECK (thickness_m > 0),
    gcv            INT,                     -- kcal/kg, as analysed on core
    grade_id       INT REFERENCES mine_master.mineral_grade(id),
    workable       BOOLEAN NOT NULL DEFAULT true,
    CHECK (to_depth_m > from_depth_m)
);

CREATE INDEX idx_bhseam_bh ON exploration.borehole_seam(borehole_id);

-- Per-borehole rollup. `net_thickness_m` is the sum of workable seam thicknesses;
-- a borehole that hit 40 m of rock and 0.4 m of coal is not a coal borehole,
-- and the distinction has to survive into every downstream number.
CREATE OR REPLACE VIEW exploration.v_borehole_summary AS
SELECT
    b.id                                              AS borehole_id,
    b.bh_code,
    b.block_id,
    b.geom,
    b.total_depth_m,
    count(s.id) FILTER (WHERE s.workable)             AS workable_seams,
    COALESCE(SUM(s.thickness_m) FILTER (WHERE s.workable), 0)  AS net_thickness_m,
    MIN(s.from_depth_m) FILTER (WHERE s.workable)     AS first_seam_depth_m,
    MAX(s.to_depth_m) FILTER (WHERE s.workable)       AS last_seam_depth_m,
    -- thickness-weighted calorific value: a thin rich seam must not outvote a
    -- thick poor one, because tonnage is what gets sold
    ROUND((SUM(s.gcv * s.thickness_m) FILTER (WHERE s.workable)
           / NULLIF(SUM(s.thickness_m) FILTER (WHERE s.workable), 0))::numeric, 0)
                                                      AS weighted_quality
FROM exploration.borehole b
LEFT JOIN exploration.borehole_seam s ON s.borehole_id = b.id
GROUP BY b.id, b.bh_code, b.block_id, b.geom, b.total_depth_m;

-- CHANGE DETECTION.
--
-- Output of the imagery pipeline: polygons of ground where the vegetation
-- index fell between two dates by more than the threshold, after the scene-wide
-- seasonal offset was removed. One row per mine per date pair.
--
-- The parameters are stored WITH the result on purpose. A change polygon
-- without the threshold and the scene correction that produced it is an
-- assertion; with them it is a measurement somebody else can reproduce or
-- dispute.
CREATE TABLE spatial.change_detection (
    id                  SERIAL PRIMARY KEY,
    mine_id             INT NOT NULL REFERENCES mine_master.mine(id),
    geom                GEOMETRY(Geometry, 4326) NOT NULL,
    from_date           DATE NOT NULL,
    to_date             DATE NOT NULL,
    sensor              TEXT NOT NULL,
    index_used          TEXT NOT NULL,          -- NDVI / NDBI / BSI
    threshold           NUMERIC(6,3) NOT NULL,  -- index fall that counts as change
    scene_shift         NUMERIC(7,4),           -- seasonal offset removed first
    changed_pixels      INT,
    change_ha           NUMERIC(12,3) NOT NULL,
    outside_boundary_ha NUMERIC(12,3) NOT NULL DEFAULT 0,
    detected_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (to_date > from_date)
);

CREATE INDEX idx_change_geom ON spatial.change_detection USING gist (geom);
CREATE INDEX idx_change_mine ON spatial.change_detection(mine_id, to_date DESC);

-- New ground broken outside the sanctioned boundary between two dates.
-- This is the automated form of the swipe tool: the same comparison, made by
-- arithmetic on reflectance rather than by eye, over every mine at once.
CREATE OR REPLACE VIEW spatial.v_change_alert AS
SELECT
    c.id                                          AS detection_id,
    c.mine_id,
    m.mine_code,
    m.mine_name,
    d.name                                        AS district,
    c.from_date,
    c.to_date,
    (c.to_date - c.from_date)                     AS interval_days,
    c.sensor,
    c.index_used,
    c.threshold,
    c.scene_shift,
    c.change_ha,
    c.outside_boundary_ha,
    ROUND((100.0 * c.outside_boundary_ha / NULLIF(c.change_ha, 0))::numeric, 1)
                                                  AS pct_outside,
    ST_CollectionExtract(
        ST_Difference(c.geom, ST_Force2D(b.geom)), 3) AS outside_geom
FROM spatial.change_detection c
JOIN mine_master.mine m     ON m.id = c.mine_id
JOIN mine_master.district d ON d.id = m.district_id
JOIN spatial.mine_boundary b ON b.mine_id = c.mine_id AND b.is_current
WHERE c.outside_boundary_ha > 0.01;

-- VOLUMETRIC RECONCILIATION.
--
-- The stripping-ratio check tests the monthly returns against themselves. This
-- one tests them against the ground: the surveyed void is a physical fact, and
-- everything taken out of it was either coal or overburden. If the hole is
-- bigger than the returns account for, material left the site unrecorded.
--
-- Two independent lines of evidence on the same fraud, from two different
-- sources - a return can be written to be self-consistent, but it then has to
-- agree with a survey nobody in the mine office controls.
CREATE OR REPLACE VIEW spatial.v_volumetric_reconciliation AS
WITH latest AS (
    SELECT DISTINCT ON (mine_id)
           mine_id, geom, survey_date, source, surface_rl_m, mean_depth_m
    FROM spatial.working_pit ORDER BY mine_id, survey_date DESC
),
returns AS (
    SELECT mine_id,
           SUM(ob_removed_cum)                AS ob_cum,
           SUM(rom_tonne)                AS coal_t
    FROM operations.production_period GROUP BY mine_id
)
SELECT
    l.mine_id,
    m.mine_code,
    m.mine_name,
    d.name                                                        AS district,
    l.survey_date,
    l.source,
    ROUND((ST_Area(ST_Force2D(l.geom)::geography) / 10000)::numeric, 2) AS pit_ha,
    l.mean_depth_m,
    -- Surveyed void: plan area times mean depth.
    ROUND((ST_Area(ST_Force2D(l.geom)::geography) * l.mean_depth_m
           / 1000000.0)::numeric, 3)                              AS surveyed_mcum,
    ROUND((r.ob_cum / 1000000.0)::numeric, 3)                     AS reported_ob_mcum,
    -- The mineral occupies volume too. A tonne in situ is 1/density cubic
    -- metres, and leaving it out would make every pit look over-excavated.
    -- Density comes from the mineral, not a coal constant: iron ore is 2.9,
    -- coal 1.35, and using one for the other is a 2x error in the answer.
    ROUND((r.coal_t / mn.density_t_per_m3 / 1000000.0)::numeric, 3) AS material_void_mcum,
    ROUND(((r.ob_cum + r.coal_t / mn.density_t_per_m3) / 1000000.0)::numeric, 3)
                                                                   AS accounted_mcum,
    ROUND(((ST_Area(ST_Force2D(l.geom)::geography) * l.mean_depth_m
            - (r.ob_cum + r.coal_t / mn.density_t_per_m3)) / 1000000.0)::numeric, 3)
                                                                  AS unaccounted_mcum,
    ROUND((ST_Area(ST_Force2D(l.geom)::geography) * l.mean_depth_m
           / NULLIF(r.ob_cum + r.coal_t / mn.density_t_per_m3, 0))::numeric, 2)
                                                                  AS ratio_surveyed_to_accounted
FROM latest l
JOIN returns r              ON r.mine_id = l.mine_id
JOIN mine_master.mine m     ON m.id = l.mine_id
JOIN mine_master.mineral mn ON mn.id = m.mineral_id
JOIN mine_master.district d ON d.id = m.district_id
WHERE l.mean_depth_m IS NOT NULL AND r.ob_cum > 0;
