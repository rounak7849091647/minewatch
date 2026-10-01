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
