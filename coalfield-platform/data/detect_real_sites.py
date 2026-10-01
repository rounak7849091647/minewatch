"""
Findings with nothing invented in them.

    python data/detect_real_sites.py

WHAT THIS IS FOR. Everything else the platform reports is arithmetic over 140
generated mines. This is not. It takes two real inputs and intersects them:

  * change polygons from real Sentinel-2 and Sentinel-1 scenes, with the scene
    identifiers published so anyone can pull the same imagery
  * mine outlines harvested from OpenStreetMap through data/ingest.py

and reports where observed surface change falls inside a mapped working. Every
number it produces can be checked against a public source by somebody who does
not trust it.

WHAT IT DELIBERATELY CANNOT SAY. Not "illegal", not "beyond the lease", not a
royalty figure. OSM outlines are traced from imagery by volunteers; they are
not sanctioned extents, so "outside the boundary" has no meaning here and any
statement of that shape would be fabricated authority. The volumetric and
royalty findings need production returns and surveyed floors, which no public
source carries.

What it CAN say is: this named working, at these coordinates, showed this much
new bare ground between these two dates. That is an observation, it is true,
and it is the ceiling of what is honestly available before a mining department
provides its own register.
"""

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

CHANGE = ROOT / "data" / "real_change.json"
BOUNDS = ROOT / "data" / "imported_boundaries.json"
OUT = ROOT / "data" / "real_sites.json"

MLAT = 110574.0
# Below this a "site" is a couple of pixels clipping a boundary corner, which
# is registration noise between two independently produced datasets rather
# than anything that happened on the ground.
MIN_OVERLAP_HA = 0.5


def _load(p, key):
    try:
        return json.loads(p.read_text(encoding="utf-8")).get(key) or []
    except (OSError, ValueError):
        return []


def _shape(geom):
    from shapely.geometry import shape
    try:
        g = shape(geom)
        return g if g.is_valid else g.buffer(0)
    except Exception:                                      # noqa: BLE001
        return None


def _area_ha(g, lat0):
    from shapely.ops import transform as shp_transform
    kx = 111320.0 * math.cos(math.radians(lat0))
    return shp_transform(lambda x, y, z=None: (x * kx, y * MLAT), g).area / 10000.0


def main() -> int:
    import argparse
    from shapely.strtree import STRtree

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--change", default=str(CHANGE),
                    help="a real_change.json from data/detect_real.py")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    detections = _load(Path(args.change), "detections")
    boundaries = _load(BOUNDS, "boundaries")
    if not detections or not boundaries:
        print("  need both data/real_change.json and "
              "data/imported_boundaries.json")
        return 1

    sites, geoms = [], []
    for b in boundaries:
        g = _shape(b.get("geometry"))
        if g is not None and not g.is_empty:
            sites.append(b)
            geoms.append(g)
    tree = STRtree(geoms)
    print(f"  {len(geoms)} real mine outlines · {len(detections)} real "
          f"change products")

    findings = []
    for det in detections:
        cg = _shape(det.get("geometry"))
        if cg is None or cg.is_empty:
            continue
        for idx in tree.query(cg):
            site, sg = sites[idx], geoms[idx]
            if not sg.intersects(cg):
                continue
            inter = sg.intersection(cg)
            if inter.is_empty:
                continue
            lat0 = sg.centroid.y
            ha = _area_ha(inter, lat0)
            if ha < MIN_OVERLAP_HA:
                continue
            site_ha = site.get("area_ha") or _area_ha(sg, lat0)
            findings.append({
                "site_name": site.get("name") or site.get("source_id"),
                "site_operator": site.get("operator"),
                "site_mineral": site.get("mineral") or site.get("osm_resource"),
                "site_source": site.get("source"),
                "site_id": site.get("source_id"),
                "site_area_ha": round(site_ha, 2),
                "aoi": det.get("name"),
                "district": det.get("district"), "state": det.get("state"),
                "sensor": det.get("sensor"),
                "index_used": det.get("index_used"),
                "from_date": det["early"]["datetime"],
                "to_date": det["late"]["datetime"],
                "early_scene": det["early"]["id"],
                "late_scene": det["late"]["id"],
                "changed_ha": round(ha, 2),
                "pct_of_site": round(100.0 * ha / site_ha, 1) if site_ha else None,
                "centroid": [round(sg.centroid.x, 6), round(sg.centroid.y, 6)],
                # Rounded to the sensor's actual precision; see
                # vectorise.COORD_PRECISION.
                "geometry": __import__("vectorise").round_coords(
                    json.loads(__import__("shapely").to_geojson(inter))),
            })

    findings.sort(key=lambda f: -f["changed_ha"])
    payload = {
        "generated": __import__("datetime").date.today().isoformat(),
        "findings": findings,
        "inputs": {
            "change_products": len(detections),
            "mine_outlines": len(geoms),
            "outline_source": "OpenStreetMap via data/ingest.py",
            "imagery_source": "Sentinel-2 L2A and Sentinel-1 RTC",
        },
        "min_overlap_ha": MIN_OVERLAP_HA,
        "what_this_is":
            "Observed surface change falling inside a mapped mine working. "
            "Every input is public and every scene identifier is published.",
        "what_this_is_not":
            "NOT a compliance finding. OSM outlines are volunteer-traced from "
            "imagery, not sanctioned lease extents, so nothing here says "
            "'outside the boundary' or 'illegal'. No royalty figure is "
            "possible without production returns.",
    }
    Path(args.out).write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    print(f"\n  {len(findings)} sites with observed change\n")
    for f in findings[:12]:
        print(f"    {(f['site_name'] or '')[:32]:<34} {f['changed_ha']:>8.2f} ha"
              f"  ({f['pct_of_site']}% of site)  {f['sensor'][:18]}")
        print(f"      {f['from_date']} -> {f['to_date']}  ·  {f['district']}, "
              f"{f['state']}")
    print(f"\n  wrote {args.out}")
    return 0 if findings else 1


if __name__ == "__main__":
    sys.exit(main())
