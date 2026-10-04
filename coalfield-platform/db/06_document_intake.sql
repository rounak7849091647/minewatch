-- =====================================================================
-- document intake — the repository becomes writable
--
-- Applied after 05_enforcement.sql.
--
-- WHY THIS IS A SEPARATE FILE. 04_security.sql is the read-side model: it
-- grants SELECT and writes the policies that decide who reads what. Each
-- write surface brings its own grants and its own policies in its own file,
-- the way 05_enforcement.sql does, so "what can this role change?" is
-- answered by reading the files that exist rather than by diffing one long
-- one. The SELECT policies for these tables are still in 04_security.sql,
-- where the rest of the read model lives.
--
-- THE LESSON FROM 05 IS APPLIED HERE. That schema shipped with no grants at
-- all because it is created after the file that grants, and nothing noticed
-- for as long as the only test used a file-backed store. Everything this file
-- adds is asserted by data/check_security.py against the role the API
-- actually connects as, and a document is uploaded end to end by
-- data/check_intake.py.
--
-- INSERT ONLY. A document is superseded by a new version, never edited: that
-- is what documents.document.version is for, and it is why an officer can
-- show which text was on the page on the day a notice was served. The role
-- gets no UPDATE and no DELETE on any of the three tables, so a version that
-- has been filed stays filed.
-- =====================================================================

GRANT INSERT ON documents.document, documents.document_page,
                documents.extracted_field
    TO minewatch_app;

GRANT USAGE, SELECT ON SEQUENCE documents.document_id_seq,
                                documents.document_page_id_seq,
                                documents.extracted_field_id_seq
    TO minewatch_app;


-- Upload into your own districts, and no others. The SELECT policy in
-- 04_security.sql is not enough on its own: without a matching INSERT policy
-- a table with row-level security enabled refuses every insert, and with the
-- wrong one an officer could file a lease deed against a mine in a district
-- they cannot read -- and then be unable to see the document they had just
-- filed.
DROP POLICY IF EXISTS upload_in_scope ON documents.document;
CREATE POLICY upload_in_scope ON documents.document FOR INSERT
    WITH CHECK (governance.mine_in_scope(mine_id));

-- Pages and extracted fields inherit the document's jurisdiction, exactly as
-- their SELECT policies do. The EXISTS reads documents.document, which is
-- policed, so an officer cannot attach a page to a document they could not
-- have selected.
DROP POLICY IF EXISTS attach_in_scope ON documents.document_page;
CREATE POLICY attach_in_scope ON documents.document_page FOR INSERT
    WITH CHECK (EXISTS (SELECT 1 FROM documents.document d
                         WHERE d.id = document_id
                           AND governance.mine_in_scope(d.mine_id)));

DROP POLICY IF EXISTS extract_in_scope ON documents.extracted_field;
CREATE POLICY extract_in_scope ON documents.extracted_field FOR INSERT
    WITH CHECK (EXISTS (SELECT 1 FROM documents.document d
                         WHERE d.id = document_id
                           AND governance.mine_in_scope(d.mine_id)));


-- A filed version is a record. The triggers refuse what the missing grants
-- already refuse, because a grant can be re-granted by mistake and because
-- the owner -- who is not subject to grants or policies -- runs migrations.
-- In governance, not documents: db/07_revenue_intake.sql puts the same
-- trigger on production returns, despatches, demands and payments, and one
-- refusal that names whichever table was touched beats four that will drift.
CREATE OR REPLACE FUNCTION governance.refuse_rewrite() RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION
        '% is append-only: supersede row % with a new record rather than '
        'editing it', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME, OLD.id;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_document_append_only ON documents.document;
CREATE TRIGGER trg_document_append_only
    BEFORE UPDATE OR DELETE ON documents.document
    FOR EACH ROW EXECUTE FUNCTION governance.refuse_rewrite();

DROP TRIGGER IF EXISTS trg_document_page_append_only ON documents.document_page;
CREATE TRIGGER trg_document_page_append_only
    BEFORE UPDATE OR DELETE ON documents.document_page
    FOR EACH ROW EXECUTE FUNCTION governance.refuse_rewrite();

-- documents.extracted_field deliberately has no such trigger. A page's text
-- is what the page says and cannot improve; an extraction is this platform's
-- reading of it, and api/extraction.py's rules will be corrected. Re-running
-- extraction appends a fresh set of rows rather than editing the old ones --
-- the role has no UPDATE here either -- so what the platform believed on the
-- day a notice was drafted stays recoverable.
