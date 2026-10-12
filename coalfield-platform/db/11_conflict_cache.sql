-- =====================================================================
-- the protected-conflict cache — DECISIONS.md D17
--
-- Applied after 10_spatial_indexes.sql.
--
-- THE PROBLEM, MEASURED. spatial.v_protected_conflict joins 140 boundaries
-- against 87 reference layers with ST_DWithin on geography. As the owner it
-- takes 40 ms, because 10_spatial_indexes.sql gave the planner an index on
-- that exact expression. As minewatch_app it takes 1,350 ms, and on CI-class
-- hardware /analytics/risk-watchlist -- which fuses this view with seven
-- others -- reached 16.6 s at p95.
--
-- WHY RLS COSTS SO MUCH HERE, precisely. Row-level security makes a policed
-- relation a security barrier: a qual from the query may only be evaluated
-- before the policy's own qual if it is LEAKPROOF, because a leaky function
-- could reveal the contents of a row the caller may not see, through an
-- error message. ST_DWithin is not marked leakproof, so it cannot be pushed
-- down, so it cannot drive an index scan, so the planner falls back to a
-- nested loop over all 12,180 pairs. Nothing is wrong with the policies and
-- nothing is wrong with the index; they cannot be used together.
--
-- WHAT THIS DOES INSTEAD. The spatial work is done ONCE, by the owner, who
-- is not subject to RLS and therefore does get the index. The result is a
-- materialized view. Jurisdiction is then applied to those few dozen rows
-- rather than to twelve thousand candidate pairs.
--
-- AND THE SECURITY MOVES INTO A FUNCTION, WHICH IS THE PART TO READ
-- CAREFULLY. A materialized view cannot carry row-level security --
-- PostgreSQL does not support it -- so the cache is NOT granted to
-- minewatch_app at all, and the only way to it is a SECURITY DEFINER
-- function that reapplies both rules the policies were enforcing:
--
--     district scope   governance.mine_in_scope(mine_id)
--     clearance        a conflict with an eco-sensitive layer needs it
--
-- Those two lines are now the whole protection for this view. If they are
-- wrong, every district sees every conflict. data/check_security.py asserts
-- both against the live database, which is the only reason this is an
-- acceptable trade.
--
-- THE OWNER NOW SEES NOTHING HERE EITHER, AND THAT IS NOT A DEFECT. The
-- function checks current_scope() like the policies did, and a psql session
-- that has set no claims has no scope -- so `SELECT count(*) FROM
-- spatial.v_protected_conflict` as coal returns 0, where before it returned
-- all 69 because the owner bypasses RLS. CI's "views actually resolve" step
-- prints that 0 and it is correct. api/main.py's db() states the principle:
-- a connection that does not present its claims reads nothing, because the
-- safe failure is an empty result rather than somebody else's districts.
-- This now applies to the owner as well, which is more consistent than what
-- it replaced. To inspect the data by hand, set the claims first:
--
--     SELECT set_config('app.scope','all',false),
--            set_config('app.sensitive','true',false);
--
-- STALENESS IS CARRIED, NOT HIDDEN. The cache is as old as its last refresh,
-- and `computed_at` rides on every row so the API can say so. A proximity
-- figure that is quietly three weeks old is worse than a slow one.
-- =====================================================================

DROP MATERIALIZED VIEW IF EXISTS spatial.mv_protected_conflict CASCADE;

CREATE MATERIALIZED VIEW spatial.mv_protected_conflict AS
SELECT
    b.mine_id,
    m.mine_code,
    m.mine_name,
    r.layer_type,
    r.name                                       AS reference_name,
    -- Carried so the accessor can apply the clearance rule. It is the same
    -- column spatial.reference_layer's own policy tests.
    r.is_sensitive,
    ST_Intersects(b.geom, r.geom)                AS intersects,
    ROUND(ST_Distance(ST_Force2D(b.geom)::geography, r.geom::geography)::numeric, 1)
                                                 AS distance_m,
    ROUND((ST_Area(ST_CollectionExtract(
        ST_Intersection(ST_Force2D(b.geom), r.geom), 3)::geography) / 10000)::numeric, 4)
                                                 AS encroach_ha,
    now()                                        AS computed_at
FROM spatial.mine_boundary b
JOIN mine_master.mine m ON m.id = b.mine_id
JOIN spatial.reference_layer r
  ON r.layer_type IN ('forest','eco_sensitive','water_body','habitation')
 AND ST_DWithin(b.geom::geography, r.geom::geography, 1500)
WHERE b.is_current;

CREATE INDEX IF NOT EXISTS mv_protected_conflict_mine_idx
    ON spatial.mv_protected_conflict (mine_id);
CREATE INDEX IF NOT EXISTS mv_protected_conflict_sensitive_idx
    ON spatial.mv_protected_conflict (is_sensitive);


-- THE ONLY WAY IN, AND THE REVOKE IS NOT OPTIONAL.
--
-- 04_security.sql carries ALTER DEFAULT PRIVILEGES ... GRANT SELECT ON TABLES
-- for this schema, so that "anything added later is readable by default and a
-- new table does not silently become invisible to the application". A
-- materialized view is a table for that purpose. The cache was therefore
-- granted to minewatch_app the moment it was created, and a direct SELECT
-- returned all 69 rows with no jurisdiction applied -- measured, not feared.
--
-- A rule written to prevent one silent failure caused another. The revoke
-- below is the whole reason the function beneath it means anything, and
-- data/check_security.py asserts the cache stays unreadable.
CREATE OR REPLACE FUNCTION spatial.protected_conflicts()
RETURNS TABLE (
    mine_id        INT,
    mine_code      TEXT,
    mine_name      TEXT,
    layer_type     TEXT,
    reference_name TEXT,
    intersects     BOOLEAN,
    distance_m     NUMERIC,
    encroach_ha    NUMERIC,
    computed_at    TIMESTAMPTZ
)
LANGUAGE sql STABLE SECURITY DEFINER AS $$
    SELECT c.mine_id, c.mine_code, c.mine_name, c.layer_type,
           c.reference_name, c.intersects, c.distance_m, c.encroach_ha,
           c.computed_at
    FROM spatial.mv_protected_conflict c
    -- The two rules spatial.mine_boundary's and spatial.reference_layer's
    -- policies were enforcing before the join was cached. Both, not either:
    -- dropping the second would show an uncleared officer exactly where the
    -- eco-sensitive zones are, by reporting their distance from a mine.
    WHERE governance.current_scope() <> 'none'
      AND governance.mine_in_scope(c.mine_id)
      AND (NOT c.is_sensitive OR governance.sensitive_ok());
$$;

REVOKE ALL ON spatial.mv_protected_conflict FROM PUBLIC;
REVOKE ALL ON spatial.mv_protected_conflict FROM minewatch_app;

REVOKE ALL ON FUNCTION spatial.protected_conflicts() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION spatial.protected_conflicts() TO minewatch_app;


-- The view keeps its name and its shape, so nothing downstream changes.
-- security_invoker is irrelevant here and harmless: the function above is
-- what decides, and it runs as its owner whatever the view says.
CREATE OR REPLACE VIEW spatial.v_protected_conflict AS
    SELECT * FROM spatial.protected_conflicts();

GRANT SELECT ON spatial.v_protected_conflict TO minewatch_app;

-- security_invoker, like every other view in these schemas. It decides
-- nothing here -- the SECURITY DEFINER function above does -- but
-- 04_security.sql sets it by loop on every view and data/check_security.py
-- asserts it on every view, and that assertion caught this file: CREATE OR
-- REPLACE VIEW drops the option. An exemption would weaken a rule that
-- already caught one real leak, to save a line.
ALTER VIEW spatial.v_protected_conflict SET (security_invoker = true);


-- Refreshing. Boundaries are revised and reference layers are re-imported;
-- neither happens often, and both make this cache wrong until it is rebuilt.
CREATE OR REPLACE FUNCTION spatial.refresh_conflicts()
RETURNS TIMESTAMPTZ LANGUAGE plpgsql AS $$
BEGIN
    REFRESH MATERIALIZED VIEW spatial.mv_protected_conflict;
    RETURN (SELECT max(computed_at) FROM spatial.mv_protected_conflict);
END;
$$;

COMMENT ON FUNCTION spatial.refresh_conflicts() IS
    'Rebuild the protected-conflict cache. Run after boundaries or reference '
    'layers change; every row carries computed_at so the API can report how '
    'old the answer is.';
