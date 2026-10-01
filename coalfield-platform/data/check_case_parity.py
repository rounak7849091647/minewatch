"""
The case rules exist twice. They have to say the same thing.

    python data/check_case_parity.py

`api/cases.py` enforces the workflow for the preview server;
`db/05_enforcement.sql` enforces it in Postgres for every other client, psql
included. Two copies of a rule is a rule that holds until one of them is
edited alone -- this project has already paid for that once with grade bands
(DECISIONS.md D5), where four lookups gave three answers and real PostGIS
flagged an honest mine for royalty it did not owe.

This needs no database: it reads the SQL as text and compares it to the Python.
"""

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

import cases as C                                               # noqa: E402

SQL = (ROOT / "db" / "05_enforcement.sql").read_text(encoding="utf-8")
SCHEMA = (ROOT / "db" / "01_schema.sql").read_text(encoding="utf-8")
SCHEMA_SECURITY = (ROOT / "db" / "04_security.sql").read_text(encoding="utf-8")

FAILURES = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f"\n       {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def sql_transitions():
    block = re.search(
        r"INSERT INTO enforcement\.transition \(from_state, to_state\) VALUES(.*?);",
        SQL, re.S)
    if not block:
        return set()
    return set(re.findall(r"\('([a-z_]+)','([a-z_]+)'\)", block.group(1)))


def sql_states():
    m = re.search(r"state\s+TEXT NOT NULL DEFAULT 'open'\s*"
                  r"CHECK \(state IN \((.*?)\)\)", SQL, re.S)
    return set(re.findall(r"'([a-z_]+)'", m.group(1))) if m else set()


def run():
    print("MineWatch - do the case rules agree across the two backends?\n")

    py = {(f, t) for f, tos in C.TRANSITIONS.items() for t in tos}
    sq = sql_transitions()
    check("the transition tables are identical", py == sq,
          f"only in Python: {sorted(py - sq)}\n       only in SQL: {sorted(sq - py)}")

    check("the state lists are identical", set(C.TRANSITIONS) == sql_states(),
          f"python={sorted(C.TRANSITIONS)} sql={sorted(sql_states())}")

    terminal_py = {s for s, nxt in C.TRANSITIONS.items() if not nxt}
    terminal_sql = {s for s in sql_states()
                    if not any(f == s for f, _ in sq)}
    check("the terminal states are identical", terminal_py == terminal_sql,
          f"python={sorted(terminal_py)} sql={sorted(terminal_sql)}")

    # The guards that make the model worth anything, each named in the SQL.
    check("SQL freezes the evidence at open",
          "evidence is frozen at open" in SQL)
    check("SQL refuses to change a terminal case",
          "cannot be changed; open a new case" in SQL)
    check("SQL requires assigned_to to assign",
          "assigned_to is required to assign a case" in SQL)
    check("SQL refuses a case with empty evidence",
          "evidence_not_empty" in SQL)
    check("SQL makes case_event append-only",
          "case_event is append-only" in SQL)
    check("SQL writes an audit row when a case opens",
          "governance.audit_log" in SQL and "case.open" in SQL)
    check("SQL stores the evidence as a digest, not a copy",
          "evidence_sha256" in SQL)

    # Both hash chains must cover the same fields in the same order, or the
    # preview server's chain proves nothing about the database's.
    trigger = re.search(r"NEW\.row_hash := encode\(digest\((.*?)'sha256'\)",
                        SCHEMA, re.S)
    check("the audit hash chain covers the same fields in both",
          trigger is not None
          and [f.strip() for f in
               re.findall(r"NEW\.(\w+)", trigger.group(1))]
          == ["prev_hash", "actor", "action", "entity", "entity_id",
              "after_value", "occurred_at"],
          "the SQL trigger's digest material has changed; api/cases.py "
          "row_hash() must change with it")

    # One verifier, in governance, defined in 04_security.sql. The
    # enforcement schema must NOT define a second one -- two functions
    # computing the same digest is the grade-band mistake (D5) again, and the
    # two copies had already drifted in their wording before they were run
    # together.
    check("the enforcement schema does not define a rival chain verifier",
          "FUNCTION enforcement.verify_audit_chain" not in SQL)
    check("the one verifier starts from the same genesis as Python",
          "repeat('0', 64)" in SCHEMA_SECURITY and C.GENESIS == "0" * 64)

    print()
    if FAILURES:
        print(f"FAILED - {len(FAILURES)} check(s)")
        return 1
    print("case rules: both backends agree")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
