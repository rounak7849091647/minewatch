"""
Real mine outlines from OpenStreetMap, through the ingestion path.

    python data/fetch_osm.py                # all three states
    python data/fetch_osm.py --state Odisha

WHAT THIS IS. The first real geometry in the platform. OSM has roughly 1,100
mapped quarry and mine ways across Telangana, Odisha and Andhra Pradesh, and
around Talcher they carry the actual colliery names -- Balaram, Ananta, Kaniha,
Hingula-II, Lingaraj -- with operator and resource tags.

WHAT IT IS NOT. These are crowd-mapped outlines of visible workings. They are
not lease boundaries, they carry no legal status, and an operator's sanctioned
extent may be larger or smaller than what a mapper traced from imagery. They
are kept in their own store and labelled as OSM everywhere they appear. Using
one as the boundary in an enforcement finding would be indefensible.

What they ARE good for is the thing the platform has been missing: real ground,
in real positions, to run against. And they exercise the ingestion path that
authoritative data will later arrive through.

TWO OPERATIONAL NOTES. Overpass returns 504 on large areas at busy times, so
queries are tiled and mirrors are tried in turn. And `out geom` is used rather
than `out body`, because the latter returns node references the caller would
have to resolve separately.
"""

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

import ingest  # noqa: E402

OUT = ROOT / "data" / "imported_boundaries.json"

MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
]

# South-west and north-east corners of each state's working area.
STATES = {
    "Odisha": (17.8, 81.4, 22.6, 87.5),
    "Telangana": (15.8, 77.2, 19.9, 81.4),
    "Andhra Pradesh": (12.6, 76.7, 19.2, 84.8),
}

# `industrial=mine` and `landuse=quarry` are the two tags actually used for
# working ground in India. `man_made=mineshaft` marks a point feature, not an
# extent, so it is left out rather than ingested as a degenerate polygon.
QUERY = """[out:json][timeout:{t}];
(way["landuse"="quarry"]({s},{w},{n},{e});
 way["industrial"="mine"]({s},{w},{n},{e}););
out geom;"""


def _overpass(bbox, timeout=180, tries_per_mirror=1):
    s, w, n, e = bbox
    body = QUERY.format(s=s, w=w, n=n, e=e, t=timeout)
    last = None
    for mirror in MIRRORS:
        for _ in range(tries_per_mirror):
            try:
                req = urllib.request.Request(
                    mirror, data=urllib.parse.urlencode({"data": body}).encode(),
                    headers={"User-Agent": "MineWatch/1.0 (boundary ingest)"})
                with urllib.request.urlopen(req, timeout=timeout + 60) as r:
                    return json.loads(r.read())
            except Exception as ex:                       # noqa: BLE001
                last = f"{type(ex).__name__}: {str(ex)[:60]}"
                time.sleep(2)
    raise RuntimeError(f"every Overpass mirror refused: {last}")


def _tiles(bbox, step=1.5):
    """Split into degree tiles. One state in one query reliably times out."""
    s, w, n, e = bbox
    lat = s
    while lat < n:
        lon = w
        while lon < e:
            yield (lat, lon, min(lat + step, n), min(lon + step, e))
            lon += step
        lat += step


def _to_geojson(elements):
    feats = []
    for el in elements:
        g = el.get("geometry")
        if not g:
            continue
        ring = [[p["lon"], p["lat"]] for p in g]
        feats.append({
            "type": "Feature",
            "id": f"osm/way/{el.get('id')}",
            "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": el.get("tags") or {},
        })
    return feats


# OSM tags a mineral inconsistently. Rather than guess, the raw tag is kept
# alongside a normalised guess, and the guess is explicitly nullable.
_MINERAL = {
    "coal": "Coal", "iron_ore": "Iron Ore", "iron": "Iron Ore",
    "bauxite": "Bauxite", "chromite": "Chromite", "manganese": "Manganese Ore",
    "barytes": "Barytes", "baryte": "Barytes", "limestone": "Limestone",
    "dolomite": "Dolomite", "quartz": "Quartz", "laterite": "Laterite",
    "granite": None, "sand": None, "stone": None,
}


def _mineral(props):
    for key in ("resource", "mineral", "raw_material"):
        v = (props.get(key) or "").strip().lower()
        if v:
            return _MINERAL.get(v, None)
    return None


FIELD_MAP = {
    "name": "name",
    "operator": "operator",
    "osm_resource": lambda p: p.get("resource") or p.get("mineral"),
    "mineral": _mineral,
    "landuse": "landuse",
    "industrial": "industrial",
    "osm_source": "source",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", choices=sorted(STATES), action="append")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--step", type=float, default=1.5)
    args = ap.parse_args()

    states = args.state or sorted(STATES)
    raw, per_state = [], {}
    # A tile that times out is a hole in the coverage, not a smaller answer.
    # Unrecorded, somebody later reads 421 boundaries as "all of Odisha" when
    # two tiles never returned. The point of this loader is that gaps show.
    failed_tiles = []
    for st in states:
        bbox = STATES[st]
        got = 0
        tiles = list(_tiles(bbox, args.step))
        print(f"  {st}: {len(tiles)} tiles")
        for t in tiles:
            try:
                d = _overpass(t)
            except RuntimeError as e:
                print(f"    tile {t}: {e}")
                failed_tiles.append({"state": st, "bbox": list(t),
                                     "error": str(e)[:120]})
                continue
            els = d.get("elements", [])
            got += len(els)
            raw.extend(els)
        nfail = sum(1 for f in failed_tiles if f["state"] == st)
        per_state[st] = {"ways": got, "tiles": len(tiles),
                         "tiles_failed": nfail}
        print(f"    {got} ways"
              + (f"  ({nfail} tile(s) failed)" if nfail else ""))

    feats = _to_geojson(raw)
    records, report = ingest.ingest(
        feats, source="OpenStreetMap", field_map=FIELD_MAP)
    report["per_state"] = per_state
    report["tiles_failed"] = failed_tiles
    report["coverage_complete"] = not failed_tiles
    if failed_tiles:
        report["coverage_warning"] = (
            str(len(failed_tiles)) + " tile(s) did not return. This "
            "is a PARTIAL harvest: boundaries in those areas are "
            "missing, not absent.")
    report["caveat"] = (
        "Crowd-mapped outlines of visible workings. NOT lease boundaries and "
        "carrying no legal status: a sanctioned extent may be larger or "
        "smaller than what a mapper traced. Kept separate from the seeded "
        "leases and labelled OSM wherever shown.")
    ingest.write(args.out, records, report)

    print(f"\n  offered  {report['features_offered']}")
    print(f"  accepted {report['accepted']}  ({report['acceptance_pct']}%)"
          f"  ·  {report['area_ha_total']} ha")
    print(f"  rejected {report['rejected']}")
    for why, n in report["reasons"].items():
        print(f"    {n:>4}  {why}")
    named = sum(1 for r in records if r.get("name"))
    withmin = sum(1 for r in records if r.get("mineral"))
    print(f"\n  {named} named · {withmin} with a mineral identified")
    if failed_tiles:
        print(f"  PARTIAL: {len(failed_tiles)} tile(s) did not return"
              f" - boundaries there are missing, not absent")
    print(f"  wrote {args.out}")
    return 0 if records else 1


if __name__ == "__main__":
    sys.exit(main())
