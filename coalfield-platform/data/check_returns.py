#!/usr/bin/env python3
"""
Does api/returns.py refuse what db/01_schema.sql refuses?

    python data/check_returns.py

No database. The constraints are read out of db/01_schema.sql and compared to
the module that validates a filing before it reaches them, because the two
failure modes are opposite and both bad: a rule only in SQL reaches the clerk
as "new row for relation violates check constraint", and a rule only in Python
is one psql does not enforce.

THE MONTH RULE IS HERE AND NOT IN SQL, deliberately, and this says so out
loud. operations.production_period has no constraint requiring a period to be
a calendar month -- a return for 15 Jan to 14 Feb satisfies every CHECK and
the UNIQUE key, and lands in the January quarter carrying half of February,
making its royalty demand wrong with nothing to show for it. Until that is a
constraint, it is a rule this module enforces and this file records as
unenforced below.
"""

import datetime as dt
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


def refuses(name, row, fragment=None):
    try:
        rtn.validate_return(row)
        check(name, False, "the return was accepted")
    except rtn.ReturnError as e:
        check(name, fragment is None or fragment in str(e).lower(),
              f"refused, but for the wrong reason: {e}")


def main():
    print("MineWatch - production returns and payments\n")
    schema = (ROOT / "db" / "01_schema.sql").read_text(encoding="utf-8")

    # ---- 1. the module and the schema agree on entry_mode -------------
    m = re.search(r"entry_mode\s+TEXT NOT NULL CHECK \(entry_mode IN \(([^)]*)\)\)",
                  schema)
    check("the entry_mode constraint was found in db/01_schema.sql", bool(m),
          "the pattern matched nothing, so the comparison below is vacuous")
    if m:
        sql_modes = tuple(sorted(re.findall(r"'([^']+)'", m.group(1))))
        check(f"entry_mode values match the schema ({', '.join(sql_modes)})",
              sql_modes == tuple(sorted(rtn.ENTRY_MODES)),
              f"python={sorted(rtn.ENTRY_MODES)} sql={list(sql_modes)}")

    for col in ("rom_tonne", "ob_removed_cum", "beneficiated_tonne"):
        check(f"{col} is non-negative in the schema",
              f"CHECK ({col} >= 0)" in schema,
              f"no non-negativity constraint on {col}; the module below "
              f"enforces one that nothing backs")

    check("the schema does NOT constrain a period to a calendar month, so "
          "api/returns.py must",
          not re.search(r"CHECK\s*\(\s*period_start.*day", schema, re.I),
          "a constraint now exists; move the rule there and delete it here")

    # ---- 2. a good return ---------------------------------------------
    good = {"mine_code": "ABC/OC/0001", "period_start": "2026-04-01",
            "period_end": "2026-04-30", "rom_tonne": "12,500.50",
            "ob_removed_cum": 40000, "working_days": 26}
    r = rtn.validate_return(good)
    check("a well-formed return is accepted", r["rom_tonne"] == 12500.5,
          r["rom_tonne"])
    check("thousands separators are read, not refused",
          r["rom_tonne"] == 12500.5)
    check("period_end is derived when omitted",
          rtn.validate_return({**good, "period_end": None})["period_end"]
          == dt.date(2026, 4, 30))
    check("a date in dd-mm-yyyy is read too",
          rtn.validate_return({**good, "period_start": "01-04-2026",
                               "period_end": "30-04-2026"})["period_start"]
          == dt.date(2026, 4, 1))

    # ---- 3. what it refuses -------------------------------------------
    refuses("a return with no mine_code", {**good, "mine_code": ""}, "mine_code")
    refuses("a period that does not start a month",
            {**good, "period_start": "2026-04-15", "period_end": "2026-05-14"},
            "first of a month")
    refuses("a period_end that does not close the month",
            {**good, "period_end": "2026-04-28"}, "close the month")
    refuses("negative production", {**good, "rom_tonne": -1}, "negative")
    refuses("production that is not a number", {**good, "rom_tonne": "lots"},
            "not a number")
    refuses("no production figure at all", {**good, "rom_tonne": None},
            "required")
    refuses("a saleable fraction larger than run-of-mine",
            {**good, "beneficiated_tonne": 99999}, "exceeds")
    refuses("more working days than the month has",
            {**good, "working_days": 45}, "not possible")
    refuses("a date this platform cannot read",
            {**good, "period_start": "April 2026"}, "not a date")

    # ---- 4. bulk files -------------------------------------------------
    rows = rtn.rows_from_csv(
        b"Mine Code,Period Start,ROM,OB\nX/1,2026-04-01,100,200\n"
        b"\nX/1,2026-05-01,110,210\n")
    check("a CSV is read, blank rows skipped", len(rows) == 2, len(rows))
    check("headings are matched case- and separator-insensitively",
          rows[0]["mine_code"] == "X/1" and rows[0]["rom_tonne"] == "100",
          rows[0])
    check("the row number is carried for the error message",
          rows[0]["_row"] == 2 and rows[1]["_row"] == 4,
          [r["_row"] for r in rows])
    try:
        rtn.rows_from_csv(b"mine_code,period_start,rom_tonnes\nX,2026-04-01,1\n")
        check("an unrecognised column is refused by name", False,
              "the file was accepted; a misspelt heading would file zeros")
    except rtn.ReturnError as e:
        check("an unrecognised column is refused by name",
              "rom_tonnes" in str(e), str(e))
    for name, data in (("an empty file", b""),
                       ("a file with only headings", b"mine_code,period_start\n")):
        try:
            rtn.rows_from_csv(data)
            check(f"{name} is refused", False, "it was accepted")
        except rtn.ReturnError:
            check(f"{name} is refused", True)

    # ---- 5. payments ---------------------------------------------------
    today = dt.date(2026, 10, 2)
    p = rtn.validate_payment({"demand_id": "7", "paid_amount": "1,000.25",
                              "paid_on": "2026-09-30"}, today=today)
    check("a payment is accepted and normalised",
          (p["demand_id"], p["paid_amount"]) == (7, 1000.25), p)
    check("paid_on defaults to today",
          rtn.validate_payment({"demand_id": 1, "paid_amount": 5},
                               today=today)["paid_on"] == today)
    # An overpayment is NOT refused: interest, a consolidated transfer and a
    # treasury rounding difference all produce one, and refusing them makes
    # the clerk record something untrue.
    check("an overpayment is allowed",
          rtn.validate_payment({"demand_id": 1, "paid_amount": 10 ** 9},
                               today=today)["paid_amount"] == 10 ** 9)
    for name, body, frag in (
            ("a payment with no demand", {"paid_amount": 5}, "demand_id"),
            ("a payment of nothing", {"demand_id": 1, "paid_amount": 0}, "zero"),
            ("a negative payment", {"demand_id": 1, "paid_amount": -5}, "negative"),
            ("a future-dated payment",
             {"demand_id": 1, "paid_amount": 5, "paid_on": "2099-01-01"},
             "future")):
        try:
            rtn.validate_payment(body, today=today)
            check(f"{name} is refused", False, "it was accepted")
        except rtn.ReturnError as e:
            check(f"{name} is refused", frag in str(e).lower(), str(e))

    # ---- 6. quarters ----------------------------------------------------
    for day, want in ((dt.date(2026, 2, 14), dt.date(2026, 1, 1)),
                      (dt.date(2026, 7, 1), dt.date(2026, 7, 1)),
                      (dt.date(2026, 12, 31), dt.date(2026, 10, 1))):
        got = rtn.quarter_of(day)[0]
        check(f"{day} falls in the quarter beginning {want}", got == want, got)

    print()
    if checks < 35:
        print(f"FAILED - only {checks} checks ran; this file should assert more")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. A filing is refused here for the same "
          f"reasons the database would refuse it, and for the one it cannot.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
