"""
The loop: new imagery lands, the affected leases are re-examined, and what it
found is queued for an officer.

    python data/monitor.py --register data/lease_register.json --once
    python data/monitor.py --register ... --every 6h

WHAT WAS MISSING BEFORE THIS. `watch.py` polls the catalogues and reports that
a scene exists. `detect_leases.py` analyses a lease when somebody runs it.
Between them sat a person who had to remember to do so, which is the same gap
that leaves half of India's Mining Surveillance System triggers unactioned --
not a detection failure, a follow-through failure.

WHY IT DOES NOT OPEN CASES BY ITSELF. `watch.py` says plainly that firing
detection unattended "would produce findings nobody asked for", and a case is
heavier still: it names an operator, freezes evidence, and starts a clock. An
automated pipeline that opened one would be asserting a breach that no officer
has looked at. So this stops one step short -- it writes a REVIEW QUEUE, and
an officer opens a case from an entry in it. The queue is the machine's half
of the work; the accusation stays a human act.

WHAT IT SKIPS, AND WHY THAT IS REPORTED. A lease is only re-examined when a
scene newer than its last examination covers it. Everything skipped is counted
with a reason, because a queue that quietly examined nine of forty leases
looks exactly like a queue where thirty-one leases are clean.

THE MONSOON IS NOT AN ERROR. For months at a time there will be no usable
optical pass and the queue will be empty. That is the honest behaviour of the
underlying data -- `watch.py` measured 12 usable scenes in 90 days over
Talcher -- and the queue records the drought rather than showing a reassuring
green light.
"""

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

import watch                                                     # noqa: E402
import detect_leases as dl                                       # noqa: E402

QUEUE = ROOT / "data" / "review_queue.json"

# Beyond-boundary change under this is not worth an officer's time as a fresh
# alert. It is still in the finding; it just does not raise one.
ALERT_HA = 1.0


def _bbox_of(lease):
    g = dl._shape(lease["geometry"])
    return g.bounds


def _covered_by(bbox, area_bbox):
    """Does the watched area's bbox contain this lease's centre?"""
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    return (area_bbox[0] <= cx <= area_bbox[2]
            and area_bbox[1] <= cy <= area_bbox[3])


def _load_queue():
    try:
        return json.loads(QUEUE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"entries": [], "runs": []}


def _save_queue(q):
    QUEUE.write_text(json.dumps(q, indent=1), encoding="utf-8")


def cycle(register_path, *, years, min_alert_ha, limit=None, poll=True):
    """One pass: poll, decide what to re-examine, examine it, queue the result."""
    started = dt.datetime.now(dt.timezone.utc).isoformat()[:19]

    doc = json.loads(Path(register_path).read_text(encoding="utf-8"))
    leases = doc.get("leases") or []
    authoritative = bool((doc.get("report") or {}).get("authoritative"))
    if not leases:
        return {"error": f"no leases in {register_path}"}

    events = []
    if poll:
        try:
            events, _state = watch.poll()
        except Exception as e:                                  # noqa: BLE001
            # A catalogue being unreachable is not a reason to report that
            # nothing changed on the ground.
            return {"started": started, "error":
                    f"catalogue poll failed: {type(e).__name__}: {e}",
                    "examined": 0, "queued": 0}

    usable = [e for e in events if e.get("usable")]
    fresh_areas = {e["area"] for e in usable}

    queue = _load_queue()
    last_seen = {en["lease_id"]: en["to_date"] for en in queue["entries"]}

    to_run, skipped = [], []
    for lease in leases:
        bbox = _bbox_of(lease)
        areas = [k for k, (_n, ab) in watch.AREAS.items()
                 if _covered_by(bbox, ab)]
        if not areas:
            skipped.append({"lease_id": lease["lease_id"],
                            "reason": "outside every watched area"})
            continue
        if poll and not (set(areas) & fresh_areas):
            skipped.append({"lease_id": lease["lease_id"],
                            "reason": "no new usable scene over it since the "
                                      "last poll"})
            continue
        to_run.append(lease)

    if limit:
        for lease in to_run[limit:]:
            skipped.append({"lease_id": lease["lease_id"],
                            "reason": f"--limit {limit} reached"})
        to_run = to_run[:limit]

    early_w, late_w = dl.windows(years)
    examined, queued, failed = 0, 0, []
    for lease in to_run:
        try:
            f = dl.run_lease(lease, early_w, late_w,
                             authoritative=authoritative,
                             min_report_ha=dl.MIN_REPORT_HA)
        except Exception as e:                                  # noqa: BLE001
            failed.append({"lease_id": lease["lease_id"],
                           "reason": f"{type(e).__name__}: {e}"})
            continue
        examined += 1

        beyond = (f.get("change_outside_sanctioned_boundary_ha")
                  or f.get("change_beyond_mapped_outline_ha") or 0.0)
        if beyond < min_alert_ha:
            continue
        # The same lease re-examined against the same late scene is the same
        # observation, not a new one. Without this an hourly schedule would
        # queue the identical finding until somebody muted the whole thing.
        if last_seen.get(f["lease_id"]) == f["to_date"]:
            continue

        queue["entries"].insert(0, {
            "queued_at": started,
            "state": "awaiting_review",
            "lease_id": f["lease_id"],
            "lessee": f["lessee"],
            "district": f.get("district"),
            "beyond_boundary_ha": beyond,
            "inside_ha": f["change_inside_ha"],
            "authoritative_boundary": f["authoritative_boundary"],
            "from_date": f["from_date"], "to_date": f["to_date"],
            "early_scene": f["early_scene"], "late_scene": f["late_scene"],
            "threshold": f["threshold"],
            # Exactly what an officer would freeze into a case, so opening one
            # is a decision rather than a re-derivation.
            "evidence": {k: f[k] for k in (
                "change_inside_ha", "threshold", "scene_shift",
                "early_scene", "late_scene", "from_date", "to_date",
                "sensor", "index_used", "pixel_m", "valid_coverage_pct",
                "authoritative_boundary") if k in f},
            "geometry": f["geometry"],
        })
        queue["entries"][0]["evidence"][
            "change_outside_sanctioned_boundary_ha" if authoritative
            else "change_beyond_mapped_outline_ha"] = beyond
        queued += 1

    run = {
        "started": started,
        "finished": dt.datetime.now(dt.timezone.utc).isoformat()[:19],
        "register": str(register_path),
        "authoritative": authoritative,
        "window": {"early": early_w, "late": late_w},
        "new_scenes": len(events),
        "usable_scenes": len(usable),
        "leases_in_register": len(leases),
        "examined": examined,
        "queued": queued,
        "skipped": len(skipped),
        "skipped_reasons": _count(skipped),
        "failed": failed,
        "alert_threshold_ha": min_alert_ha,
    }
    queue["runs"].insert(0, run)
    queue["runs"] = queue["runs"][:100]
    queue["entries"] = queue["entries"][:500]
    _save_queue(queue)
    return run


def _count(rows):
    out = {}
    for r in rows:
        out[r["reason"]] = out.get(r["reason"], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def _seconds(spec):
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if spec[-1] in units:
        return int(float(spec[:-1]) * units[spec[-1]])
    return int(spec)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--register", default=str(ROOT / "data" /
                                              "lease_register.json"))
    ap.add_argument("--once", action="store_true", help="one cycle, then stop")
    ap.add_argument("--every", help="repeat on this interval, e.g. 6h")
    ap.add_argument("--years", type=int, default=2)
    ap.add_argument("--limit", type=int,
                    help="examine at most this many leases per cycle")
    ap.add_argument("--min-alert-ha", type=float, default=ALERT_HA)
    ap.add_argument("--no-poll", action="store_true",
                    help="examine every lease regardless of new imagery")
    args = ap.parse_args(argv)

    if not Path(args.register).exists():
        print(f"no register at {args.register} - build one with "
              f"data/ingest_leases.py first")
        return 1
    if not args.once and not args.every:
        args.once = True

    interval = _seconds(args.every) if args.every else None
    while True:
        run = cycle(args.register, years=args.years,
                    min_alert_ha=args.min_alert_ha, limit=args.limit,
                    poll=not args.no_poll)
        if run.get("error"):
            print(f"  {run['started']}  {run['error']}")
        else:
            print(f"  {run['started']}  {run['usable_scenes']} usable new "
                  f"scene(s) · examined {run['examined']} · queued "
                  f"{run['queued']} · skipped {run['skipped']}")
            for why, n in run["skipped_reasons"].items():
                print(f"      {n:4d}  {why}")
            for f in run["failed"]:
                print(f"      no result for {f['lease_id']}: {f['reason']}")
        if interval is None:
            break
        time.sleep(interval)

    print(f"  queue: {QUEUE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
