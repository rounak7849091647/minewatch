-- =====================================================================
-- Phase 1 · server-side scope and audit integrity
--
-- Phase 0 left two things the platform cannot ship with:
--
--   1. Jurisdiction was a drop-down in the browser. The API served every
--      district's rows to anyone who asked, so a Field Officer's limits were
--      a filter on the screen, not a boundary on the data.
--   2. governance.audit_log was hash-chained but editable: a retro-edit was
--      detectable and nothing stopped it. The comment said "append-only. No
--      UPDATE/DELETE grants in production" -- a sentence, not a grant.
--
-- This file fixes both in the database, so a service that forgets its WHERE
-- clause still cannot read another district, and a row that has been written
-- to the audit log cannot be changed by the application at all.
--
-- HOW IT LANDS WITHOUT BREAKING TODAY'S API. Row-level security does not
-- apply to a table's owner unless the table is FORCEd, and every table here
-- is owned by the database user the current API connects as. So the policies
-- below are inert for the existing connection and bind to a new, separate
-- role -- minewatch_app -- which is what the services will use once they
-- carry a verified token (phase 1) and what the Spring Boot services will use
-- from the start (phase 2). Switching the API to that role is a one-line DSN
-- change, and it is the change that turns this file on.
--
-- Applied after 01_schema.sql, 02_seed.sql and 03_change_detection.sql.
-- Verified by data/check_security.py, which runs in CI against real PostGIS.
-- =====================================================================

-- ---------------------------------------------------------------------
-- The application role. Reads everything it is entitled to; writes only
-- the audit log. No UPDATE or DELETE anywhere, on any table.
--
-- THE ROLE IS CREATED ELSEWHERE, deliberately. This file used to run
-- `CREATE ROLE minewatch_app LOGIN PASSWORD 'app'`, with a comment saying
-- production injected the password at deploy — which was not true of
-- anything, because the literal was right there and went into git with
-- everything else.
--
-- `db/00_app_role.sh` creates it instead, reading MINEWATCH_APP_PASSWORD from
-- the environment, and runs first because initdb.d applies files in filename
-- order. A .sql file in that directory cannot read the environment at all, so
-- a password here is a password in the repository.
--
-- This block now only checks. Failing here is the right outcome: granting
-- read access across seven schemas to a role whose password nobody chose is
-- the mistake worth stopping.
-- ---------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'minewatch_app') THEN
        RAISE EXCEPTION
            'role minewatch_app does not exist. db/00_app_role.sh creates it '
            'from MINEWATCH_APP_PASSWORD and must run before this file; '
            'applying the schema by hand needs it run by hand too.';
    END IF;
END
$$;

GRANT USAGE ON SCHEMA mine_master, spatial, operations, revenue,
                      documents, governance, exploration TO minewatch_app;

GRANT SELECT ON ALL TABLES IN SCHEMA mine_master, spatial, operations,
                                     revenue, documents, exploration TO minewatch_app;
GRANT SELECT ON governance.app_role, governance.app_user TO minewatch_app;

-- The one thing it may write.
GRANT INSERT, SELECT ON governance.audit_log TO minewatch_app;
GRANT USAGE, SELECT ON SEQUENCE governance.audit_log_id_seq TO minewatch_app;

-- Anything added later is readable by default, so a new table does not
-- silently become invisible to the application.
ALTER DEFAULT PRIVILEGES IN SCHEMA mine_master, spatial, operations, revenue,
                                   documents, exploration
    GRANT SELECT ON TABLES TO minewatch_app;

-- ---------------------------------------------------------------------
-- The session's claims.
--
-- A service sets these once per connection, from the verified token, before
-- it runs anything:
--
--     SET LOCAL app.scope        = 'all';        -- or 'district'
--     SET LOCAL app.district_ids = '3,7';        -- empty when scope = all
--     SET LOCAL app.sensitive    = 'true';       -- may see subsidence, eco zones
--
-- SET LOCAL ties them to the transaction, so a pooled connection cannot leak
-- one officer's scope into the next officer's query. An unset scope means no
-- claims were presented, and the policies below then allow nothing: the safe
-- direction for a bug to fail in.
-- ---------------------------------------------------------------------
CREATE OR REPLACE FUNCTION governance.current_scope() RETURNS TEXT
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(NULLIF(current_setting('app.scope', true), ''), 'none');
$$;

CREATE OR REPLACE FUNCTION governance.current_districts() RETURNS INT[]
LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN COALESCE(current_setting('app.district_ids', true), '') = '' THEN '{}'::INT[]
        ELSE string_to_array(current_setting('app.district_ids', true), ',')::INT[]
    END;
$$;

CREATE OR REPLACE FUNCTION governance.sensitive_ok() RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(current_setting('app.sensitive', true), 'false') = 'true';
$$;

CREATE OR REPLACE FUNCTION governance.in_scope(district INT) RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    SELECT governance.current_scope() = 'all'
        OR district = ANY (governance.current_districts());
$$;

-- Mine-keyed tables ask this. SECURITY DEFINER because it reads
-- mine_master.mine, which is itself under a policy: a policy that queries a
-- policed table through an invoker-rights function recurses. Owned by the
-- schema owner, who is not subject to RLS, so the lookup resolves once.
CREATE OR REPLACE FUNCTION governance.mine_in_scope(mine INT) RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER AS $$
    SELECT EXISTS (
        SELECT 1 FROM mine_master.mine m
        WHERE m.id = mine AND governance.in_scope(m.district_id)
    );
$$;
REVOKE ALL ON FUNCTION governance.mine_in_scope(INT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION governance.mine_in_scope(INT) TO minewatch_app;

-- ---------------------------------------------------------------------
-- Policies. One per table, all read-only: minewatch_app has no write grant,
-- so a USING clause is the whole story.
-- ---------------------------------------------------------------------

-- The hub.
ALTER TABLE mine_master.mine ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS mine_scope ON mine_master.mine;
CREATE POLICY mine_scope ON mine_master.mine FOR SELECT
    USING (governance.in_scope(district_id));

-- Everything keyed to a mine, through the mine's district.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'mine_master.mine_grade', 'mine_master.mine_status_history',
        'spatial.mine_boundary', 'spatial.working_pit', 'spatial.ore_seam',
        'spatial.ob_dump', 'spatial.forest_diversion', 'spatial.dgps_survey',
        'spatial.change_detection',
        'operations.production_period', 'operations.grade_analysis',
        'operations.despatch', 'operations.safety_incident',
        'revenue.royalty_demand', 'revenue.penalty',
        'documents.document'
    ] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS scope_by_mine ON %s', t);
        EXECUTE format(
            'CREATE POLICY scope_by_mine ON %s FOR SELECT '
            'USING (governance.mine_in_scope(mine_id))', t);
    END LOOP;
END
$$;

-- Subsidence zones carry information about people's houses: in scope AND
-- cleared for sensitive layers.
ALTER TABLE spatial.subsidence_zone ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scope_by_mine_sensitive ON spatial.subsidence_zone;
CREATE POLICY scope_by_mine_sensitive ON spatial.subsidence_zone FOR SELECT
    USING (governance.mine_in_scope(mine_id) AND governance.sensitive_ok());

-- Reference layers have no mine. The sensitive ones need clearance; the rest
-- (forest, water, habitation outlines) are visible to any authenticated role.
ALTER TABLE spatial.reference_layer ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sensitive_only_with_clearance ON spatial.reference_layer;
CREATE POLICY sensitive_only_with_clearance ON spatial.reference_layer FOR SELECT
    USING (governance.current_scope() <> 'none'
           AND (NOT is_sensitive OR governance.sensitive_ok()));

-- Children reached through a parent. Without these a page of a document
-- outside the officer's districts is still selectable directly, which is the
-- same leak one level down.
ALTER TABLE revenue.payment ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scope_by_demand ON revenue.payment;
CREATE POLICY scope_by_demand ON revenue.payment FOR SELECT
    USING (EXISTS (SELECT 1 FROM revenue.royalty_demand d
                    WHERE d.id = demand_id AND governance.mine_in_scope(d.mine_id)));

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['documents.document_page', 'documents.extracted_field'] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS scope_by_document ON %s', t);
        EXECUTE format(
            'CREATE POLICY scope_by_document ON %s FOR SELECT USING (EXISTS ('
            '  SELECT 1 FROM documents.document d '
            '   WHERE d.id = document_id AND governance.mine_in_scope(d.mine_id)))', t);
    END LOOP;
END
$$;

-- Exploration is ground that is not a mine yet: no jurisdiction to apply, but
-- it still requires a session that presented claims.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['exploration.prospect_block', 'exploration.borehole',
                             'exploration.borehole_seam'] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS authenticated_only ON %s', t);
        EXECUTE format(
            'CREATE POLICY authenticated_only ON %s FOR SELECT '
            'USING (governance.current_scope() <> ''none'')', t);
    END LOOP;
END
$$;

-- ---------------------------------------------------------------------
-- THE VIEWS HAVE TO ASK AS THE CALLER, NOT AS THEIR OWNER.
--
-- This is the hole that would have made everything above decorative. A view
-- reads its underlying tables with the privileges -- and the row-level
-- policies -- of the view's OWNER, not of the session querying it. Every view
-- here is owned by the same superuser that owns the tables, so a Field
-- Officer selecting spatial.v_forest_violation would have been served every
-- district's violations while spatial.forest_violation itself sat correctly
-- locked. Fourteen views, and each one backs an endpoint: the whole analysis
-- surface leaking, underneath policies that test green.
--
-- security_invoker (PostgreSQL 15+) makes a view read as its caller, so the
-- policies apply to it. Set on every view in the application schemas, by
-- loop, so one added later is covered without anyone remembering this file.
-- ---------------------------------------------------------------------
DO $v$
DECLARE v RECORD;
BEGIN
    FOR v IN
        SELECT schemaname, viewname FROM pg_views
        WHERE schemaname IN ('mine_master','spatial','operations','revenue',
                             'documents','governance','exploration')
    LOOP
        EXECUTE format('ALTER VIEW %I.%I SET (security_invoker = true)',
                       v.schemaname, v.viewname);
    END LOOP;
END
$v$;

-- ---------------------------------------------------------------------
-- Audit log: append-only for real.
-- ---------------------------------------------------------------------
REVOKE UPDATE, DELETE, TRUNCATE ON governance.audit_log FROM PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE ON governance.audit_log FROM minewatch_app;

-- A grant can be re-granted by mistake; this cannot be undone by a GRANT.
-- It also stops the owner, which the grants above do not.
CREATE OR REPLACE FUNCTION governance.reject_audit_change() RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION
        'governance.audit_log is append-only: % on row % refused',
        TG_OP, COALESCE(OLD.id::text, '?');
END;
$$;

DROP TRIGGER IF EXISTS trg_audit_append_only ON governance.audit_log;
CREATE TRIGGER trg_audit_append_only
    BEFORE UPDATE OR DELETE ON governance.audit_log
    FOR EACH ROW EXECUTE FUNCTION governance.reject_audit_change();

-- Recompute the chain and report the first row that does not match. Returns
-- no rows when the chain is intact. Served read-only as /api/v1/audit/verify.
CREATE OR REPLACE FUNCTION governance.verify_audit_chain()
RETURNS TABLE (broken_id BIGINT, reason TEXT)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    r          RECORD;
    expect     TEXT := repeat('0', 64);
    computed   TEXT;
BEGIN
    FOR r IN SELECT * FROM governance.audit_log ORDER BY id LOOP
        IF r.prev_hash IS DISTINCT FROM expect THEN
            broken_id := r.id;
            reason := 'prev_hash does not match the previous row';
            RETURN NEXT;
            RETURN;
        END IF;
        computed := encode(digest(
            r.prev_hash || r.actor || r.action || r.entity ||
            COALESCE(r.entity_id,'') || COALESCE(r.after_value::text,'') ||
            r.occurred_at::text, 'sha256'), 'hex');
        IF computed IS DISTINCT FROM r.row_hash THEN
            broken_id := r.id;
            reason := 'row_hash does not match the row contents';
            RETURN NEXT;
            RETURN;
        END IF;
        expect := r.row_hash;
    END LOOP;
END;
$$;
GRANT EXECUTE ON FUNCTION governance.verify_audit_chain() TO minewatch_app;
