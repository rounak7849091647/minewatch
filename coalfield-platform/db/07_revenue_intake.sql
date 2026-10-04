-- =====================================================================
-- production returns and revenue — the system of record starts recording
--
-- Applied after 06_document_intake.sql.
--
-- WHAT THIS MAKES POSSIBLE. Until now operations.production_period,
-- operations.despatch, revenue.royalty_demand and revenue.payment were
-- seeded and read-only: the platform could compute a stripping anomaly, a
-- grade slippage and an outstanding balance over figures nobody could file.
-- A mining department's system is a register before it is an analysis tool.
--
-- THE ARITHMETIC IS NOT HERE. revenue.v_demand_basis in 01_schema.sql is the
-- one definition of what a quarter owes, and both the seed generator and
-- POST /api/v1/revenue/demands/generate insert straight from it. This file
-- grants and polices; it computes nothing, so there is nothing here to drift.
--
-- INSERT ONLY, EVERYWHERE. A return that has been filed is a filing: it is
-- corrected by a later record, never edited, which is what makes
-- v_despatch_reconciliation's drift meaningful and what lets an officer say
-- what the operator declared on a date rather than what the row says today.
-- The same reasoning as 06, and the same shape: no UPDATE, no DELETE, and
-- triggers behind the missing grants because the owner runs migrations and
-- a grant can be re-granted by mistake.
-- =====================================================================

-- operations.despatch is deliberately NOT granted. Its policy and its
-- trigger are below, so adding the route is a handler and nothing else, but
-- a privilege that no code uses is a privilege nobody is watching.
GRANT INSERT ON operations.production_period,
                revenue.royalty_demand, revenue.payment
    TO minewatch_app;

GRANT USAGE, SELECT ON SEQUENCE operations.production_period_id_seq,
                                revenue.royalty_demand_id_seq,
                                revenue.payment_id_seq
    TO minewatch_app;

GRANT SELECT ON revenue.v_demand_basis TO minewatch_app;


-- File into your own districts, and no others. Without an INSERT policy a
-- table with row-level security enabled refuses every insert; with the wrong
-- one an officer files another district's production and cannot then see it.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['operations.production_period',
                             'operations.despatch',
                             'revenue.royalty_demand'] LOOP
        EXECUTE format('DROP POLICY IF EXISTS file_in_scope ON %s', t);
        EXECUTE format(
            'CREATE POLICY file_in_scope ON %s FOR INSERT '
            'WITH CHECK (governance.mine_in_scope(mine_id))', t);
    END LOOP;
END
$$;

-- A payment has no mine of its own; it reaches one through its demand,
-- exactly as the SELECT policy in 04_security.sql does.
DROP POLICY IF EXISTS pay_in_scope ON revenue.payment;
CREATE POLICY pay_in_scope ON revenue.payment FOR INSERT
    WITH CHECK (EXISTS (SELECT 1 FROM revenue.royalty_demand d
                         WHERE d.id = demand_id
                           AND governance.mine_in_scope(d.mine_id)));


-- Filed is filed. governance.refuse_rewrite() is the one refusal, created in
-- 06_document_intake.sql and used by the repository too; TG_TABLE_SCHEMA
-- makes it name whichever table was touched.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['operations.production_period',
                             'operations.despatch',
                             'revenue.royalty_demand',
                             'revenue.payment'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_filed_append_only ON %s', t);
        EXECUTE format(
            'CREATE TRIGGER trg_filed_append_only BEFORE UPDATE OR DELETE ON %s '
            'FOR EACH ROW EXECUTE FUNCTION governance.refuse_rewrite()', t);
    END LOOP;
END
$$;

-- revenue.payment has no row-level SELECT policy of its own beyond the one
-- 04_security.sql gives it, and needs none here: it is reached through the
-- demand, and the demand is scoped.
