#!/usr/bin/env python3
"""
Does the notification layer tell the truth about whether it can send?

    python data/check_notify.py

No network and no database. Everything here is about one distinction, which
db/08_notifications.sql keeps as two states and this file refuses to let
collapse:

  unsendable  nothing is configured. Normal for a prototype.
  failed      something was configured, was tried, and refused.

A platform that reported both the same way would hide a misconfigured mail
host behind a state that looks expected, and a department would discover in an
enquiry that six months of notices were never delivered. That is the exact
failure this whole schema exists to prevent one level up, so it would be a
poor place to introduce it.

THE STATES ARE COMPARED TO THE SCHEMA'S OWN CHECK CONSTRAINT, because a state
api/notify.py can return and the database will not accept is a 500 at the
moment an officer acts.
"""

import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

import notify                                               # noqa: E402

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


def with_backend(url):
    os.environ["MINEWATCH_NOTIFY"] = url
    return notify.status()


def main():
    print("MineWatch - notifications\n")
    schema = (ROOT / "db" / "08_notifications.sql").read_text(encoding="utf-8")

    # ---- 1. the states the schema allows -----------------------------
    m = re.search(r"state\s+TEXT NOT NULL DEFAULT 'queued'\s*"
                  r"CHECK \(state IN \(([^)]*)\)\)", schema)
    check("the state constraint was found in db/08_notifications.sql", bool(m),
          "the pattern matched nothing, so the comparison below is vacuous")
    sql_states = set(re.findall(r"'([^']+)'", m.group(1))) if m else set()
    check(f"the schema allows exactly the states it should ({len(sql_states)})",
          sql_states == {"queued", "sent", "failed", "unsendable"}, sql_states)

    # Every state deliver() can return must be one the database will store.
    produced = set()
    for url in ("none", "", "carrierpigeon://x", "smtp://127.0.0.1:9",
                "smtp://127.0.0.1:9?from=a@b.invalid",
                "webhook+http://127.0.0.1:9/x"):
        os.environ["MINEWATCH_NOTIFY"] = url
        produced.add(notify.deliver("a@b.invalid", "s", "b")[0])
    check(f"every state deliver() returns is one the schema accepts "
          f"({', '.join(sorted(produced))})",
          produced <= sql_states, sorted(produced - sql_states))

    # ---- 2. the honest default ---------------------------------------
    st = with_backend("none")
    check("with nothing configured, can_send is false", st["can_send"] is False)
    check("and it says why, at length", st["why_not"] and len(st["why_not"]) > 80,
          st["why_not"])
    check("and the reason distinguishes itself from a failing backend",
          "not the same as a backend that is failing" in (st["why_not"] or ""),
          st["why_not"])
    state, backend, detail = notify.deliver("a@b.invalid", "s", "b")
    check("an unconfigured send is 'unsendable', never 'failed'",
          state == "unsendable", state)
    check("and it is recorded against the 'none' backend", backend == "none")

    # ---- 3. a configured backend that cannot deliver -------------------
    with_backend("smtp://127.0.0.1:9?from=mines@example.gov.in")
    state, backend, detail = notify.deliver("a@b.invalid", "s", "b")
    check("a configured backend that refuses is 'failed', not 'unsendable'",
          state == "failed", state)
    check("and carries what went wrong", "Refused" in (detail or "")
          or "refused" in (detail or "").lower(), detail)

    with_backend("smtp://127.0.0.1:9")
    state, _b, detail = notify.deliver("a@b.invalid", "s", "b")
    check("an smtp URL with no ?from= is refused before connecting",
          state == "failed" and "from" in (detail or ""), detail)

    with_backend("carrierpigeon://x")
    state, _b, detail = notify.deliver("a@b.invalid", "s", "b")
    check("an unknown backend names itself and lists the real ones",
          state == "failed" and "carrierpigeon" in (detail or "")
          and "webhook" in (detail or ""), detail)

    with_backend("webhook://gateway.example.in/send")
    state, _b, detail = notify.deliver("", "s", "b")
    check("a recipient with no address is 'failed', with the reason",
          state == "failed" and "recipient" in (detail or ""), detail)

    # ---- 4. plaintext is opt-in and visible ---------------------------
    check("webhook:// is not plaintext",
          with_backend("webhook://gateway.example.in/x")["plaintext"] is False)
    st = with_backend("webhook+http://gateway.internal/x")
    check("webhook+http:// is plaintext, and says so on the status page",
          st["plaintext"] is True and st["can_send"] is True, st)

    # ---- 5. what the messages actually say ----------------------------
    subject, body = notify.case_assigned(
        "C-ABC-2026-01-01", "notice_served", "ABC/OC/0001",
        note="served by hand", actor="area.officer")
    for want in ("C-ABC-2026-01-01", "notice served", "ABC/OC/0001"):
        check(f"a case message carries {want!r}", want in subject + body,
              subject + body)
    check("and says the evidence is frozen, so nobody re-derives it",
          "frozen" in body, body)
    subject, body = notify.demand_due("ABC/OC/0001", "2026-07-01", "4224000.00",
                                      "2026-11-01", "4224000.00")
    for want in ("ABC/OC/0001", "2026-11-01", "4224000.00"):
        check(f"a demand message carries {want!r}", want in subject + body,
              subject + body)
    check("and does not claim to be a statutory notice",
          "not a demand notice" in body, body)

    # ---- 6. the schema has somewhere to send to -----------------------
    check("db/08_notifications.sql gives app_user an email and a phone",
          "ADD COLUMN IF NOT EXISTS email" in schema
          and "ADD COLUMN IF NOT EXISTS phone" in schema,
          "without an address, 'notify the assignee' cannot be expressed")
    check("and the seeded addresses are at a domain that can never resolve",
          "minewatch.invalid" in schema,
          "a plausible-looking demo address is how a test message reaches a "
          "real inbox")

    os.environ.pop("MINEWATCH_NOTIFY", None)
    print()
    if checks < 22:
        print(f"FAILED - only {checks} checks ran; this file should assert more")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. The platform knows the difference "
          f"between nothing to send with and a send that failed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
