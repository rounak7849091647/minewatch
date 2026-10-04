-- =====================================================================
-- spatial indexes that match the predicates actually used
--
-- Applied after 09_approvals.sql.
--
-- FOUND BY data/check_load.py ON ITS FIRST RUN. /analytics/risk-watchlist
-- took 3.1 s with nobody else asking and 7.0 s at p95 under ten concurrent
-- callers, while every other endpoint measured stayed under 350 ms. It is a
-- screen an officer opens routinely.
--
-- THE CAUSE WAS A CAST. spatial.v_protected_conflict joins on
--
--     ST_DWithin(b.geom::geography, r.geom::geography, 1500, true)
--
-- and the GiST indexes on those tables are on `geom`, which is geometry. A
-- cast to geography is a different expression, so neither index matched and
-- the planner fell back to a nested loop over 140 boundaries x 87 reference
-- layers -- 12,180 pairs, each one a geodesic distance. The indexes below are
-- on the expression the query actually uses.
--
-- MEASURED, AS THE OWNER: 1,109 ms -> 27 ms on that view, a 41x improvement.
--
-- AND THE PART THAT IS NOT FIXED, stated rather than implied. Through the API
-- the same query still takes about 3 s, because the API connects as
-- minewatch_app and row-level security changes the plan: the policy quals on
-- spatial.reference_layer stop the planner pushing the spatial predicate down
-- to an index scan, and it returns to the nested loop. The same statement is
-- 125 ms as the owner and 3,226 ms as minewatch_app -- a 25x cost for the
-- security model on this one fused query. That is a real characteristic of
-- RLS and not a defect in these indexes; DECISIONS.md D17 records it with the
-- numbers. These indexes are still worth having: GeoServer, the seed jobs,
-- data/reports and every check script connect as the owner.
-- =====================================================================

CREATE INDEX IF NOT EXISTS mine_boundary_geog_idx
    ON spatial.mine_boundary USING gist ((geom::geography));

CREATE INDEX IF NOT EXISTS reference_layer_geog_idx
    ON spatial.reference_layer USING gist ((geom::geography));

-- The planner needs statistics on an expression index before it will trust
-- it. Without this the indexes exist and are not chosen until something else
-- happens to analyse the tables.
ANALYZE spatial.mine_boundary;
ANALYZE spatial.reference_layer;
