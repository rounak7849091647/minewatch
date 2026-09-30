"""
Where to look, decided by where the mining actually is.

    python data/aoi_plan.py --state Telangana --state Odisha
    python data/aoi_plan.py --state Odisha --min-working-ha 100

WHAT THIS REPLACES. `detect_real.py` carries five AOIs chosen by hand --
Talcher, Ib Valley, Joda, Mangampet, Ramagundam. They are real and they were a
reasonable start, but they are five boxes somebody typed, and the calibration
run showed what that costs: Mangampet turned out to contain no mapped workings
at all, and Ib Valley exactly one. Two of five windows were pointed at ground
with nothing to measure.

Meanwhile `data/imported_boundaries.json` holds 589 real mapped workings
across Telangana and Odisha -- 45,000 hectares of them -- harvested from
OpenStreetMap through `data/ingest.py` and sitting unused by the detector.

So this derives the windows from the evidence instead of from memory: cluster
the known workings, keep the clusters worth a scene, and emit AOIs in exactly
the shape `detect_real.py` already consumes.

WHY TILES AND NOT BOUNDING BOXES AROUND CLUSTERS. `fetch_sentinel.py` refuses
to mosaic across MGRS tiles, because a seam between two resampled grids looks
exactly like a change front. A window wider than about 0.3 degrees will
straddle one. Fixed tiles keep every window inside a single scene and make the
plan reproducible: the same boundaries always produce the same AOIs, so two
runs are comparable.

WHAT IT REFUSES. A tile holding less than `--min-working-ha` of mapped
working is dropped, and the drop is counted. The calibration needs enough
on-working ground for the density to mean anything, and a tile with one small
quarry in it produces a separation figure built on a few hundred pixels.
"""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOUNDS = ROOT / "data" / "imported_boundaries.json"
OUT = ROOT / "data" / "aoi_plan.json"

# Search extents, the same rectangles data/fetch_osm.py harvests against, as
# (lon_min, lat_min, lon_max, lat_max).
#
# THESE ARE RECTANGLES, NOT STATES, and the difference shows up immediately in
# the output: the Odisha box reaches west into Chhattisgarh, so Kusmunda
# (Korba) and Gare Palma (Raigarh) land in it. Both are real, large, active
# coal mines; neither is in Odisha. Every AOI therefore records
# `state_is_approximate: true`, because a platform built for two states must
# not quietly report a third one's mines as theirs.
#
# Resolving this properly needs administrative boundaries, which nothing in
# this repository carries yet. Until it does, treat the state on an AOI as
# "which search box found it" and not as a jurisdiction.
STATES = {
    "Telangana": (77.2, 15.8, 81.4, 19.95),
    "Odisha": (81.3, 17.7, 87.6, 22.6),
    "Andhra Pradesh": (76.7, 12.6, 84.8, 19.2),
}

# One tile has to sit inside a single Sentinel-2 MGRS tile; see the docstring.
TILE_DEG = 0.20

# Below this a tile is not worth a scene fetch.
MIN_WORKING_HA = 60.0


def load_workings(states):
    doc = json.loads(BOUNDS.read_text(encoding="utf-8"))
    out = []
    for b in doc.get("boundaries") or []:
        cx, cy = b.get("centroid") or (None, None)
        if cx is None:
            continue
        for name in states:
            x1, y1, x2, y2 = STATES[name]
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                out.append({**b, "state": name})
                break
    return out


def plan(workings, tile_deg=TILE_DEG, min_ha=MIN_WORKING_HA):
    tiles = defaultdict(list)
    for w in workings:
        cx, cy = w["centroid"]
        key = (math.floor(cx / tile_deg), math.floor(cy / tile_deg))
        tiles[key].append(w)

    kept, dropped = [], []
    for (ix, iy), members in sorted(tiles.items()):
        area = sum(m["area_ha"] for m in members)
        x1, y1 = ix * tile_deg, iy * tile_deg
        bbox = (round(x1, 4), round(y1, 4),
                round(x1 + tile_deg, 4), round(y1 + tile_deg, 4))
        # The biggest working names the tile: a reader recognises "Ananta coal
        # mine" and does not recognise "tile 428/104".
        biggest = max(members, key=lambda m: m["area_ha"])
        entry = {
            "key": f"{members[0]['state'][:2].lower()}-{ix}-{iy}",
            "name": (biggest.get("name")
                     or f"{members[0]['state']} tile {ix}/{iy}"),
            "state": members[0]["state"],
            # By which search rectangle found it, not by administrative
            # boundary. See the note on STATES.
            "state_is_approximate": True,
            "district": None,
            "mineral": _mineral_of(members),
            "note": (f"{len(members)} mapped working(s), "
                     f"{round(area, 1)} ha, from OpenStreetMap"),
            "bbox": bbox,
            "workings": len(members),
            "working_ha": round(area, 1),
        }
        if area < min_ha:
            dropped.append({**entry, "why": f"only {round(area, 1)} ha of "
                                            f"mapped working, below {min_ha}"})
            continue
        kept.append(entry)

    kept.sort(key=lambda e: -e["working_ha"])
    return kept, dropped


def _mineral_of(members):
    seen = {}
    for m in members:
        v = m.get("mineral") or m.get("osm_resource")
        if v:
            seen[v] = seen.get(v, 0) + 1
    if not seen:
        return None
    return max(seen, key=seen.get)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--state", action="append", choices=sorted(STATES),
                    help="repeatable; default Telangana and Odisha")
    ap.add_argument("--tile-deg", type=float, default=TILE_DEG)
    ap.add_argument("--min-working-ha", type=float, default=MIN_WORKING_HA)
    ap.add_argument("--top", type=int,
                    help="keep only the N tiles with the most mapped working")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    states = args.state or ["Telangana", "Odisha"]
    workings = load_workings(states)
    if not workings:
        print(f"no mapped workings in {', '.join(states)} - run "
              f"data/fetch_osm.py first")
        return 1

    kept, dropped = plan(workings, args.tile_deg, args.min_working_ha)
    if args.top:
        kept = kept[:args.top]

    by_state = defaultdict(lambda: [0, 0.0])
    for w in workings:
        by_state[w["state"]][0] += 1
        by_state[w["state"]][1] += w["area_ha"]
    print(f"  {len(workings)} mapped working(s) in {', '.join(states)}")
    for s, (n, ha) in sorted(by_state.items()):
        print(f"      {s:<16} {n:4d} workings   {ha:8.0f} ha")
    print(f"\n  {len(kept)} tile(s) worth a scene, {len(dropped)} below the "
          f"{args.min_working_ha} ha floor\n")
    for e in kept[:25]:
        print(f"      {e['key']:<14} {e['name'][:34]:<36} "
              f"{e['workings']:3d} workings {e['working_ha']:8.1f} ha")
    if len(kept) > 25:
        print(f"      ... and {len(kept) - 25} more")

    payload = {
        "generated_for": states,
        "tile_deg": args.tile_deg,
        "min_working_ha": args.min_working_ha,
        "source": "OpenStreetMap via data/ingest.py, data/imported_boundaries.json",
        "what_this_is_not": (
            "Mapped workings are volunteer tracings, not sanctioned lease "
            "extents. These windows say where to LOOK; nothing here is a "
            "boundary an enforcement finding may be measured against."),
        "state_attribution": (
            "By search rectangle, not administrative boundary. The Odisha box "
            "overlaps Chhattisgarh, so Kusmunda (Korba) and Gare Palma "
            "(Raigarh) appear under Odisha. Resolving it needs admin "
            "boundaries, which this repository does not carry."),
        "totals": {s: {"workings": n, "working_ha": round(ha, 1)}
                   for s, (n, ha) in sorted(by_state.items())},
        "aois": kept,
        "below_floor": dropped,
    }
    Path(args.out).write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"\n  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
