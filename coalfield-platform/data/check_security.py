#!/usr/bin/env python3
"""
Does the database enforce jurisdiction and protect the audit log?

    python data/check_security.py --dsn postgresql://coal:coal@localhost:5432/minewatch

Needs a real PostgreSQL with db/04_security.sql applied. CI runs it in the
postgis job, right after loading the schema and seed.

WHAT IT PROVES, and why each one is worth a test.

  * An unscoped session reads nothing. If a service forgets to present its
    claims, the safe failure is an empty result, not the whole register.
  * A district-scoped session reads its own districts and no others -- checked
    by counting, and by asking for a specific out-of-scope mine by id.
  * Scoping reaches the children. A page of a document belonging to a mine in
    another district is not selectable directly either.
  * Sensitive layers need clearance, not just scope.
  * The application role cannot UPDATE or DELETE anything, anywhere.
  * Document intake, production returns, royalty demands and payments are
    all scoped on the way IN, and none of them can be rewritten once filed.
  * Enforcement works as the role the API actually connects as: cases are
    readable, a case can be opened and leaves its event and audit rows, and
    a district session cannot open one outside its districts.
  * The audit log refuses UPDATE and DELETE even from the owner, and the hash
    chain verifier detects a tampered row.

Every assertion runs against the same seeded data the rest of the checks use,
and the run fails if it managed to assert almost nothing -- the guard the rest
of this ladder has.
"""

import argparse
import os
import sys
from urllib.parse import urlsplit, urlunsplit

try:
    import psycopg
except ImportError:                                         # noqa: BLE001
    sys.exit("psycopg is needed: pip install 'psycopg[binary]'")

failures = []
checks = 0


class _Rollback(Exception):
    """Thrown to undo a probe write; never an error."""


def check(name, ok, detail=""):
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        failures.append(name)


def app_dsn(owner_dsn, user=None, password=None):
    """
    The same database, as the least-privileged application role.

    The credentials come from the environment, with the prototype values as
    the fallback. They used to be defaults in this signature, which meant the
    check that proves the security model works could only run against a
    deployment still using the password everybody knows.
    """
    user = user or os.environ.get("MINEWATCH_APP_USER", "minewatch_app")
    password = password or os.environ.get("MINEWATCH_APP_PASSWORD", "app")
    p = urlsplit(owner_dsn)
    host = p.hostname or "localhost"
    port = f":{p.port}" if p.port else ""
    return urlunsplit((p.scheme, f"{user}:{password}@{host}{port}", p.path, "", ""))


def scoped(conn, scope="none", districts="", sensitive="false"):
    """A transaction carrying claims, exactly as a service would set them."""
    cur = conn.cursor()
    cur.execute("SELECT set_config('app.scope', %s, true),"
                "       set_config('app.district_ids', %s, true),"
                "       set_config('app.sensitive', %s, true)",
                (scope, districts, sensitive))
    return cur


def one(cur, sql, params=()):
    cur.execute(sql, params)
    row = cur.fetchone()
    return row[0] if row else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", required=True, help="owner DSN, e.g. postgresql://coal:coal@localhost:5432/minewatch")
    args = ap.parse_args()

    print("MineWatch - is jurisdiction enforced by the database?\n")

    owner = psycopg.connect(args.dsn, autocommit=True)
    ocur = owner.cursor()

    # Facts about the seed, read as the owner, to assert against.
    total_mines = one(ocur, "SELECT count(*) FROM mine_master.mine")
    district_id, in_district = ocur.execute(
        "SELECT district_id, count(*) FROM mine_master.mine "
        "GROUP BY district_id ORDER BY count(*) DESC LIMIT 1").fetchone()
    other_mine = one(ocur, "SELECT id FROM mine_master.mine WHERE district_id <> %s LIMIT 1",
                     (district_id,))
    in_code = one(ocur, "SELECT mine_code FROM mine_master.mine "
                        "WHERE district_id = %s LIMIT 1", (district_id,))
    out_code = one(ocur, "SELECT mine_code FROM mine_master.mine "
                         "WHERE district_id <> %s LIMIT 1", (district_id,))
    other_doc_page = one(ocur, """
        SELECT pg.id FROM documents.document_page pg
        JOIN documents.document d ON d.id = pg.document_id
        JOIN mine_master.mine m   ON m.id = d.mine_id
        WHERE m.district_id <> %s LIMIT 1""", (district_id,))
    sensitive_refs = one(ocur, "SELECT count(*) FROM spatial.reference_layer WHERE is_sensitive")
    plain_refs = one(ocur, "SELECT count(*) FROM spatial.reference_layer WHERE NOT is_sensitive")

    if not (total_mines and in_district and other_mine and sensitive_refs
            and plain_refs and in_code and out_code):
        check("the seed has the rows these tests need", False,
              f"mines={total_mines} in_district={in_district} other_mine={other_mine} "
              f"sensitive_refs={sensitive_refs} plain_refs={plain_refs} "
              f"in_code={in_code} out_code={out_code}")
        return 1
    check(f"seeded facts to test against ({total_mines} mines, district {district_id} "
          f"has {in_district})", True)

    total_views = one(ocur, """
        SELECT count(*) FROM information_schema.views
        WHERE table_schema IN ('mine_master','spatial','operations','revenue',
                               'documents','governance','exploration',
                               'enforcement')
    """)
    check(f"there are views to check ({total_views})", total_views >= 15,
          "the analysis surface is views over locked tables; if this is 0 the "
          "checks below prove nothing")

    app = psycopg.connect(app_dsn(args.dsn))

    # ---- 1. no claims, no rows ---------------------------------------
    with app.transaction():
        cur = scoped(app)
        check("an unscoped session reads no mines",
              one(cur, "SELECT count(*) FROM mine_master.mine") == 0,
              "a service that forgets its claims would serve the whole register")
        check("an unscoped session reads no boundaries",
              one(cur, "SELECT count(*) FROM spatial.mine_boundary") == 0)

    # ---- 2. district scope ------------------------------------------
    with app.transaction():
        cur = scoped(app, "district", str(district_id))
        seen = one(cur, "SELECT count(*) FROM mine_master.mine")
        check(f"a district-scoped session sees exactly its own mines ({seen} of {total_mines})",
              seen == in_district, f"expected {in_district}, got {seen}")
        check("a mine in another district is not selectable by id",
              one(cur, "SELECT count(*) FROM mine_master.mine WHERE id = %s", (other_mine,)) == 0,
              f"mine {other_mine} is outside district {district_id} and was returned")
        check("production rows follow the mine's district",
              one(cur, "SELECT count(*) FROM operations.production_period p "
                       "WHERE p.mine_id = %s", (other_mine,)) == 0)
        if other_doc_page:
            check("a document page of an out-of-scope mine is not selectable",
                  one(cur, "SELECT count(*) FROM documents.document_page WHERE id = %s",
                      (other_doc_page,)) == 0,
                  "the leak one level down")

    # ---- 2b. the views, which is where this nearly leaked -------------
    # A view reads with its OWNER's policies unless security_invoker is set.
    # Every analysis endpoint is a view over tables that are correctly locked,
    # so without this the whole surface served every district while the tables
    # underneath tested green.
    with app.transaction():
        cur = scoped(app, "all", "", "true")
        unset = cur.execute(
            """
            SELECT c.relnamespace::regnamespace || '.' || c.relname
            FROM pg_class c
            WHERE c.relkind = 'v'
              AND c.relnamespace::regnamespace::text IN
                  ('mine_master','spatial','operations','revenue',
                   'documents','governance','exploration')
              AND NOT COALESCE((SELECT option_value = 'true'
                                FROM pg_options_to_table(c.reloptions)
                                WHERE option_name = 'security_invoker'), false)
            """).fetchall()
        check(f"every view reads as its caller, not as its owner "
              f"({total_views} views)",
              not unset,
              "still reading as owner: " + ", ".join(r[0] for r in unset))

    with app.transaction():
        cur = scoped(app, "all", "", "true")
        all_conflicts = one(cur, "SELECT count(*) FROM spatial.v_protected_conflict")
        all_slippage = one(cur, "SELECT count(*) FROM revenue.v_grade_slippage")
    with app.transaction():
        cur = scoped(app, "district", str(district_id))
        seen_conflicts = one(cur, "SELECT count(*) FROM spatial.v_protected_conflict")
        seen_slippage = one(cur, "SELECT count(*) FROM revenue.v_grade_slippage")
        check(f"an analysis view is scoped too, not just its tables "
              f"(v_protected_conflict: {seen_conflicts} of {all_conflicts})",
              seen_conflicts < all_conflicts,
              "a district-scoped officer saw every district's protected-area "
              "conflicts -- the view is reading as its owner")
        check(f"a revenue view is scoped too "
              f"(v_grade_slippage: {seen_slippage} of {all_slippage})",
              seen_slippage < all_slippage,
              "grade slippage is chargeable; this is another district's money")
    with app.transaction():
        cur = scoped(app)
        check("an unscoped session reads nothing from an analysis view",
              one(cur, "SELECT count(*) FROM spatial.v_protected_conflict") == 0)

    # ---- 3. sensitive layers ----------------------------------------
    with app.transaction():
        cur = scoped(app, "all", "", "false")
        check("without clearance, sensitive reference layers are hidden",
              one(cur, "SELECT count(*) FROM spatial.reference_layer WHERE is_sensitive") == 0)
        check("without clearance, ordinary reference layers are still visible",
              one(cur, "SELECT count(*) FROM spatial.reference_layer") == plain_refs)
        check("without clearance, subsidence zones are hidden",
              one(cur, "SELECT count(*) FROM spatial.subsidence_zone") == 0)
    with app.transaction():
        cur = scoped(app, "all", "", "true")
        check("with clearance, sensitive layers are visible",
              one(cur, "SELECT count(*) FROM spatial.reference_layer WHERE is_sensitive")
              == sensitive_refs)
        check("with clearance, subsidence zones are visible",
              one(cur, "SELECT count(*) FROM spatial.subsidence_zone") > 0)

    # ---- 4. executive scope -----------------------------------------
    with app.transaction():
        cur = scoped(app, "all", "", "true")
        check("an all-scope session sees every mine",
              one(cur, "SELECT count(*) FROM mine_master.mine") == total_mines)

    # ---- 5. the application role cannot write ------------------------
    for table, sql in (("mine_master.mine", "UPDATE mine_master.mine SET mine_name = mine_name"),
                       ("spatial.mine_boundary", "DELETE FROM spatial.mine_boundary")):
        try:
            with app.transaction():
                cur = scoped(app, "all", "", "true")
                cur.execute(sql)
            check(f"the application role cannot write to {table}", False,
                  "the statement succeeded")
        except psycopg.errors.InsufficientPrivilege:
            check(f"the application role cannot write to {table}", True)
        except Exception as e:                              # noqa: BLE001
            check(f"the application role cannot write to {table}", False,
                  f"refused, but not as a privilege error: {type(e).__name__}: {e}")

    # ---- 6. enforcement, against the real database -------------------
    #
    # This section exists because the enforcement schema shipped with no
    # grants at all: it is created in db/05_enforcement.sql, after
    # 04_security.sql has already granted on the schemas that existed then,
    # so minewatch_app could not so much as count the cases. Every
    # enforcement route answered 500 while data/check_cases.py passed,
    # because that file tests api/case_store.py -- the file-backed store,
    # which has no grants to get wrong. Nothing in the ladder had ever
    # asked this schema a question as the role the API actually uses.
    with app.transaction():
        cur = scoped(app, "all", "", "true")
        try:
            cases_readable = one(cur, "SELECT count(*) FROM enforcement.case") is not None
            detail = ""
        except psycopg.errors.InsufficientPrivilege as e:
            cases_readable, detail = False, str(e).splitlines()[0]
        check("the application role can read enforcement.case at all",
              cases_readable, detail)

    # Opening a case is the one write the application makes. It must work,
    # and it must leave the two rows that make it defensible: the event that
    # records the opening, and the audit entry that chains it.
    probe = "C-CHECKSEC-PROBE"
    try:
        with app.transaction():
            cur = scoped(app, "all", "", "true")
            cur.execute(
                "INSERT INTO enforcement.case (case_id, subject_type, subject_id, "
                "finding_kind, opened_by, evidence) "
                "VALUES (%s, 'mine', %s, 'pit_beyond', 'check_security', "
                "%s::jsonb) RETURNING case_id",
                (probe, in_code, '{"area_ha": 1.5}'))
            opened = cur.fetchone() is not None
            events = one(cur, "SELECT count(*) FROM enforcement.case_event "
                              "WHERE case_id = %s", (probe,))
            audited = one(cur, "SELECT count(*) FROM governance.audit_log "
                               "WHERE entity = 'enforcement.case' AND entity_id = %s",
                          (probe,))
            check("the application role can open a case", opened)
            check("opening a case writes its first event", events == 1,
                  f"case_event rows: {events}")
            check("opening a case writes an audit entry", audited == 1,
                  f"audit rows: {audited}")
            raise _Rollback
    except _Rollback:
        pass
    except psycopg.Error as e:
        check("the application role can open a case", False,
              f"{type(e).__name__}: {str(e).splitlines()[0]}")

    # The INSERT policy, not just the SELECT one. An officer who could open a
    # case against a district they cannot read would be unable to see the
    # case they had just opened.
    try:
        with app.transaction():
            cur = scoped(app, "district", str(district_id), "false")
            cur.execute(
                "INSERT INTO enforcement.case (case_id, subject_type, subject_id, "
                "finding_kind, opened_by, evidence) "
                "VALUES ('C-CHECKSEC-OOS', 'mine', %s, 'pit_beyond', "
                "'check_security', '{\"area_ha\": 1}'::jsonb)", (out_code,))
        check("a district session cannot open a case outside its districts",
              False, "the insert succeeded")
    except psycopg.errors.InsufficientPrivilege:
        check("a district session cannot open a case outside its districts", True)
    except Exception as e:                                  # noqa: BLE001
        check("a district session cannot open a case outside its districts",
              False, f"refused, but not by the policy: {type(e).__name__}: {e}")

    # Advancing a case is an UPDATE, so the role has UPDATE -- on four columns.
    # These are the ones it must not have: the evidence a notice was served on,
    # and who opened the case. The trigger refuses them too; this proves the
    # privilege is missing as well, so a statement never reaches the trigger.
    for table, sql in (("enforcement.case (evidence)",
                        "UPDATE enforcement.case SET evidence = evidence"),
                       ("enforcement.case (opened_by)",
                        "UPDATE enforcement.case SET opened_by = opened_by"),
                       ("enforcement.case_event",
                        "DELETE FROM enforcement.case_event")):
        try:
            with app.transaction():
                cur = scoped(app, "all", "", "true")
                cur.execute(sql)
            check(f"the application role cannot write to {table}", False,
                  "the statement succeeded")
        except psycopg.errors.InsufficientPrivilege:
            check(f"the application role cannot write to {table}", True)
        except Exception as e:                              # noqa: BLE001
            check(f"the application role cannot write to {table}", False,
                  f"refused, but not as a privilege error: {type(e).__name__}: {e}")

    # ---- 7. document intake ------------------------------------------
    #
    # db/06_document_intake.sql, asserted as the role the API connects as --
    # the rung whose absence let the enforcement schema ship ungranted.
    in_mine = one(ocur, "SELECT id FROM mine_master.mine WHERE district_id = %s "
                        "LIMIT 1", (district_id,))
    try:
        with app.transaction():
            cur = scoped(app, "district", str(district_id), "false")
            cur.execute(
                "INSERT INTO documents.document "
                "(mine_id, category, title, object_key, version, status, "
                " page_count, ocr_status, uploaded_by) "
                "VALUES (%s, 'Mining Plan', 'check_security probe', "
                "'documents/probe/1/v1.pdf', 1, 'pending_approval', 1, "
                "'ocr_required', 'check_security') RETURNING id",
                (in_mine,))
            doc = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO documents.document_page "
                "(document_id, page_no, text, ocr_confidence) "
                "VALUES (%s, 1, NULL, NULL)", (doc,))
            check("a district session can file a document in its own district",
                  doc is not None)
            check("and can attach a page to it",
                  one(cur, "SELECT count(*) FROM documents.document_page "
                           "WHERE document_id = %s", (doc,)) == 1)
            raise _Rollback
    except _Rollback:
        pass
    except psycopg.Error as e:
        check("a district session can file a document in its own district",
              False, f"{type(e).__name__}: {str(e).splitlines()[0]}")

    out_mine = one(ocur, "SELECT id FROM mine_master.mine WHERE district_id <> %s "
                         "LIMIT 1", (district_id,))
    try:
        with app.transaction():
            cur = scoped(app, "district", str(district_id), "false")
            cur.execute(
                "INSERT INTO documents.document "
                "(mine_id, category, title, object_key, version, status, "
                " page_count, ocr_status, uploaded_by) "
                "VALUES (%s, 'Mining Plan', 'out of scope', "
                "'documents/probe/2/v1.pdf', 1, 'pending_approval', 1, "
                "'ocr_required', 'check_security')", (out_mine,))
        check("a district session cannot file a document elsewhere", False,
              "the insert succeeded")
    except psycopg.errors.InsufficientPrivilege:
        check("a district session cannot file a document elsewhere", True)
    except Exception as e:                                  # noqa: BLE001
        check("a district session cannot file a document elsewhere", False,
              f"refused, but not by the policy: {type(e).__name__}: {e}")

    # A filed version is a record: superseded by a new version, never edited.
    for label, sql in (("documents.document",
                        "UPDATE documents.document SET title = title"),
                       ("documents.document_page",
                        "DELETE FROM documents.document_page")):
        try:
            with app.transaction():
                cur = scoped(app, "all", "", "true")
                cur.execute(sql)
            check(f"the application role cannot rewrite {label}", False,
                  "the statement succeeded")
        except (psycopg.errors.InsufficientPrivilege,
                psycopg.errors.RaiseException):
            check(f"the application role cannot rewrite {label}", True)
        except Exception as e:                              # noqa: BLE001
            check(f"the application role cannot rewrite {label}", False,
                  f"refused, but not as expected: {type(e).__name__}: {e}")

    # ---- 7b. production returns and revenue --------------------------
    try:
        with app.transaction():
            cur = scoped(app, "district", str(district_id), "false")
            cur.execute(
                "INSERT INTO operations.production_period "
                "(mine_id, period_start, period_end, rom_tonne, entry_mode, "
                " created_by) VALUES (%s, '2099-01-01', '2099-01-31', 1, "
                "'form', 'check_security') RETURNING id", (in_mine,))
            check("a district session can file a return in its own district",
                  cur.fetchone()[0] is not None)
            raise _Rollback
    except _Rollback:
        pass
    except psycopg.Error as e:
        check("a district session can file a return in its own district",
              False, f"{type(e).__name__}: {str(e).splitlines()[0]}")

    try:
        with app.transaction():
            cur = scoped(app, "district", str(district_id), "false")
            cur.execute(
                "INSERT INTO operations.production_period "
                "(mine_id, period_start, period_end, rom_tonne, entry_mode, "
                " created_by) VALUES (%s, '2099-01-01', '2099-01-31', 1, "
                "'form', 'check_security')", (out_mine,))
        check("a district session cannot file a return elsewhere", False,
              "the insert succeeded")
    except psycopg.errors.InsufficientPrivilege:
        check("a district session cannot file a return elsewhere", True)
    except Exception as e:                                  # noqa: BLE001
        check("a district session cannot file a return elsewhere", False,
              f"refused, but not by the policy: {type(e).__name__}: {e}")

    # A payment reaches its mine through the demand, so the policy has to
    # follow the reference rather than look for a mine_id that is not there.
    out_demand = one(ocur, """
        SELECT d.id FROM revenue.royalty_demand d
        JOIN mine_master.mine m ON m.id = d.mine_id
        WHERE m.district_id <> %s LIMIT 1""", (district_id,))
    if out_demand:
        try:
            with app.transaction():
                cur = scoped(app, "district", str(district_id), "false")
                cur.execute(
                    "INSERT INTO revenue.payment "
                    "(demand_id, paid_amount, paid_on, txn_ref) "
                    "VALUES (%s, 1, '2026-01-01', 'check_security')",
                    (out_demand,))
            check("a district session cannot pay another district's demand",
                  False, "the insert succeeded")
        except psycopg.errors.InsufficientPrivilege:
            check("a district session cannot pay another district's demand",
                  True)
        except Exception as e:                              # noqa: BLE001
            check("a district session cannot pay another district's demand",
                  False, f"refused, but not by the policy: "
                         f"{type(e).__name__}: {e}")

    for label, sql in (
            ("operations.production_period",
             "UPDATE operations.production_period SET rom_tonne = rom_tonne"),
            ("revenue.royalty_demand",
             "UPDATE revenue.royalty_demand SET total_due = total_due"),
            ("revenue.payment", "DELETE FROM revenue.payment")):
        try:
            with app.transaction():
                cur = scoped(app, "all", "", "true")
                cur.execute(sql)
            check(f"the application role cannot rewrite {label}", False,
                  "the statement succeeded")
        except (psycopg.errors.InsufficientPrivilege,
                psycopg.errors.RaiseException):
            check(f"the application role cannot rewrite {label}", True)
        except Exception as e:                              # noqa: BLE001
            check(f"the application role cannot rewrite {label}", False,
                  f"refused, but not as expected: {type(e).__name__}: {e}")

    # ---- 7c. the protected-conflict cache (D17) ----------------------
    #
    # THIS SECTION IS THE WHOLE PROTECTION FOR THAT VIEW. db/11 moved the
    # spatial join into a materialized view computed by the owner, because
    # RLS made the index unusable and the query cost 1,350 ms instead of 40.
    # A materialized view cannot carry row-level security, so the policies
    # that used to protect it were replaced by two lines inside a SECURITY
    # DEFINER function. If those two lines are wrong, every district sees
    # every conflict and nothing else would notice.
    try:
        with app.transaction():
            cur = scoped(app, "all", "", "true")
            cur.execute("SELECT count(*) FROM spatial.mv_protected_conflict")
        check("the conflict cache is not readable by the application role",
              False, "a direct SELECT succeeded. 04_security.sql's ALTER "
                     "DEFAULT PRIVILEGES grants SELECT on anything added to "
                     "this schema, so the cache was readable the moment it "
                     "was created; db/11 revokes it and this is why.")
    except psycopg.errors.InsufficientPrivilege:
        check("the conflict cache is not readable by the application role", True)
    except Exception as e:                                  # noqa: BLE001
        check("the conflict cache is not readable by the application role",
              False, f"refused, but not as a privilege error: "
                     f"{type(e).__name__}: {e}")

    def conflicts(scope, districts, sensitive):
        with app.transaction():
            cur = scoped(app, scope, districts, sensitive)
            cur.execute("SELECT count(*), "
                        "count(*) FILTER (WHERE layer_type = 'eco_sensitive') "
                        "FROM spatial.v_protected_conflict")
            return cur.fetchone()

    all_total, all_eco = conflicts("all", "", "true")
    check(f"an all-scope session reads the cache through the function "
          f"({all_total} conflicts)", all_total > 0,
          "the function returns nothing at all, so the view is broken rather "
          "than merely safe")
    check("and sees eco-sensitive conflicts with clearance", all_eco > 0,
          "there are eco-sensitive reference layers in the seed; if none "
          "appear here the clearance branch is unreachable and the check "
          "below proves nothing")

    d_total, _d_eco = conflicts("district", str(district_id), "true")
    check(f"a district session sees fewer conflicts ({d_total} of {all_total})",
          0 < d_total < all_total,
          "the cache is not filtered by jurisdiction")

    _n_total, n_eco = conflicts("district", str(district_id), "false")
    check("and without clearance sees no eco-sensitive conflict at all",
          n_eco == 0,
          f"{n_eco} eco-sensitive rows reached an uncleared session. "
          f"Reporting a mine's distance from an eco-sensitive zone tells an "
          f"officer where the zone is.")

    unscoped_total, _ = conflicts("none", "", "false")
    check("an unscoped session reads no conflicts", unscoped_total == 0,
          unscoped_total)

    # ---- 7. the audit log ---------------------------------------------
    with app.transaction():
        cur = scoped(app, "all", "", "true")
        cur.execute("INSERT INTO governance.audit_log (actor, action, entity, entity_id, "
                    "after_value) VALUES ('check_security', 'READ', 'mine', '1', '{}'::jsonb) "
                    "RETURNING id, row_hash")
        audit_id, row_hash = cur.fetchone()
        check("the application role can append to the audit log",
              audit_id is not None and bool(row_hash))

    for op, sql in (("UPDATE", "UPDATE governance.audit_log SET actor = 'tampered' WHERE id = %s"),
                    ("DELETE", "DELETE FROM governance.audit_log WHERE id = %s")):
        try:
            ocur.execute(sql, (audit_id,))
            check(f"the audit log refuses {op}, even from the owner", False,
                  "the statement succeeded")
        except psycopg.errors.RaiseException:
            check(f"the audit log refuses {op}, even from the owner", True)
        except Exception as e:                              # noqa: BLE001
            check(f"the audit log refuses {op}, even from the owner", False,
                  f"{type(e).__name__}: {e}")

    check("the audit chain is intact",
          one(ocur, "SELECT count(*) FROM governance.verify_audit_chain()") == 0,
          "verify_audit_chain() reported a broken row")

    # A verifier nobody has seen fail is not a verifier. Tamper inside a
    # transaction with the guard trigger disabled, confirm detection, roll back.
    with psycopg.connect(args.dsn) as tamper:
        tcur = tamper.cursor()
        tcur.execute("ALTER TABLE governance.audit_log DISABLE TRIGGER trg_audit_append_only")
        tcur.execute("UPDATE governance.audit_log SET actor = 'tampered' WHERE id = %s", (audit_id,))
        tcur.execute("SELECT broken_id, reason FROM governance.verify_audit_chain()")
        row = tcur.fetchone()
        check("a tampered row is detected by the chain verifier",
              row is not None and row[0] == audit_id,
              f"verifier returned {row}")
        tamper.rollback()

    check("the chain is intact again after the rollback",
          one(ocur, "SELECT count(*) FROM governance.verify_audit_chain()") == 0)

    # Leave the database as found: the appended row is real audit history, so
    # it stays. Nothing else was committed.
    print()
    if checks < 47:
        print(f"FAILED - only {checks} checks ran; this file should assert far more")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. Jurisdiction is enforced by the database, "
          f"and the audit log cannot be rewritten.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
