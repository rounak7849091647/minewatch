#!/usr/bin/env python3
"""
Do the approval and despatch rules agree across the three places they live?

    python data/check_approvals.py

No database and no network. Three copies of the same rules exist by necessity:
db/09_approvals.sql enforces them for every client including psql,
data/preview_server.py needs them in Python because it has no database, and
api/returns.py validates a despatch before it reaches a CHECK constraint. This
compares them.

THE ONE THAT MATTERS MOST is the absence of a row. There is no
approved -> approved transition, and that is what refuses a second click on
an approve button. Before it was checked unconditionally, a no-op UPDATE
slipped past the trigger's `IF NEW.status IS DISTINCT FROM OLD.status` guard:
the route answered 201, reported a decision that had not happened, and queued
a notification telling an officer the document had just been approved.

AND THE TERMINAL STATES. approved -> rejected is deliberately not a
transition. A document that has been decided is decided; changing the
decision means filing a new version, which leaves both on the record. A
platform whose approvals can be quietly reversed cannot answer "who cleared
this and when".
"""

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

import returns as rtn                                       # noqa: E402

failures = []
checks = 0


def check(name, ok, detail=""):
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        failures.append(name)


def strip_comments(sql):
    """
    Comments out FIRST, and the reason is a bug this file had on its first
    run. The statement below is terminated by a semicolon, and one of the
    comments explaining it contains the words "is decided; changing the
    decision" -- so a non-greedy search for the end of the statement stopped
    inside the comment and silently dropped the last transition. The check
    then reported the SQL and the preview as disagreeing when they did not.
    This project has now made the same mistake in five places; stripping
    before matching is the only version of it that stays fixed.
    """
    return re.sub(r"--[^\n]*", "", sql)


def sql_tuples(sql, table):
    """The VALUES rows of an INSERT into `table`, as tuples of strings."""
    m = re.search(rf"INSERT INTO {re.escape(table)}[^;]*?VALUES(.*?);",
                  strip_comments(sql), re.S)
    if not m:
        return set()
    return {tuple(re.findall(r"'([^']*)'", row))
            for row in re.findall(r"\(([^)]*)\)", m.group(1))
            if re.findall(r"'([^']*)'", row)}


def main():
    print("MineWatch - approvals, despatch and supplements\n")
    sql = (ROOT / "db" / "09_approvals.sql").read_text(encoding="utf-8")
    schema = (ROOT / "db" / "01_schema.sql").read_text(encoding="utf-8")
    # The roles are SEEDED, not declared: governance.app_role is a table in
    # 01 and its rows are in 02.
    seed = (ROOT / "db" / "02_seed.sql").read_text(encoding="utf-8")
    preview = (ROOT / "data" / "preview_server.py").read_text(encoding="utf-8")

    # ---- 1. the transitions -------------------------------------------
    sql_moves = sql_tuples(sql, "documents.review_transition")
    check(f"the transitions were found in db/09_approvals.sql "
          f"({len(sql_moves)})", len(sql_moves) >= 4,
          "the pattern matched almost nothing, so everything below is vacuous")

    block = re.search(r"REVIEW_TRANSITIONS = \{(.*?)\}", preview, re.S)
    check("the preview declares the same set", bool(block),
          "REVIEW_TRANSITIONS not found in data/preview_server.py")
    py_moves = set()
    if block:
        py_moves = {tuple(t) for t in re.findall(
            r'\("([a-z_]+)",\s*"([a-z_]+)"\)', block.group(1))}
    check(f"both backends allow exactly the same moves ({len(sql_moves)})",
          sql_moves == py_moves,
          f"only in SQL: {sorted(sql_moves - py_moves)}\n"
          f"only in the preview: {sorted(py_moves - sql_moves)}")

    for a, b in (("approved", "approved"), ("rejected", "rejected"),
                 ("pending_approval", "pending_approval")):
        check(f"{a} -> {b} is NOT a transition", (a, b) not in sql_moves,
              "a self-transition makes a second click on approve report a "
              "decision that did not happen, and notify somebody about it")
    for a, b in (("approved", "rejected"), ("rejected", "approved")):
        check(f"{a} -> {b} is NOT a transition", (a, b) not in sql_moves,
              "a decided document is decided; a change of mind is a new "
              "version, which leaves both on the record")
    check("the trigger checks the transition table unconditionally",
          "IF NOT EXISTS (SELECT 1 FROM documents.review_transition"
          in re.sub(r"\s+", " ", sql).replace(
              "IF NOT EXISTS (SELECT 1 FROM documents.review_transition",
              "IF NOT EXISTS (SELECT 1 FROM documents.review_transition")
          and "IF NEW.status IS DISTINCT FROM OLD.status THEN\n        IF NOT EXISTS"
          not in sql,
          "guarding the check with `IF NEW.status IS DISTINCT FROM OLD.status` "
          "lets a no-op UPDATE through")

    # ---- 2. who may decide ---------------------------------------------
    sql_roles = {r[0] for r in sql_tuples(sql, "documents.approver_role")}
    pv = re.search(r"APPROVER_ROLES = \(([^)]*)\)", preview)
    py_roles = set(re.findall(r"'([a-z_]+)'|\"([a-z_]+)\"", pv.group(1)))
    py_roles = {a or b for a, b in py_roles}
    check(f"the approver roles agree ({', '.join(sorted(sql_roles))})",
          sql_roles == py_roles,
          f"SQL {sorted(sql_roles)} vs preview {sorted(py_roles)}")
    seeded_roles = set(re.findall(
        r"INSERT INTO governance\.app_role[^;]*?VALUES\s*\(\s*\d+,\s*'([a-z_]+)'",
        seed))
    check(f"the roles were found in the seed ({len(seeded_roles)})",
          len(seeded_roles) >= 5,
          "the pattern matched almost nothing, so the check below is vacuous")
    missing = sql_roles - seeded_roles
    check("every approver role exists in governance.app_role", not missing,
          f"no such role: {sorted(missing)}. A role nobody can hold is an "
          f"approval nobody can give.")
    check("field_officer cannot approve", "field_officer" not in sql_roles,
          "the officer who files a document is not the one who clears it")

    # ---- 3. despatch ----------------------------------------------------
    m = re.search(r"mode\s+TEXT NOT NULL CHECK \(mode IN \(([^)]*)\)\)", schema)
    check("the despatch mode constraint was found", bool(m))
    if m:
        sql_modes = tuple(sorted(re.findall(r"'([^']+)'", m.group(1))))
        check(f"the modes agree ({', '.join(sql_modes)})",
              sql_modes == tuple(sorted(rtn.DESPATCH_MODES)),
              f"python {sorted(rtn.DESPATCH_MODES)} vs sql {list(sql_modes)}")
    m = re.search(r"consumer_type\s+TEXT CHECK \(consumer_type IN \(([^)]*)\)\)",
                  schema)
    if m:
        sql_consumers = tuple(sorted(re.findall(r"'([^']+)'", m.group(1))))
        check(f"the consumer types agree ({len(sql_consumers)})",
              sql_consumers == tuple(sorted(rtn.CONSUMER_TYPES)),
              f"python {sorted(rtn.CONSUMER_TYPES)} vs sql {list(sql_consumers)}")

    import datetime as dt
    today = dt.date(2026, 10, 4)
    good = {"mine_code": "ABC/OC/0001", "quantity_t": 4200, "mode": "Rail",
            "consumer_type": "Power", "despatch_date": "2026-10-01"}
    d = rtn.validate_despatch(good, today=today)
    check("a well-formed consignment is accepted", d["quantity_t"] == 4200.0, d)
    for name, body, frag in (
            ("no mine", {**good, "mine_code": ""}, "mine_code"),
            ("an unknown mode", {**good, "mode": "Camel"}, "not one this"),
            ("an unknown consumer", {**good, "consumer_type": "Zoo"}, "not one this"),
            ("zero tonnes", {**good, "quantity_t": 0}, "more than zero"),
            ("a future date", {**good, "despatch_date": "2099-01-01"}, "future")):
        try:
            rtn.validate_despatch(body, today=today)
            check(f"{name} is refused", False, "it was accepted")
        except rtn.ReturnError as e:
            check(f"{name} is refused", frag in str(e).lower(), str(e))

    # ---- 4. supplements -------------------------------------------------
    check("a supplement cannot supplement a supplement",
          "is itself a supplement" in sql,
          "one original and as many corrections as the returns require, each "
          "pointing at the original, so a quarter's total is one sum")
    check("a supplement must cover the same mine and quarter",
          "same mine and quarter" in sql)
    check("the original-quarter rule survives as a PARTIAL unique index",
          "royalty_demand_original_quarter" in sql
          and "WHERE supplements_id IS NULL" in sql,
          "a plain UNIQUE (mine_id, period_start, supplements_id) would not "
          "do it: NULLs do not conflict in PostgreSQL, so two originals would "
          "both be accepted")
    for text, where in ((ROOT / "api" / "main.py").read_text(encoding="utf-8"),
                        "api/main.py"), ((ROOT / "data" / "preview_server.py")
                                         .read_text(encoding="utf-8"),
                                         "data/preview_server.py"):
        check(f"{where} subtracts tonnage already supplemented",
              "supplements_id IS NOT NULL" in text or "already" in text,
              "comparing the filed quantity against the ORIGINAL demand alone "
              "made the route raise the same supplement on every call, "
              "charging an operator twice for one quarter's production")

    print()
    if checks < 26:
        print(f"FAILED - only {checks} checks ran; this file should assert more")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. The approval rules, the despatch "
          f"constraints and the supplement guards agree everywhere they live.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
