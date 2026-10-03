-- =====================================================================
-- notifications — a finding that nobody is told about is a finding nobody acts on
--
-- Applied after 07_revenue_intake.sql.
--
-- WHY THIS SCHEMA EXISTS. The platform can now detect a breach, open a case,
-- raise a demand and record a payment, and an officer learns about any of it
-- only by opening the portal and looking. That is the failure this project
-- was written against one level up: India's Mining Surveillance System raises
-- hundreds of triggers and roughly half sit unactioned. A case assigned to an
-- officer who is not told is the same unactioned trigger with extra steps.
--
-- THE SCHEMA HAD NO ADDRESS TO SEND ANYTHING TO. governance.app_user carried
-- a username, a name, a role and a jurisdiction, and no email and no phone --
-- so "notify the assignee" was not a feature that had been deferred, it was
-- one that could not be expressed. The two columns are added here rather than
-- in 01_schema.sql so the whole notification surface is one file and one
-- migration, the way 05, 06 and 07 are.
--
-- WHAT IS DELIBERATELY NOT HERE: any vendor. No SMTP host, no gateway key, no
-- WhatsApp Business account. api/notify.py queues into this table and a
-- backend chosen by environment variable attempts delivery; the default
-- backend records the attempt and sends nothing, which is the honest state
-- for a prototype and is reported as such by /api/v1/notifications/status.
-- A platform that silently dropped messages would be worse than one that says
-- it has no way to send them.
-- =====================================================================

ALTER TABLE governance.app_user
    ADD COLUMN IF NOT EXISTS email TEXT,
    ADD COLUMN IF NOT EXISTS phone TEXT;

-- Synthetic, and visibly so: nic.in is the real government domain and putting
-- a plausible-looking address on a demo account is how a test message reaches
-- a real inbox. .invalid is reserved by RFC 2606 and can never resolve.
UPDATE governance.app_user
   SET email = COALESCE(email, username || '@minewatch.invalid'),
       phone = COALESCE(phone, '+9199000' || LPAD(id::text, 5, '0'))
 WHERE email IS NULL OR phone IS NULL;


-- One row per message, append-only like everything else that is a record.
-- A notification is evidence that an officer was told, which is exactly the
-- thing an enquiry asks about when a breach sat unactioned for a year.
CREATE TABLE IF NOT EXISTS governance.notification (
    id            BIGSERIAL PRIMARY KEY,
    channel       TEXT NOT NULL CHECK (channel IN ('email', 'sms')),
    recipient     TEXT NOT NULL,
    -- Who it is about, loosely: 'enforcement.case' + a case_id, or
    -- 'revenue.royalty_demand' + an id. Deliberately not a foreign key, for
    -- the reason enforcement.case.subject_id is not one.
    entity        TEXT NOT NULL,
    entity_id     TEXT,
    -- The mine it concerns, when it concerns one. THIS is what the row-level
    -- policy keys on, so an officer cannot read messages about districts they
    -- cannot read -- a notification body quotes the finding.
    mine_id       INT REFERENCES mine_master.mine(id),
    subject       TEXT NOT NULL,
    body          TEXT NOT NULL,
    queued_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    queued_by     TEXT NOT NULL,
    -- 'queued'    : written, not yet attempted
    -- 'sent'      : a backend reported success
    -- 'failed'    : a backend was tried and refused; `detail` says what it said
    -- 'unsendable': no backend is configured. NOT an error and NOT 'failed':
    --               nothing was wrong with the message, this deployment has
    --               no way to deliver it, and conflating the two hides a
    --               misconfigured SMTP host behind a prototype's normal state.
    state         TEXT NOT NULL DEFAULT 'queued'
                  CHECK (state IN ('queued', 'sent', 'failed', 'unsendable')),
    backend       TEXT,
    attempted_at  TIMESTAMPTZ,
    detail        TEXT
);

CREATE INDEX IF NOT EXISTS notification_state_idx
    ON governance.notification (state, id);
CREATE INDEX IF NOT EXISTS notification_entity_idx
    ON governance.notification (entity, entity_id);


GRANT USAGE ON SCHEMA governance TO minewatch_app;
GRANT SELECT, INSERT, UPDATE (state, backend, attempted_at, detail)
    ON governance.notification TO minewatch_app;
GRANT USAGE, SELECT ON SEQUENCE governance.notification_id_seq TO minewatch_app;

-- UPDATE on four columns only, and the reason is the same as for a case: the
-- delivery outcome is written after the fact, and nothing may rewrite what
-- was sent, to whom, or about what. A platform whose notification log can be
-- edited proves nothing about who was told.
ALTER TABLE governance.notification ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS scope_by_mine ON governance.notification;
CREATE POLICY scope_by_mine ON governance.notification FOR SELECT
    USING (mine_id IS NULL OR governance.mine_in_scope(mine_id));

DROP POLICY IF EXISTS queue_in_scope ON governance.notification;
CREATE POLICY queue_in_scope ON governance.notification FOR INSERT
    WITH CHECK (mine_id IS NULL OR governance.mine_in_scope(mine_id));

DROP POLICY IF EXISTS mark_in_scope ON governance.notification;
CREATE POLICY mark_in_scope ON governance.notification FOR UPDATE
    USING (mine_id IS NULL OR governance.mine_in_scope(mine_id))
    WITH CHECK (mine_id IS NULL OR governance.mine_in_scope(mine_id));

DROP TRIGGER IF EXISTS trg_notification_append_only ON governance.notification;
CREATE TRIGGER trg_notification_append_only
    BEFORE DELETE ON governance.notification
    FOR EACH ROW EXECUTE FUNCTION governance.refuse_rewrite();


-- Who to tell about a mine. A district's officers, plus anyone with
-- state-wide scope, because an executive asked to answer for a district
-- cannot be the last to hear about it.
CREATE OR REPLACE VIEW governance.v_notify_recipients AS
SELECT m.id                           AS mine_id,
       u.username, u.full_name, u.email, u.phone,
       r.name                         AS role
  FROM mine_master.mine m
  JOIN governance.app_user u
    ON (u.district_id = m.district_id OR u.district_id IS NULL)
  JOIN governance.app_role r ON r.id = u.role_id
 WHERE u.is_active
   AND r.name IN ('field_officer', 'area_officer', 'executive');

GRANT SELECT ON governance.v_notify_recipients TO minewatch_app;
ALTER VIEW governance.v_notify_recipients SET (security_invoker = true);
