"""
A finding becomes a case, and the case remembers who did what.

WHY THIS EXISTS. Everything else in this platform is read-only: 83 endpoints
that compute an answer and forget it. An officer can look at a breach, draft a
notice from it, and then close the browser, at which point the platform knows
nothing about whether anyone acted. That is precisely the failure the notice
composer was written against -- India's Mining Surveillance System raises
hundreds of triggers and roughly half sit unactioned, and nobody can tell
which half, because nothing records the acting.

THE EVIDENCE SNAPSHOT, WHICH IS THE POINT OF THIS FILE. A case stores the
numbers as they stood when it was opened: the hectares, the scene identifiers,
the threshold. It does NOT re-derive them later. Detectors get retuned and
imagery gets reprocessed, and a case whose figures silently move between the
notice being served and the hearing is worse than no case at all -- the
operator's counsel only has to show the number changed once. So the snapshot is
written at open and never updated; a re-run that disagrees opens a NEW case
against the same finding and both are visible.

THE TRANSITIONS ARE A TABLE, NOT A CONVENTION. `TRANSITIONS` below is the only
statement of what may follow what. A closed case cannot be reopened by writing
to it -- that would erase the record of it having been closed - and a notice
cannot be served on a case nobody has been assigned to answer for.

THE AUDIT CHAIN IS MIRRORED, NOT REIMPLEMENTED. `db/01_schema.sql` hashes
audit rows in a Postgres trigger; this hashes them identically in Python for
the preview server, which has no database. `data/check_case_parity.py` proves
the two produce the same digest for the same input, because an audit chain that
differs between backends proves nothing about either.
"""

import datetime as dt
import hashlib
import json
import re

# Where a case can go from where it is. The empty tuples are terminal on
# purpose: a record of a closed case is evidence, and editing it away is the
# behaviour this whole module exists to prevent.
TRANSITIONS = {
    "open":          ("assigned", "dismissed"),
    "assigned":      ("notice_served", "field_verification", "dismissed"),
    "field_verification": ("notice_served", "dismissed"),
    "notice_served": ("response_received", "closed"),
    "response_received": ("closed", "field_verification"),
    "closed":        (),
    "dismissed":     (),
}

OPEN_STATES = tuple(s for s, nxt in TRANSITIONS.items() if nxt)

# A dismissal ends a case without a finding of fault, so it is the one
# transition that must always carry a stated reason.
REASON_REQUIRED = ("dismissed",)

GENESIS = "0" * 64

_ID_RE = re.compile(r"^[A-Za-z0-9/_-]{1,64}$")

# A case id goes in a URL path. Mine codes carry slashes (PCP/OC/0112), so a
# case id derived from one does too, and that only works percent-encoded --
# which the gateway in front of this (Kong) may normalise back to a slash or
# reject outright. Rather than depend on every hop preserving %2F, the id is
# made path-safe once, here. The subject_id keeps its real slashes; this is
# only the handle the URL uses.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def slug(text):
    return _UNSAFE.sub("-", str(text)).strip("-")


class CaseError(ValueError):
    """A refused write. The message is shown to the officer, so it says why."""


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def row_hash(prev_hash, actor, action, entity, entity_id, after_value,
             occurred_at):
    """
    The digest of one audit row, over the previous one.

    Byte-for-byte the concatenation the Postgres trigger in db/01_schema.sql
    builds, so the same event hashes the same on either backend. JSON is
    serialised with sorted keys and no spaces because Postgres `jsonb::text`
    is key-ordered and compact; anything else diverges on the first case that
    has two fields.
    """
    after = ("" if after_value is None
             else json.dumps(after_value, sort_keys=True, separators=(",", ":")))
    material = (f"{prev_hash}{actor}{action}{entity}{entity_id or ''}"
                f"{after}{occurred_at}")
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def verify_chain(entries):
    """
    (ok, problems). Walks the chain and reports the first index that breaks.

    A tamper shows up as a mismatch at the edited row and at every row after
    it, so only the earliest is worth reporting -- the rest are consequences.
    """
    problems = []
    prev = GENESIS
    for i, e in enumerate(entries):
        if e.get("prev_hash") != prev:
            problems.append({"index": i, "id": e.get("id"),
                             "problem": "prev_hash does not match the row before it"})
            break
        expect = row_hash(prev, e["actor"], e["action"], e["entity"],
                          e.get("entity_id"), e.get("after_value"),
                          e["occurred_at"])
        if e.get("row_hash") != expect:
            problems.append({"index": i, "id": e.get("id"),
                             "problem": "row_hash does not match the row content"})
            break
        prev = e["row_hash"]
    return (not problems), problems


def _require(value, field):
    if value is None or str(value).strip() == "":
        raise CaseError(f"{field} is required")
    return str(value).strip()


def validate_finding_ref(ref):
    """
    What the case is about. One of these must identify a real finding, and the
    kind is what decides which statutory ground the notice will cite.
    """
    subject = _require(ref.get("subject_id"), "subject_id")
    if not _ID_RE.match(subject):
        raise CaseError("subject_id may hold letters, digits, / _ and - only")
    kind = _require(ref.get("finding_kind"), "finding_kind")
    return {
        "subject_type": ref.get("subject_type") or "mine",
        "subject_id": subject,
        "finding_kind": kind,
    }


def open_case(*, actor, finding, evidence, note=None, case_id=None,
              severity=None, now=None):
    """
    A new case, plus the audit entry that records its opening.

    `evidence` is frozen here. Anything the officer will later have to defend
    -- hectares, scene ids, thresholds, the boundary's provenance -- belongs in
    it, because this is the last moment it is guaranteed to be true.
    """
    actor = _require(actor, "actor")
    ref = validate_finding_ref(finding)
    if not isinstance(evidence, dict) or not evidence:
        raise CaseError("evidence is required: a case with no figures in it "
                        "cannot be defended")

    occurred = now or _now()
    case = {
        "case_id": case_id or f"C-{slug(ref['subject_id'])}-{occurred[:10]}",
        **ref,
        "state": "open",
        "severity": severity,
        "opened_by": actor,
        "opened_at": occurred,
        "assigned_to": None,
        "closed_at": None,
        # Frozen at open. See the module docstring: re-deriving this is how a
        # figure changes between the notice and the hearing.
        "evidence": evidence,
        "note": note,
        "history": [{"state": "open", "actor": actor, "at": occurred,
                     "note": note}],
    }
    return case, ("case.open", case["case_id"], _audit_payload(case))


def _audit_payload(case):
    """
    What goes in the audit row. The evidence is referenced by digest rather
    than copied: the chain has to prove the figures did not change, not carry
    a second copy of them that could itself drift.
    """
    ev = json.dumps(case["evidence"], sort_keys=True, separators=(",", ":"))
    return {
        "case_id": case["case_id"],
        "subject_id": case["subject_id"],
        "finding_kind": case["finding_kind"],
        "state": case["state"],
        "assigned_to": case.get("assigned_to"),
        "evidence_sha256": hashlib.sha256(ev.encode("utf-8")).hexdigest(),
    }


def advance(case, *, actor, to_state, note=None, assigned_to=None, now=None):
    """
    Move a case on, or refuse and say why.

    Returns (updated case, audit tuple). The case is copied rather than
    mutated so a refused transition cannot leave a half-applied change behind.
    """
    actor = _require(actor, "actor")
    to_state = _require(to_state, "to_state")
    current = case["state"]

    allowed = TRANSITIONS.get(current)
    if allowed is None:
        raise CaseError(f"case is in an unknown state {current!r}")
    if not allowed:
        raise CaseError(
            f"case {case['case_id']} is {current} and cannot be changed. "
            f"Open a new case against the same finding instead.")
    if to_state not in allowed:
        raise CaseError(
            f"a case that is {current} cannot go to {to_state}. "
            f"From here: {', '.join(allowed)}")
    if to_state in REASON_REQUIRED and not (note and note.strip()):
        raise CaseError(f"a note is required to move a case to {to_state}")
    if to_state == "assigned" and not (assigned_to or case.get("assigned_to")):
        raise CaseError("assigned_to is required to assign a case")

    occurred = now or _now()
    updated = dict(case)
    updated["state"] = to_state
    if assigned_to:
        updated["assigned_to"] = str(assigned_to).strip()
    if to_state in ("closed", "dismissed"):
        updated["closed_at"] = occurred
    updated["history"] = list(case.get("history") or []) + [
        {"state": to_state, "actor": actor, "at": occurred, "note": note}]

    return updated, (f"case.{to_state}", updated["case_id"],
                     _audit_payload(updated))


def summarise(cases):
    """Counts by state, for the worklist header. Terminal states last."""
    order = list(TRANSITIONS)
    counts = {s: 0 for s in order}
    for c in cases:
        counts[c["state"]] = counts.get(c["state"], 0) + 1
    return {
        "total": len(cases),
        "open_total": sum(counts[s] for s in OPEN_STATES),
        "by_state": counts,
    }
