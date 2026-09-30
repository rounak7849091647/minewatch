"""
Real imagery, against the sanctioned boundary.

    python data/detect_leases.py --register data/lease_register.json
    python data/detect_leases.py --register ... --limit 5 --years 2

WHERE THIS SITS. `detect_real.py` runs the detector over named coalfields and
reports what changed. `detect_real_sites.py` intersects that with OSM outlines
and reports change inside a mapped working -- honest, public, and explicitly
not a compliance finding. This is the third rung, and the only one that can
produce evidence: the same detector, measured against the extent a Directorate
actually granted.

WHAT MAKES THIS DIFFERENT FROM THE OTHER TWO. It splits the change polygon on
the lease boundary. `change_inside_ha` is production the lease permits;
`change_outside_ha` is ground disturbed beyond what was sanctioned, which is
the finding an officer can serve. Neither number means anything if the
boundary is a volunteer tracing, so:

**The register must be marked authoritative or this will not say "outside the
sanctioned boundary".** On a register that is not, the same geometry is
reported as `change_beyond_outline_ha` and labelled reconnaissance. That is not
a formality. The whole reason the OSM path exists separately is that a
crowd-mapped outline presented as a lease line would be fabricated authority,
and the fastest way to reintroduce that is a flag nobody checked.

WHAT IT STILL CANNOT SAY. Not a tonnage and not a royalty figure. NDVI
difference measures area of new bare ground, not depth; volume needs a surveyed
floor (`api/volumetry.py`) and royalty needs production returns. A finding here
is "this much ground outside the boundary changed between these two dated,
named scenes" -- checkable by anyone who pulls the same two scenes.

WHY EVERY FINDING CARRIES ITS SCENE IDS. An officer is going to be asked, in a
hearing, where the number came from. "The system flagged it" is the answer that
has left half of India's Mining Surveillance System triggers unactioned. The
scene identifiers, the dates, the threshold and the scene-wide shift are all in
the output so the arithmetic can be repeated by somebody who does not trust it.
"""

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

import fetch_sentinel as fs                                      # noqa: E402
import vectorise as vec                                          # noqa: E402

OUT = ROOT / "data" / "lease_findings.json"

# Ground beyond the boundary worth reporting. Below this, two independently
# produced datasets -- a survey polygon and a 10 m raster -- disagreeing at
# their shared edge explains it without anything having happened.
MIN_REPORT_HA = 0.5

# How far outside the lease to look. A breach is contiguous with the pit, and
# a wider window costs scene area without adding evidence.
PAD_M = 300.0


def _pad_bbox(geom, pad_m=PAD_M):
    import math
    minx, miny, maxx, maxy = geom.bounds
    lat = (miny + maxy) / 2.0
    dlon = pad_m / (111320.0 * math.cos(math.radians(lat)))
    dlat = pad_m / 110574.0
    return (minx - dlon, miny - dlat, maxx + dlon, maxy + dlat)


def _shape(geom):
    from shapely.geometry import shape
    g = shape(geom)
    return g if g.is_valid else g.buffer(0)


def windows(years_back):
    """A dated pair: the same season, `years_back` apart, so phenology cancels."""
    today = dt.date.today()
    late_y, early_y = today.year, today.year - years_back
    return (f"{early_y - 1}-11-01/{early_y}-02-28",
            f"{late_y - 1}-11-01/{late_y}-02-28")


def run_lease(lease, early_w, late_w, *, authoritative, min_report_ha):
    import numpy as np
    from shapely.geometry import mapping

    t0 = time.time()
    boundary = _shape(lease["geometry"])
    bbox = _pad_bbox(boundary)

    d = fs.ndvi_difference(bbox, early_w, late_w)
    threshold = fs.summarise(d)["threshold"]
    mask = np.isfinite(d["corrected"]) & (d["corrected"] < threshold)
    changed_px = int(mask.sum())

    change, kept, dropped = (None, [], [])
    if changed_px:
        change, kept, dropped = vec.mask_to_polygons(
            mask, d["transform"], d["crs"])

    inside_ha = outside_ha = 0.0
    outside_geom = None
    if change is not None and not change.is_empty:
        inside = change.intersection(boundary)
        outside = change.difference(boundary)
        if not inside.is_empty:
            inside_ha = round(vec.area_ha(inside), 2)
        if not outside.is_empty:
            # The floor applies per patch outside, not to their sum: six
            # separate edge slivers are still six slivers.
            parts = ([outside] if outside.geom_type == "Polygon"
                     else list(outside.geoms))
            keep = [p for p in parts if vec.area_ha(p) >= min_report_ha]
            if keep:
                from shapely.ops import unary_union
                outside_geom = unary_union(keep)
                outside_ha = round(vec.area_ha(outside_geom), 2)

    beyond_key = ("change_outside_sanctioned_boundary_ha" if authoritative
                  else "change_beyond_mapped_outline_ha")

    return {
        "lease_id": lease["lease_id"],
        "lessee": lease["lessee"],
        "mineral": lease["mineral"],
        "status": lease["status"],
        "expired": lease.get("expired"),
        "district": lease.get("district"),
        "state": lease.get("state"),
        "sanctioned_area_ha": lease.get("sanctioned_area_ha"),
        "boundary_source": lease.get("source"),
        "authoritative_boundary": authoritative,

        "sensor": "Sentinel-2 L2A",
        "index_used": "NDVI",
        "pixel_m": d["pixel_m"],
        "threshold": threshold,
        "scene_shift": round(d["scene_shift"], 4),
        "from_date": d["early"]["datetime"],
        "to_date": d["late"]["datetime"],
        "early_scene": d["early"]["id"],
        "late_scene": d["late"]["id"],
        "early_cloud_pct": d["early"]["cloud_pct"],
        "late_cloud_pct": d["late"]["cloud_pct"],
        "aoi_fraction": d["aoi_fraction"],
        "valid_coverage_pct": round(
            100.0 * d["valid_px"] / max(d["total_px"], 1), 1),

        "changed_px": changed_px,
        "change_total_ha": round(sum(kept), 2),
        "change_inside_ha": inside_ha,
        beyond_key: outside_ha,
        "patches_below_floor": len(dropped),
        "pct_of_sanctioned": (
            round(100.0 * inside_ha / lease["sanctioned_area_ha"], 1)
            if lease.get("sanctioned_area_ha") else None),
        "geometry": (vec.round_coords(mapping(outside_geom))
                     if outside_geom is not None else None),
        "seconds": round(time.time() - t0, 1),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--register", default=str(ROOT / "data" /
                                              "lease_register.json"))
    ap.add_argument("--years", type=int, default=2,
                    help="how far back the earlier scene is drawn from")
    ap.add_argument("--limit", type=int,
                    help="stop after this many leases")
    ap.add_argument("--lease", action="append",
                    help="run only these lease_ids (repeatable)")
    ap.add_argument("--min-report-ha", type=float, default=MIN_REPORT_HA)
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    path = Path(args.register)
    if not path.exists():
        print(f"no register at {path}")
        print("Build one from a Directorate export first:")
        print("  python data/ingest_leases.py --features <export>.geojson \\")
        print("      --source '<State> DGM' --map lease_id=...,lessee=... \\")
        print("      --authoritative")
        return 1

    doc = json.loads(path.read_text(encoding="utf-8"))
    leases = doc.get("leases") or []
    authoritative = bool((doc.get("report") or {}).get("authoritative"))
    if not leases:
        print("register holds no leases")
        return 1

    if args.lease:
        wanted = set(args.lease)
        leases = [l for l in leases if l["lease_id"] in wanted]
    if args.limit:
        leases = leases[:args.limit]

    early_w, late_w = windows(args.years)
    print(f"  {len(leases)} lease(s) · {early_w} -> {late_w}")
    print(f"  boundaries are {'AUTHORITATIVE' if authoritative else 'NOT authoritative'}"
          f" ({doc['report'].get('source')})")
    if not authoritative:
        print("  findings will report change beyond the mapped outline, "
              "not a boundary breach")
    print()

    findings, failed = [], []
    for lease in leases:
        try:
            f = run_lease(lease, early_w, late_w, authoritative=authoritative,
                          min_report_ha=args.min_report_ha)
        except Exception as exc:                               # noqa: BLE001
            # An AOI with no cloud-free pair is the normal monsoon outcome, not
            # a bug. It is recorded so a silent gap never reads as "no change".
            failed.append({"lease_id": lease["lease_id"],
                           "reason": f"{type(exc).__name__}: {exc}"})
            print(f"    {lease['lease_id']:<18} no result - {exc}")
            continue

        beyond = (f.get("change_outside_sanctioned_boundary_ha")
                  or f.get("change_beyond_mapped_outline_ha") or 0.0)
        findings.append(f)
        print(f"    {f['lease_id']:<18} inside {f['change_inside_ha']:>8.2f} ha"
              f"   beyond {beyond:>8.2f} ha   {f['from_date']} -> {f['to_date']}")

    beyond_key = ("change_outside_sanctioned_boundary_ha" if authoritative
                  else "change_beyond_mapped_outline_ha")
    payload = {
        "generated": dt.date.today().isoformat(),
        "register": {
            "path": str(path),
            "source": doc["report"].get("source"),
            "authoritative": authoritative,
        },
        "window": {"early": early_w, "late": late_w, "years_back": args.years},
        "leases_attempted": len(leases),
        "leases_with_result": len(findings),
        "no_result": failed,
        "findings": sorted(findings, key=lambda f: -(f.get(beyond_key) or 0)),
        "what_this_is": (
            "Observed NDVI change between two named Sentinel-2 scenes, split "
            "on the lease boundary. Every scene id is published."),
        "what_this_is_not": (
            "Not a tonnage and not a royalty figure: NDVI difference measures "
            "area, not depth." + ("" if authoritative else
            " The boundaries are not sanctioned extents, so nothing here "
            "states a breach.")),
    }
    Path(args.out).write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    print(f"\n  {len(findings)} lease(s) with a result, {len(failed)} without")
    if findings:
        worst = payload["findings"][0]
        print(f"  largest beyond-boundary change: {worst['lease_id']} "
              f"{worst.get(beyond_key)} ha")
    print(f"  wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
