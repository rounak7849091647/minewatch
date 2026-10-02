-- =====================================================================
-- enforcement — a finding becomes a case, and the case remembers
--
-- Applied after 04_security.sql.
--
-- WHY THIS SCHEMA EXISTS. Everything before it is read-only: the platform
-- computes a breach and forgets it. Nothing recorded whether an officer acted,
-- which is the failure the notice composer was written against — India's
-- Mining Surveillance System raises hundreds of triggers and roughly half sit
-- unactioned, and nobody can say which half because nothing recorded the
-- acting.
--
-- THE EVIDENCE IS FROZEN, AND THAT IS THE POINT. `evidence` is written once at
-- open and never updated. Detectors get retuned and imagery reprocessed, and a
-- case whose figures move between the notice being served and the hearing is
-- worse than no case — the operator's counsel only has to show the number
-- changed once. A re-run that disagrees opens a NEW case; both stay visible.
-- The trigger below enforces that rather than trusting the application.
--
-- THE TRANSITIONS ARE ENFORCED HERE TOO, not only in api/cases.py. The API is
-- one client of this database; psql is another. A rule that lives only in the
-- application is a rule that holds until somebody runs an UPDATE by hand.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS enforcement;

CREATE TABLE enforcement.case (
    id            BIGSERIAL PRIMARY KEY,
    case_id       TEXT NOT NULL UNIQUE,

    -- What the case is about. Deliberately not a foreign key to
    -- mine_master.mine: a case can be raised against a lease from an imported
    -- register that has no seeded mine behind it, and losing that ability
    -- would mean real findings could not be actioned.
    subject_type  TEXT NOT NULL CHECK (subject_type IN ('mine','lease','site')),
    subject_id    TEXT NOT NULL,
    finding_kind  TEXT NOT NULL,

    state         TEXT NOT NULL DEFAULT 'open'
                  CHECK (state IN ('open','assigned','field_verification',
                                   'notice_served','response_received',
                                   'closed','dismissed')),
    severity      TEXT CHECK (severity IN ('critical','high','medium','low')),

    opened_by     TEXT NOT NULL,
    opened_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    assigned_to   TEXT,
    closed_at     TIMESTAMPTZ,

    -- The figures as they stood at open: hectares, scene ids, threshold, and
    -- whether the boundary was an authoritative one. NOT NULL because a case
    -- with no figures in it cannot be defended.
    evidence      JSONB NOT NULL,
    note          TEXT,

    CONSTRAINT evidence_not_empty CHECK (jsonb_typeof(evidence) = 'object'
                                         AND evidence <> '{}'::jsonb),
    -- A terminal state must say when it became terminal, and a live one must
    -- not claim it already has.
    CONSTRAINT closed_at_matches_state CHECK (
        (state IN ('closed','dismissed')) = (closed_at IS NOT NULL))
);

CREATE INDEX case_subject_idx ON enforcement.case (subject_type, subject_id);
CREATE INDEX case_state_idx   ON enforcement.case (state);
CREATE INDEX case_assigned_idx ON enforcement.case (assigned_to)
    WHERE assigned_to IS NOT NULL;

-- Every step, in order. Append-only: the history of a case IS the evidence
-- that it was handled, so an UPDATE here would defeat the purpose.
CREATE TABLE enforcement.case_event (
    id          BIGSERIAL PRIMARY KEY,
    case_id     TEXT NOT NULL REFERENCES enforcement.case(case_id),
    from_state  TEXT,
    to_state    TEXT NOT NULL,
    actor       TEXT NOT NULL,
    note        TEXT,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX case_event_case_idx ON enforcement.case_event (case_id, id);


-- ---------------------------------------------------------------------
-- The transition table, as data. Mirrors TRANSITIONS in api/cases.py, and
-- data/check_case_parity.py fails if the two ever disagree.
-- ---------------------------------------------------------------------
CREATE TABLE enforcement.transition (
    from_state TEXT NOT NULL,
    to_state   TEXT NOT NULL,
    PRIMARY KEY (from_state, to_state)
);

INSERT INTO enforcement.transition (from_state, to_state) VALUES
    ('open','assigned'),
    ('open','dismissed'),
    ('assigned','notice_served'),
    ('assigned','field_verification'),
    ('assigned','dismissed'),
    ('field_verification','notice_served'),
    ('field_verification','dismissed'),
    ('notice_served','response_received'),
    ('notice_served','closed'),
    ('response_received','closed'),
    ('response_received','field_verification');


-- ---------------------------------------------------------------------
-- Guards. These run whatever the client is.
-- ---------------------------------------------------------------------

CREATE OR REPLACE FUNCTION enforcement.guard_case_update()
RETURNS TRIGGER AS $$
BEGIN
    -- Frozen at open. See the header.
    IF NEW.evidence IS DISTINCT FROM OLD.evidence THEN
        RAISE EXCEPTION
            'evidence is frozen at open (case %); open a new case instead',
            OLD.case_id;
    END IF;
    IF NEW.opened_by <> OLD.opened_by OR NEW.opened_at <> OLD.opened_at THEN
        RAISE EXCEPTION 'who opened case % and when cannot be changed',
            OLD.case_id;
    END IF;
    IF NEW.subject_id <> OLD.subject_id
       OR NEW.finding_kind <> OLD.finding_kind THEN
        RAISE EXCEPTION
            'case % cannot be repointed at a different finding', OLD.case_id;
    END IF;

    IF NEW.state IS DISTINCT FROM OLD.state THEN
        IF OLD.state IN ('closed','dismissed') THEN
            RAISE EXCEPTION
                'case % is % and cannot be changed; open a new case',
                OLD.case_id, OLD.state;
        END IF;
        IF NOT EXISTS (SELECT 1 FROM enforcement.transition
                        WHERE from_state = OLD.state
                          AND to_state = NEW.state) THEN
            RAISE EXCEPTION 'a case that is % cannot go to %',
                OLD.state, NEW.state;
        END IF;
        IF NEW.state = 'assigned' AND COALESCE(NEW.assigned_to,'') = '' THEN
            RAISE EXCEPTION 'assigned_to is required to assign a case';
        END IF;

        INSERT INTO enforcement.case_event
               (case_id, from_state, to_state, actor, note)
        VALUES (OLD.case_id, OLD.state, NEW.state,
                COALESCE(current_setting('minewatch.actor', true), current_user),
                NEW.note);
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_guard_case_update
    BEFORE UPDATE ON enforcement.case
    FOR EACH ROW EXECUTE FUNCTION enforcement.guard_case_update();


CREATE OR REPLACE FUNCTION enforcement.on_case_insert()
RETURNS TRIGGER AS $$
BEGIN
    INSERT INTO enforcement.case_event
           (case_id, from_state, to_state, actor, note)
    VALUES (NEW.case_id, NULL, NEW.state, NEW.opened_by, NEW.note);

    INSERT INTO governance.audit_log (actor, action, entity, entity_id,
                                      after_value)
    VALUES (NEW.opened_by, 'case.open', 'enforcement.case', NEW.case_id,
            jsonb_build_object(
                'case_id', NEW.case_id,
                'subject_id', NEW.subject_id,
                'finding_kind', NEW.finding_kind,
                'state', NEW.state,
                'assigned_to', NEW.assigned_to,
                -- The digest, not a second copy: the chain has to prove the
                -- figures did not change, not carry a copy that could drift.
                'evidence_sha256',
                    encode(digest(NEW.evidence::text, 'sha256'), 'hex')));
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_on_case_insert
    AFTER INSERT ON enforcement.case
    FOR EACH ROW EXECUTE FUNCTION enforcement.on_case_insert();


-- An event row, once written, is the record. No edits, no deletions.
CREATE OR REPLACE FUNCTION enforcement.refuse()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'enforcement.case_event is append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_case_event_immutable
    BEFORE UPDATE OR DELETE ON enforcement.case_event
    FOR EACH ROW EXECUTE FUNCTION enforcement.refuse();


-- ---------------------------------------------------------------------
-- Reading
-- ---------------------------------------------------------------------

CREATE OR REPLACE VIEW enforcement.v_case_summary AS
SELECT c.case_id, c.subject_type, c.subject_id, c.finding_kind,
       c.state, c.severity, c.opened_by, c.opened_at, c.assigned_to,
       c.closed_at,
       (c.state NOT IN ('closed','dismissed'))        AS is_open,
       EXTRACT(DAY FROM now() - c.opened_at)::int     AS age_days,
       (SELECT count(*) FROM enforcement.case_event e
         WHERE e.case_id = c.case_id)                 AS events,
       (SELECT max(e.occurred_at) FROM enforcement.case_event e
         WHERE e.case_id = c.case_id)                 AS last_action_at
  FROM enforcement.case c;


-- The audit chain verifier is NOT redefined here. `governance.verify_audit_chain()`
-- in 04_security.sql already recomputes exactly this chain, is already granted
-- to minewatch_app, and is already what data/check_security.py asserts against.
-- A second implementation in this schema was written and removed: two
-- functions computing the same digest is the grade-band mistake (DECISIONS.md
-- D5) in a new place, and the copies had already drifted in their wording
-- before anyone ran them together.


-- ---------------------------------------------------------------------
-- Privileges and jurisdiction
--
-- THIS SECTION WAS MISSING, and everything above it was dead against a real
-- database. 04_security.sql grants on the schemas that existed when it ran,
-- and `enforcement` is created here, after it -- so minewatch_app had no
-- USAGE on this schema at all and every enforcement route answered
-- `permission denied for schema enforcement`. It was not noticed because the
-- only test of this feature, data/check_cases.py, exercises the file-backed
-- store in api/case_store.py, which has no grants to get wrong. A feature can
-- be fully implemented, fully tested, and fully broken at the same time.
--
-- UPDATE IS GRANTED PER COLUMN, NOT PER TABLE. Advancing a case is an UPDATE
-- on this table -- the trigger above is what writes the event row and refuses
-- an illegal transition -- so the privilege cannot be withheld entirely. It
-- can be narrowed to the four columns an advance actually moves, which puts
-- the frozen-evidence rule behind a privilege as well as a trigger: evidence,
-- opened_by, opened_at, subject_id and finding_kind are not writable by this
-- role at all, so a statement that tried would be refused by PostgreSQL
-- before any trigger had an opinion.
--
-- NOTHING IS GRANTED DELETE. A case is closed or dismissed, never removed.
-- ---------------------------------------------------------------------

GRANT USAGE ON SCHEMA enforcement TO minewatch_app;

GRANT SELECT ON enforcement.case, enforcement.case_event,
                enforcement.transition, enforcement.v_case_summary
    TO minewatch_app;

GRANT INSERT ON enforcement.case, enforcement.case_event TO minewatch_app;
GRANT UPDATE (state, assigned_to, note, closed_at) ON enforcement.case
    TO minewatch_app;
GRANT USAGE, SELECT ON SEQUENCE enforcement.case_id_seq,
                                enforcement.case_event_id_seq
    TO minewatch_app;


-- A case's jurisdiction is its subject's, and the subject is deliberately not
-- a foreign key (see the table comment), so this resolves it by the
-- identifier the portal actually sends: web/src/Worklist.jsx opens cases with
-- a mine_code, web/src/ReviewQueue.jsx with a lease id.
--
-- A SUBJECT THAT DOES NOT RESOLVE TO A SEEDED MINE IS VISIBLE TO 'all' ONLY.
-- A lease from an imported register has no district to compare against, and
-- the two wrong answers are opposite: show it to everyone and an Odisha
-- officer reads Telangana's enforcement file; show it to no one and a real
-- finding becomes unactionable. Restricting it to state-wide scope keeps it
-- actionable by the officers who could act on it anyway.
--
-- SECURITY DEFINER for the reason governance.mine_in_scope() is: it reads
-- mine_master.mine, which is itself policed, and an invoker-rights function
-- called from a policy recurses.
CREATE OR REPLACE FUNCTION enforcement.subject_in_scope(s_type TEXT, s_id TEXT)
RETURNS BOOLEAN LANGUAGE sql STABLE SECURITY DEFINER AS $$
    SELECT CASE
        WHEN governance.current_scope() = 'all' THEN true
        WHEN s_type <> 'mine' THEN false
        ELSE EXISTS (
            SELECT 1 FROM mine_master.mine m
             WHERE (m.mine_code = s_id OR m.system_id = s_id)
               AND governance.in_scope(m.district_id))
    END;
$$;
REVOKE ALL ON FUNCTION enforcement.subject_in_scope(TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION enforcement.subject_in_scope(TEXT, TEXT) TO minewatch_app;

ALTER TABLE enforcement.case ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scope_by_subject ON enforcement.case;
CREATE POLICY scope_by_subject ON enforcement.case FOR SELECT
    USING (enforcement.subject_in_scope(subject_type, subject_id));

-- The same test on the way in. Without it an officer could open a case
-- against a mine in a district they cannot read, and then not be able to see
-- the case they had just opened.
DROP POLICY IF EXISTS open_in_scope ON enforcement.case;
CREATE POLICY open_in_scope ON enforcement.case FOR INSERT
    WITH CHECK (enforcement.subject_in_scope(subject_type, subject_id));

-- And on the way through. Without a FOR UPDATE policy the advance is refused
-- outright, because a table with RLS enabled permits only what a policy
-- allows: SELECT and INSERT policies do not imply one.
DROP POLICY IF EXISTS advance_in_scope ON enforcement.case;
CREATE POLICY advance_in_scope ON enforcement.case FOR UPDATE
    USING (enforcement.subject_in_scope(subject_type, subject_id))
    WITH CHECK (enforcement.subject_in_scope(subject_type, subject_id));

-- Events inherit the case's jurisdiction. No SECURITY DEFINER needed: this
-- reads enforcement.case, a different table from the one being policed, so
-- its own policy applies and does the work.
ALTER TABLE enforcement.case_event ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS scope_by_case ON enforcement.case_event;
CREATE POLICY scope_by_case ON enforcement.case_event FOR SELECT
    USING (EXISTS (SELECT 1 FROM enforcement.case c
                    WHERE c.case_id = case_event.case_id));

DROP POLICY IF EXISTS append_in_scope ON enforcement.case_event;
CREATE POLICY append_in_scope ON enforcement.case_event FOR INSERT
    WITH CHECK (EXISTS (SELECT 1 FROM enforcement.case c
                         WHERE c.case_id = case_event.case_id));


-- THE VIEW MUST READ AS ITS CALLER. 04_security.sql sets security_invoker on
-- every view in the application schemas, by loop, and explains at length why:
-- a view is owned by the table owner, the owner is not subject to RLS, so a
-- view over a policed table serves every district while the policy underneath
-- tests green. That loop cannot have covered this schema -- 04 runs first, and
-- enforcement.v_case_summary did not exist yet -- so the same loop runs again
-- here. It was not a hypothetical: before this ran, a Field Officer calling
-- /api/v1/enforcement/cases was served a total that counted every district's
-- cases, while by_state, read from the table directly, correctly showed none.
DO $v$
DECLARE v RECORD;
BEGIN
    FOR v IN SELECT schemaname, viewname FROM pg_views
              WHERE schemaname = 'enforcement' LOOP
        EXECUTE format('ALTER VIEW %I.%I SET (security_invoker = true)',
                       v.schemaname, v.viewname);
    END LOOP;
END
$v$;
