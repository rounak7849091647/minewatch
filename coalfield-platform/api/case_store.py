"""
Where cases live when there is no database.

The preview server is a single Python process with no Postgres behind it, and
until now that was fine because every endpoint was read-only. A case has to
survive a restart, so it is written to a file.

WHAT THIS IS AND IS NOT. It is a correct small store: writes are serialised
under a lock, the file is replaced atomically so a crash mid-write cannot
truncate it, and the audit chain is extended on every mutation. It is NOT a
database -- it holds everything in memory, rewrites the whole file per write,
and has no concurrent-reader guarantees beyond the lock. At the scale of one
district's enforcement cases that is the right trade; at a state's it is not,
and `db/05_enforcement.sql` is the same model in PostGIS for the deployment
that has one.

WHY THE AUDIT LOG IS A SEPARATE FILE. Cases get rewritten on every transition.
The audit log is only ever appended to, and keeping it in its own file means a
bug in case serialisation cannot rewrite history -- the chain would break and
`verify` would say so, which is the entire value of having it.
"""

import json
import os
import pathlib
import tempfile
import threading

import cases as C


class CaseStore:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.audit_path = self.path.with_name(self.path.stem + "_audit.json")
        self._lock = threading.Lock()
        self._cases = {}
        self._audit = []
        self._load()

    # ---------------------------------------------------------------- load

    def _load(self):
        self._cases = {c["case_id"]: c for c in
                       _read(self.path, "cases")}
        self._audit = _read(self.audit_path, "entries")

    # --------------------------------------------------------------- write

    def _append_audit(self, actor, action, entity_id, after):
        prev = self._audit[-1]["row_hash"] if self._audit else C.GENESIS
        occurred = C._now()
        entry = {
            "id": len(self._audit) + 1,
            "actor": actor,
            "action": action,
            "entity": "enforcement.case",
            "entity_id": entity_id,
            "after_value": after,
            "occurred_at": occurred,
            "prev_hash": prev,
        }
        entry["row_hash"] = C.row_hash(prev, actor, action, "enforcement.case",
                                       entity_id, after, occurred)
        self._audit.append(entry)
        return entry

    def _flush(self):
        _write(self.path, {"cases": list(self._cases.values())})
        _write(self.audit_path, {"entries": self._audit})

    # ----------------------------------------------------------------- api

    def open_case(self, *, actor, finding, evidence, note=None, severity=None):
        with self._lock:
            case, (action, cid, after) = C.open_case(
                actor=actor, finding=finding, evidence=evidence, note=note,
                severity=severity)

            # A case id derived from the subject and the date collides the
            # second time the same finding is raised in a day. Suffix rather
            # than overwrite: two cases on one finding is a real situation and
            # losing the first one is not an acceptable way to represent it.
            base = case["case_id"]
            n = 1
            while case["case_id"] in self._cases:
                n += 1
                case["case_id"] = f"{base}-{n}"
            cid = after["case_id"] = case["case_id"]

            self._cases[cid] = case
            self._append_audit(actor, action, cid, after)
            self._flush()
            return case

    def advance(self, case_id, *, actor, to_state, note=None,
                assigned_to=None):
        with self._lock:
            case = self._cases.get(case_id)
            if case is None:
                raise C.CaseError(f"no case {case_id}")
            updated, (action, cid, after) = C.advance(
                case, actor=actor, to_state=to_state, note=note,
                assigned_to=assigned_to)
            self._cases[cid] = updated
            self._append_audit(actor, action, cid, after)
            self._flush()
            return updated

    # ------------------------------------------------------------- reading

    def get(self, case_id):
        return self._cases.get(case_id)

    def list(self, *, state=None, subject_id=None, assigned_to=None,
             limit=200):
        out = list(self._cases.values())
        if state:
            out = [c for c in out if c["state"] == state]
        if subject_id:
            out = [c for c in out if c["subject_id"] == subject_id]
        if assigned_to:
            out = [c for c in out if c.get("assigned_to") == assigned_to]
        out.sort(key=lambda c: c["opened_at"], reverse=True)
        return out[:limit]

    def audit(self, *, case_id=None, limit=500):
        entries = self._audit
        if case_id:
            entries = [e for e in entries if e["entity_id"] == case_id]
        return entries[-limit:]

    def verify(self):
        ok, problems = C.verify_chain(self._audit)
        return {"entries": len(self._audit), "intact": ok,
                "problems": problems,
                "head": self._audit[-1]["row_hash"] if self._audit else C.GENESIS}


def _read(path, key):
    try:
        return json.loads(path.read_text(encoding="utf-8")).get(key) or []
    except (OSError, ValueError):
        # A missing file is an empty store. A corrupt one is NOT silently
        # emptied -- that would destroy an audit chain to avoid an error.
        if path.exists():
            raise
        return []


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        pathlib.Path(tmp).unlink(missing_ok=True)
        raise
