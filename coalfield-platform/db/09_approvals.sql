-- =====================================================================
-- approvals, despatch and supplementary demands — closing three loops
--
-- Applied after 08_notifications.sql.
--
-- Each of these was an open item in DECISIONS.md, and each was open for a
-- different reason. Two were engineering gaps with a decision attached; the
-- third was never a decision at all, only unfinished work.
--
--   D11  Who approves a filed document. The ROLE existed in
--        governance.app_role from the first schema -- `approver` -- so the
--        mechanism was always implied and only the people holding that role
--        are a departmental question. This builds the mechanism and leaves
--        the appointment where it belongs.
--
--   D12  Supplementary demands for production filed after a quarter closes.
--        /revenue/demands/generate already REPORTS the uncharged tonnage,
--        because a silent revenue leak is worse than a visible one. It could
--        not charge it, because revenue.royalty_demand is UNIQUE on
--        (mine_id, period_start) and a second demand for the same quarter
--        collides with the first.
--
--   Despatch had no decision behind it. 07_revenue_intake.sql deliberately
--   withheld the grant on the grounds that a privilege no code uses is a
--   privilege nobody is watching. The code exists now.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Document approval
-- ---------------------------------------------------------------------

-- Every decision, append-only. The document row carries the CURRENT status;
-- this carries how it got there. An approval that cannot be attributed is not
-- an approval, and "who cleared this mining plan" is the first question asked
-- when a clearance turns out to have been wrong.
CREATE TABLE IF NOT EXISTS documents.document_review (
    id          BIGSERIAL PRIMARY KEY,
    document_id INT NOT NULL REFERENCES documents.document(id),
    from_status TEXT NOT NULL,
    to_status   TEXT NOT NULL,
    actor       TEXT NOT NULL,
    actor_role  TEXT NOT NULL,
    note        TEXT,
    decided_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS document_review_doc_idx
    ON documents.document_review (document_id, id);

-- The transitions, as data rather than as an IF in a handler -- the same
-- shape enforcement.transition uses, and for the same reason: psql is a
-- client too, and a rule that lives only in the application is a rule that
-- holds until somebody runs an UPDATE by hand.
CREATE TABLE IF NOT EXISTS documents.review_transition (
    from_status TEXT NOT NULL,
    to_status   TEXT NOT NULL,
    PRIMARY KEY (from_status, to_status)
);

INSERT INTO documents.review_transition (from_status, to_status) VALUES
    ('draft', 'pending_approval'),
    ('draft', 'rejected'),
    ('pending_approval', 'approved'),
    ('pending_approval', 'rejected'),
    -- Deliberately NOT approved -> rejected or rejected -> approved. A
    -- document that has been decided is decided; changing the decision means
    -- filing a new version, which documents.document.version exists for and
    -- which leaves both on the record.
    ('pending_approval', 'draft')
ON CONFLICT DO NOTHING;


-- Which roles may decide. A table, not a constant, because the appointment is
-- the Department's to make and changing it should not need a release.
CREATE TABLE IF NOT EXISTS documents.approver_role (
    role TEXT PRIMARY KEY
);

INSERT INTO documents.approver_role (role) VALUES
    ('approver'), ('area_officer'), ('executive'), ('administrator')
ON CONFLICT DO NOTHING;


-- 06_document_intake.sql put governance.refuse_rewrite() on this table,
-- which refused EVERY update. A status decision is the one update a document
-- may receive, so that trigger is replaced by one that allows exactly that
-- and refuses the rest -- including a status change that is not a transition
-- the table above permits.
CREATE OR REPLACE FUNCTION documents.guard_document_update()
RETURNS TRIGGER AS $$
DECLARE actor TEXT;
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.mine_id IS DISTINCT FROM OLD.mine_id
       OR NEW.object_key IS DISTINCT FROM OLD.object_key
       OR NEW.version IS DISTINCT FROM OLD.version
       OR NEW.title IS DISTINCT FROM OLD.title
       OR NEW.category IS DISTINCT FROM OLD.category
       OR NEW.page_count IS DISTINCT FROM OLD.page_count
       OR NEW.uploaded_by IS DISTINCT FROM OLD.uploaded_by
       OR NEW.uploaded_at IS DISTINCT FROM OLD.uploaded_at THEN
        RAISE EXCEPTION
            'documents.document is append-only apart from its status; '
            'supersede document % with a new version instead', OLD.id;
    END IF;

    -- CHECKED EVEN WHEN THE STATUS DID NOT CHANGE. Guarding this with
    -- `IF NEW.status IS DISTINCT FROM OLD.status` let approved -> approved
    -- through as a no-op UPDATE: the route answered 201, reported a decision
    -- that had not happened, and queued a notification telling an officer the
    -- document had just been approved. There are no X -> X rows in
    -- review_transition, so checking unconditionally refuses it -- and if the
    -- check passes the status did change, which is why the inserts below need
    -- no guard of their own.
    IF NOT EXISTS (SELECT 1 FROM documents.review_transition
                    WHERE from_status = OLD.status
                      AND to_status = NEW.status) THEN
        RAISE EXCEPTION 'a document that is % cannot go to %',
            OLD.status, NEW.status;
    END IF;

    BEGIN
        actor := COALESCE(current_setting('minewatch.actor', true),
                          current_user);
        INSERT INTO documents.document_review
               (document_id, from_status, to_status, actor, actor_role, note)
        VALUES (OLD.id, OLD.status, NEW.status, actor,
                COALESCE(current_setting('minewatch.actor_role', true),
                         'unknown'),
                NULLIF(current_setting('minewatch.review_note', true), ''));

        INSERT INTO governance.audit_log (actor, action, entity, entity_id,
                                          before_value, after_value)
        VALUES (actor, 'document.' || NEW.status, 'documents.document',
                OLD.id::text,
                jsonb_build_object('status', OLD.status),
                jsonb_build_object('status', NEW.status,
                                   'title', OLD.title,
                                   'version', OLD.version));
    END;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_document_append_only ON documents.document;
DROP TRIGGER IF EXISTS trg_document_decide ON documents.document;
CREATE TRIGGER trg_document_decide
    BEFORE UPDATE ON documents.document
    FOR EACH ROW EXECUTE FUNCTION documents.guard_document_update();

-- DELETE is still refused outright.
DROP TRIGGER IF EXISTS trg_document_no_delete ON documents.document;
CREATE TRIGGER trg_document_no_delete
    BEFORE DELETE ON documents.document
    FOR EACH ROW EXECUTE FUNCTION governance.refuse_rewrite();

GRANT UPDATE (status) ON documents.document TO minewatch_app;
GRANT SELECT, INSERT ON documents.document_review TO minewatch_app;
GRANT SELECT ON documents.review_transition, documents.approver_role
    TO minewatch_app;
GRANT USAGE, SELECT ON SEQUENCE documents.document_review_id_seq
    TO minewatch_app;

DROP POLICY IF EXISTS decide_in_scope ON documents.document;
CREATE POLICY decide_in_scope ON documents.document FOR UPDATE
    USING (governance.mine_in_scope(mine_id))
    WITH CHECK (governance.mine_in_scope(mine_id));

ALTER TABLE documents.document_review ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scope_by_document ON documents.document_review;
CREATE POLICY scope_by_document ON documents.document_review FOR SELECT
    USING (EXISTS (SELECT 1 FROM documents.document d
                    WHERE d.id = document_id
                      AND governance.mine_in_scope(d.mine_id)));
DROP POLICY IF EXISTS record_in_scope ON documents.document_review;
CREATE POLICY record_in_scope ON documents.document_review FOR INSERT
    WITH CHECK (EXISTS (SELECT 1 FROM documents.document d
                         WHERE d.id = document_id
                           AND governance.mine_in_scope(d.mine_id)));


-- ---------------------------------------------------------------------
-- 2. Despatch
--
-- 07_revenue_intake.sql wrote the policy and the trigger and withheld the
-- grant, on the stated grounds that a privilege no code uses is a privilege
-- nobody is watching. POST /api/v1/despatch exists now, so the grant follows
-- the code rather than preceding it.
-- ---------------------------------------------------------------------

GRANT INSERT ON operations.despatch TO minewatch_app;
GRANT USAGE, SELECT ON SEQUENCE operations.despatch_id_seq TO minewatch_app;


-- ---------------------------------------------------------------------
-- 3. Supplementary demands
--
-- WHY THE UNIQUE CONSTRAINT HAS TO CHANGE. revenue.royalty_demand is UNIQUE
-- on (mine_id, period_start), which is right for an original demand -- a
-- quarter is demanded once -- and is exactly what stops a quarter's late
-- tonnage ever being charged. /revenue/demands/generate has been reporting
-- that gap since it was written; on the seeded register one mine shows
-- 119,000 tonnes filed after its demand was raised and never charged.
--
-- A PARTIAL UNIQUE INDEX, not a looser constraint. `UNIQUE (mine_id,
-- period_start, supplements_id)` would not do it: NULLs do not conflict in a
-- PostgreSQL unique constraint, so two originals would both be accepted and
-- the rule that matters would be gone. The index below applies the original
-- rule only to originals, and lets a quarter carry as many supplements as it
-- turns out to need.
-- ---------------------------------------------------------------------

ALTER TABLE revenue.royalty_demand
    ADD COLUMN IF NOT EXISTS supplements_id INT
        REFERENCES revenue.royalty_demand(id);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
                WHERE conname = 'royalty_demand_mine_id_period_start_key') THEN
        ALTER TABLE revenue.royalty_demand
            DROP CONSTRAINT royalty_demand_mine_id_period_start_key;
    END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS royalty_demand_original_quarter
    ON revenue.royalty_demand (mine_id, period_start)
 WHERE supplements_id IS NULL;

CREATE INDEX IF NOT EXISTS royalty_demand_supplements
    ON revenue.royalty_demand (supplements_id)
 WHERE supplements_id IS NOT NULL;

-- A supplement must not supplement a supplement. One original, as many
-- corrections as the returns require, each pointing at the original -- so
-- "what does this quarter owe in total" is one sum and not a chain walk.
CREATE OR REPLACE FUNCTION revenue.guard_supplement()
RETURNS TRIGGER AS $$
DECLARE parent RECORD;
BEGIN
    IF NEW.supplements_id IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT mine_id, period_start, supplements_id INTO parent
      FROM revenue.royalty_demand WHERE id = NEW.supplements_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'demand % does not exist', NEW.supplements_id;
    END IF;
    IF parent.supplements_id IS NOT NULL THEN
        RAISE EXCEPTION
            'demand % is itself a supplement; supplement the original (%) '
            'instead', NEW.supplements_id, parent.supplements_id;
    END IF;
    IF parent.mine_id <> NEW.mine_id
       OR parent.period_start <> NEW.period_start THEN
        RAISE EXCEPTION
            'a supplement must cover the same mine and quarter as the demand '
            'it supplements';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_guard_supplement ON revenue.royalty_demand;
CREATE TRIGGER trg_guard_supplement
    BEFORE INSERT ON revenue.royalty_demand
    FOR EACH ROW EXECUTE FUNCTION revenue.guard_supplement();


-- What a quarter owes in total, original plus any supplements. The portal and
-- v_outstanding both read demands row by row; this is the per-quarter view an
-- officer actually asks for.
CREATE OR REPLACE VIEW revenue.v_quarter_total AS
SELECT d.mine_id, d.period_start,
       d.id                                         AS original_id,
       d.total_due                                  AS originally_demanded,
       COALESCE(SUM(s.total_due), 0)                AS supplemented,
       d.total_due + COALESCE(SUM(s.total_due), 0)  AS total_due,
       count(s.id)                                  AS supplements
  FROM revenue.royalty_demand d
  LEFT JOIN revenue.royalty_demand s ON s.supplements_id = d.id
 WHERE d.supplements_id IS NULL
 GROUP BY d.mine_id, d.period_start, d.id, d.total_due;

GRANT SELECT ON revenue.v_quarter_total TO minewatch_app;
ALTER VIEW revenue.v_quarter_total SET (security_invoker = true);
