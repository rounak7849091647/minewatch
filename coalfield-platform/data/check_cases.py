"""
The case workflow, and whether the audit chain actually detects tampering.

    python data/check_cases.py

An audit log nobody has tried to forge is a claim, not a control. The last
group of checks here edits a stored case the way someone covering a tracks
would -- changes a figure, deletes an inconvenient entry, rewrites an actor --
and requires the chain to say so.
"""

import json
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

import cases as C                                               # noqa: E402
import case_store as CS                                         # noqa: E402

FAILURES = []

EVIDENCE = {"change_outside_sanctioned_boundary_ha": 36.12,
            "early_scene": "S2B_45QTD_20230211_0_L2A",
            "late_scene": "S2B_45QTD_20251117_0_L2A",
            "threshold": -0.25, "authoritative_boundary": True}

FINDING = {"subject_type": "lease", "subject_id": "TS/ML/0001",
           "finding_kind": "pit_beyond_boundary"}


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def refuses(name, fn, expect):
    try:
        fn()
        check(name, False, "it was allowed")
    except C.CaseError as e:
        check(name, expect in str(e), f"wrong reason: {e}")


def run():
    tmp = pathlib.Path(tempfile.mkdtemp())
    store = CS.CaseStore(tmp / "cases.json")

    # ---------------------------------------------------------- opening
    case = store.open_case(actor="field.officer", finding=FINDING,
                           evidence=EVIDENCE, severity="critical")
    check("a case opens from a finding", case["state"] == "open")
    check("the evidence is stored as given",
          case["evidence"]["change_outside_sanctioned_boundary_ha"] == 36.12)
    check("the opening is in the history", len(case["history"]) == 1)
    # The id goes in a URL path. A mine code carries slashes, so an id derived
    # from one needs %2F to survive a request -- and the gateway in front of
    # this may normalise that back to a slash or refuse it. The detail view
    # 404'd on exactly this before the id was made path-safe.
    check("the case id is safe in a URL path without escaping",
          re.fullmatch(r"[A-Za-z0-9._-]+", case["case_id"]) is not None
          and "/" not in case["case_id"],
          case["case_id"])
    check("the subject keeps its real identifier",
          case["subject_id"] == "TS/ML/0001")

    refuses("a case with no evidence is refused",
            lambda: store.open_case(actor="x", finding=FINDING, evidence={}),
            "evidence is required")
    refuses("a case with no actor is refused",
            lambda: store.open_case(actor="", finding=FINDING,
                                    evidence=EVIDENCE),
            "actor is required")
    refuses("a subject id with odd characters is refused",
            lambda: store.open_case(actor="x", evidence=EVIDENCE,
                                    finding={**FINDING,
                                             "subject_id": "a; DROP TABLE"}),
            "letters, digits")

    # two cases on one finding in one day must both survive
    second = store.open_case(actor="field.officer", finding=FINDING,
                             evidence=EVIDENCE)
    check("a second case on the same finding gets its own id",
          second["case_id"] != case["case_id"] and store.get(case["case_id"]))

    # ------------------------------------------------------- transitions
    cid = case["case_id"]
    refuses("a notice cannot be served before anyone is assigned",
            lambda: store.advance(cid, actor="a", to_state="notice_served"),
            "cannot go to notice_served")
    refuses("assigning with nobody to assign to is refused",
            lambda: store.advance(cid, actor="a", to_state="assigned"),
            "assigned_to is required")

    c = store.advance(cid, actor="area.officer", to_state="assigned",
                      assigned_to="field.officer")
    check("a case can be assigned", c["state"] == "assigned"
          and c["assigned_to"] == "field.officer")

    c = store.advance(cid, actor="field.officer", to_state="notice_served",
                      note="MMDR s.21(1) show cause served")
    check("a notice can then be served", c["state"] == "notice_served")

    c = store.advance(cid, actor="field.officer", to_state="closed",
                      note="penalty paid")
    check("a case can be closed", c["state"] == "closed" and c["closed_at"])

    refuses("a closed case cannot be reopened by writing to it",
            lambda: store.advance(cid, actor="a", to_state="assigned",
                                  assigned_to="b"),
            "cannot be changed")

    refuses("a dismissal without a reason is refused",
            lambda: store.advance(second["case_id"], actor="a",
                                  to_state="dismissed"),
            "note is required")
    d = store.advance(second["case_id"], actor="area.officer",
                      to_state="dismissed", note="duplicate of the first case")
    check("a dismissal with a reason is allowed", d["state"] == "dismissed")

    check("history records every step with its actor",
          [h["state"] for h in store.get(cid)["history"]]
          == ["open", "assigned", "notice_served", "closed"])

    # ------------------------------------------------------------ audit
    v = store.verify()
    check("the chain is intact after a normal run", v["intact"], str(v))
    check("every mutation produced an audit entry",
          v["entries"] == 6, f"got {v['entries']}")
    check("audit can be filtered to one case",
          len(store.audit(case_id=cid)) == 4)

    # --------------------------------------------------------- tampering
    # The figure in the case file is changed, as somebody reducing a penalty
    # would. The audit row holds a digest of the evidence, so it no longer
    # matches what the case says.
    path = tmp / "cases.json"
    doc = json.loads(path.read_text())
    doc["cases"][0]["evidence"]["change_outside_sanctioned_boundary_ha"] = 3.6
    path.write_text(json.dumps(doc))
    reread = CS.CaseStore(path)
    tampered = reread.get(cid)
    recomputed = C._audit_payload(tampered)["evidence_sha256"]
    recorded = [e for e in reread.audit(case_id=cid)
                if e["action"] == "case.open"][0]["after_value"]["evidence_sha256"]
    check("an edited figure no longer matches its audit digest",
          recomputed != recorded)

    # An audit entry deleted outright.
    apath = tmp / "cases_audit.json"
    doc = json.loads(apath.read_text())
    removed = doc["entries"].pop(2)
    apath.write_text(json.dumps(doc))
    v = CS.CaseStore(path).verify()
    check("a deleted audit entry breaks the chain", not v["intact"], str(v))
    check("the break is reported at the point it happens",
          v["problems"] and v["problems"][0]["index"] == 2, str(v["problems"]))

    # Put it back, then rewrite who did it. `removed` is the same object that
    # goes back into the list, so the true actor is kept before it is edited.
    true_actor = removed["actor"]
    doc["entries"].insert(2, removed)
    doc["entries"][2]["actor"] = "somebody.else"
    apath.write_text(json.dumps(doc))
    v = CS.CaseStore(path).verify()
    check("a rewritten actor breaks the chain", not v["intact"], str(v))

    # ------------------------------------------------- store durability
    doc["entries"][2]["actor"] = true_actor
    apath.write_text(json.dumps(doc))
    again = CS.CaseStore(path)
    check("cases survive a restart", again.get(cid) is not None
          and again.get(cid)["state"] == "closed")
    check("the chain verifies again once the edit is undone",
          again.verify()["intact"])

    s = C.summarise(again.list())
    check("the summary counts states", s["total"] == 2 and s["open_total"] == 0,
          str(s))

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("cases: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
