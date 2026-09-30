"""
Watching the archive, so a finding appears as soon as the data does.

WHAT "REAL TIME" HONESTLY MEANS HERE. Measured against the live catalogues on
2026-08-11 over Talcher:

    Sentinel-2 L2A    newest scene  1 day 22 hours old    5-day revisit
    Sentinel-1 RTC    newest scene  4 days  3 hours old   12-day revisit
    Landsat C2 L2     newest scene  7 days 23 hours old   8-day revisit

    usable optical (under 20% cloud) in the last 90 days: 12 scenes out of 46

So the floor is set by physics and weather, not by software. Nothing can put a
mine under continuous observation from free imagery. What CAN be done is close
the gap between a scene being published and somebody knowing about it, which
today is however long it takes a person to remember to look.

This watcher polls the catalogues for scenes newer than the last one it saw
over each monitored area, and raises an event the moment one lands. In the
monsoon it will sit quiet for weeks and then report four passes at once; that
is the honest behaviour of the underlying data and the status endpoint says so
rather than showing a reassuring green light.

WHAT IT DOES NOT DO. It does not claim continuous monitoring, it does not
interpolate between passes, and it does not run detection automatically on
every hit -- a full radar pass takes a couple of minutes and firing it
unattended would produce findings nobody asked for. It reports that new
imagery exists and offers to analyse it.
"""

import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "watch_state.json"

# What is being watched. The same areas the real detectors already run over,
# because a watcher pointed somewhere the platform cannot analyse is a
# notification with nowhere to go.
# Telangana and Odisha only, and the same ground the detector actually runs
# over -- these are the largest tiles in data/aoi_plan.json, derived from 589
# real mapped workings rather than typed by hand.
#
# WHY MANGAMPET IS GONE. It was in this list, and the calibration run showed
# the AOI contained no mapped workings at all: the watcher was polling two
# catalogues every cycle for a window with nothing in it to analyse. It is
# also Andhra Pradesh, which this deployment does not carry (see
# STATES_IN_SCOPE in data/preview_server.py). A watcher pointed somewhere the
# platform cannot analyse is a notification with nowhere to go.
#
# Keep this in step with the AOI plan. `python data/aoi_plan.py --state
# Telangana --state Odisha` prints the current ordering; these are its top
# tiles, and each carries the working area that earned it a place.
AREAS = {
    # Odisha
    "od-ananta": ("Ananta / Talcher (3232 ha mapped)", (85.0, 20.8, 85.2, 21.0)),
    "od-joda-w": ("Joda-Barbil west (2464 ha mapped)", (85.2, 21.8, 85.4, 22.0)),
    "od-joda-e": ("Joda-Barbil east (1545 ha mapped)", (85.4, 21.8, 85.6, 22.0)),
    "od-tisco": ("TISCO / Sukinda (1446 ha mapped)", (85.6, 21.0, 85.8, 21.2)),
    "od-ib-valley": ("Ib Valley / Belpahar (1398 ha mapped)",
                     (83.8, 21.6, 84.0, 21.8)),
    # Telangana
    "te-ramagundam": ("Ramagundam / Godavari (2666 ha mapped)",
                      (79.4, 18.6, 79.6, 18.8)),
    "te-manuguru": ("Manuguru (1704 ha mapped)", (80.6, 17.8, 80.8, 18.0)),
    "te-jvr": ("JVR / Bhupalpally (1336 ha mapped)", (80.6, 17.0, 80.8, 17.2)),
}

# Cloud above this makes an optical scene useless for change detection, so a
# scene arriving cloudier than this is recorded but not called usable.
USABLE_CLOUD_PCT = 20.0

SOURCES = [
    ("sentinel-2-l2a", "Sentinel-2 L2A", "earth-search", True),
    ("sentinel-1-rtc", "Sentinel-1 RTC", "planetary", False),
]


def _now():
    return dt.datetime.now(dt.timezone.utc)


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"areas": {}, "events": [], "last_poll": None}


def save_state(s):
    STATE.write_text(json.dumps(s, indent=1), encoding="utf-8")


def _catalogue(kind):
    from pystac_client import Client
    if kind == "planetary":
        import planetary_computer as pc
        return Client.open("https://planetarycomputer.microsoft.com/api/stac/v1",
                           modifier=pc.sign_inplace)
    return Client.open("https://earth-search.aws.element84.com/v1")


def poll(area_keys=None, lookback_days=30):
    """
    Ask each catalogue what it has published since we last looked.

    Returns (events, state). An event is a scene we had not seen before, and
    carries enough to decide whether it is worth analysing: how old it is, and
    for optical, whether cloud makes it usable at all.
    """
    state = load_state()
    since = (_now() - dt.timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    keys = area_keys or list(AREAS)
    new_events = []

    for key in keys:
        name, bbox = AREAS[key]
        seen = state["areas"].setdefault(key, {})
        for coll, label, cat_kind, optical in SOURCES:
            try:
                cat = _catalogue(cat_kind)
                items = list(cat.search(collections=[coll], bbox=list(bbox),
                                        datetime=f"{since}/..",
                                        max_items=30).items())
            except Exception as e:                          # noqa: BLE001
                seen[coll] = seen.get(coll) or {}
                seen[coll]["error"] = f"{type(e).__name__}: {str(e)[:80]}"
                continue

            if not items:
                continue
            items.sort(key=lambda i: i.datetime, reverse=True)
            latest = items[0]
            last_seen = (seen.get(coll) or {}).get("latest_datetime")

            for it in items:
                stamp = it.datetime.isoformat()
                if last_seen and stamp <= last_seen:
                    continue
                cloud = it.properties.get("eo:cloud_cover")
                usable = (cloud is None or cloud < USABLE_CLOUD_PCT)
                age = _now() - it.datetime
                new_events.append({
                    "area": key, "area_name": name,
                    "collection": coll, "sensor": label,
                    "scene_id": it.id,
                    "acquired": stamp[:19],
                    "age_hours": round(age.total_seconds() / 3600.0, 1),
                    "cloud_pct": round(cloud, 2) if cloud is not None else None,
                    # Radar has no cloud, so it is always usable; optical
                    # arriving under thick cloud is recorded and set aside.
                    "usable": usable,
                    "why_not": (None if usable
                                else f"cloud {cloud:.0f}% exceeds the "
                                     f"{USABLE_CLOUD_PCT:.0f}% ceiling for "
                                     f"change detection"),
                    "seen_at": _now().isoformat()[:19],
                })

            seen[coll] = {"latest_datetime": latest.datetime.isoformat(),
                          "latest_scene": latest.id,
                          "checked_at": _now().isoformat()[:19]}

    state["events"] = (new_events + state.get("events", []))[:200]
    state["last_poll"] = _now().isoformat()[:19]
    save_state(state)
    return new_events, state


def status():
    """What is watched, when it was last checked, and how stale each feed is."""
    state = load_state()
    now = _now()
    areas = []
    for key, (name, bbox) in AREAS.items():
        feeds = []
        for coll, label, _k, _o in SOURCES:
            s = (state["areas"].get(key) or {}).get(coll) or {}
            latest = s.get("latest_datetime")
            age_h = None
            if latest:
                try:
                    age_h = round((now - dt.datetime.fromisoformat(latest))
                                  .total_seconds() / 3600.0, 1)
                except ValueError:
                    pass
            feeds.append({"collection": coll, "sensor": label,
                          "latest_scene": s.get("latest_scene"),
                          "latest_datetime": (latest or "")[:19] or None,
                          "age_hours": age_h,
                          "checked_at": s.get("checked_at"),
                          "error": s.get("error")})
        areas.append({"area": key, "name": name, "bbox": list(bbox),
                      "feeds": feeds})

    recent = state.get("events", [])[:40]
    return {
        "watching": len(AREAS),
        "last_poll": state.get("last_poll"),
        "areas": areas,
        "events": recent,
        "unseen": sum(1 for e in recent if e.get("usable")),
        "cadence": {
            "sentinel_2_revisit_days": 5,
            "sentinel_1_revisit_days": 12,
            "usable_optical_note":
                "Only 12 of 46 Sentinel-2 scenes over Talcher in the last 90 "
                "days were under 20% cloud. Through the monsoon this feed "
                "goes quiet for weeks; radar does not.",
        },
        "honest_limit":
            "Detection follows publication, which runs 1-4 days behind "
            "acquisition. Nothing here is continuous observation, and no free "
            "imagery makes it so.",
    }


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="poll and exit")
    ap.add_argument("--lookback", type=int, default=30)
    args = ap.parse_args()

    events, _ = poll(lookback_days=args.lookback)
    print(f"  polled {len(AREAS)} areas across {len(SOURCES)} feeds")
    if not events:
        print("  no scenes newer than the last check")
        return 0
    print(f"\n  {len(events)} new scene(s):\n")
    for e in events[:25]:
        mark = "usable" if e["usable"] else "SET ASIDE"
        print(f"    {e['area_name'][:26]:<28} {e['sensor']:<16} "
              f"{e['acquired'][:10]}  {e['age_hours']:>6.1f}h  {mark}")
        if e["why_not"]:
            print(f"        {e['why_not']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
