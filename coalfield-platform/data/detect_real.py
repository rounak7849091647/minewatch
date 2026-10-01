"""
Change detection over REAL Sentinel-2 imagery, on real Indian mining ground.

    python data/detect_real.py                 # all AOIs
    python data/detect_real.py --aoi talcher   # one
    python data/detect_real.py --years 3

WHAT THIS IS, AND WHAT IT IS NOT. The 140 mines in this platform are
synthetic: invented polygons at invented positions. Running real imagery over
them would produce real observations of ground that has nothing to do with
those leases, and "change outside the lease boundary" would be meaningless.

So this does not touch the seeded demonstration at all. It runs the same
detector -- the same NDVI differencing, the same scene-wide normalisation, the
same threshold, the same vectoriser -- over named, real mining areas, and
reports what is actually there. `detect_change.py` continues to drive the
planted-case validation on synthetic pixels; this shows the detector working
on ground anyone can go and check.

The two are kept in separate outputs on purpose. A demonstration that quietly
mixed real detections into synthetic ones would be the single most misleading
thing this project could do.
"""

import argparse
import json
import pathlib
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

import fetch_sentinel as fs                                  # noqa: E402

OUT = ROOT / "data" / "real_change.json"

# Real places, real coordinates. Each is an area where opencast mining is
# known to be active, chosen so the detector has something genuine to find.
AOIS = {
    "talcher": {
        "name": "Talcher Coalfield",
        "state": "Odisha", "district": "Angul", "mineral": "Coal",
        "bbox": (85.10, 20.88, 85.30, 21.02),
        "note": "One of India's largest opencast coal complexes.",
    },
    "ib-valley": {
        "name": "Ib Valley Coalfield",
        "state": "Odisha", "district": "Jharsuguda", "mineral": "Coal",
        "bbox": (83.90, 21.80, 84.10, 21.96),
        "note": "Lakhanpur and Belpahar opencast blocks.",
    },
    "joda": {
        "name": "Joda-Barbil Iron Ore Belt",
        "state": "Odisha", "district": "Keonjhar", "mineral": "Iron Ore",
        "bbox": (85.35, 21.98, 85.55, 22.14),
        "note": "Dense cluster of working iron ore leases.",
    },
    "mangampet": {
        "name": "Mangampet Barytes Deposit",
        "state": "Andhra Pradesh", "district": "YSR Kadapa", "mineral": "Barytes",
        "bbox": (79.20, 14.28, 79.34, 14.40),
        "note": "The largest barytes deposit worked anywhere.",
    },
    "ramagundam": {
        "name": "Ramagundam / Godavari Valley",
        "state": "Telangana", "district": "Peddapalli", "mineral": "Coal",
        "bbox": (79.40, 18.68, 79.60, 18.84),
        "note": "Singareni opencast workings.",
    },
}

# Dry season both ends. Comparing a dry image against a monsoon one puts a
# whole-landscape NDVI collapse into the difference; the median correction
# removes the bulk of it, but starting from comparable phenology means the
# correction is a refinement rather than the main event.
EARLY_MONTHS = "11-01/{y}-02-28"


def windows(years_back: int):
    today = date.today()
    late_y = today.year - 1
    early_y = late_y - years_back
    return (f"{early_y}-11-01/{early_y + 1}-02-28",
            f"{late_y}-11-01/{late_y + 1}-02-28")


def run_aoi(key: str, cfg: dict, early_w: str, late_w: str) -> dict:
    import numpy as np
    from shapely.geometry import mapping

    import vectorise as vec

    t0 = time.time()
    d = fs.ndvi_difference(cfg["bbox"], early_w, late_w)
    corrected = d["corrected"]
    mask = np.isfinite(corrected) & (corrected < fs.summarise(d)["threshold"])
    changed = int(mask.sum())

    geom_ll, patches, dropped = (None, [], [])
    if changed:
        geom_ll, patches, dropped = vec.mask_to_polygons(
            mask, d["transform"], d["crs"])

    total_ha = round(sum(patches), 2)
    px_m2 = d["pixel_m"] ** 2
    return {
        "key": key,
        **{k: cfg[k] for k in ("name", "state", "district", "mineral", "note")},
        "aoi_bbox": d["aoi_bbox"],
        "observed_bbox": d["observed_bbox"],
        "aoi_fraction": d["aoi_fraction"],
        "early": d["early"], "late": d["late"],
        "sensor": "Sentinel-2 L2A",
        "index_used": "NDVI",
        "pixel_m": d["pixel_m"],
        "threshold": fs.summarise(d)["threshold"],
        "scene_shift": round(d["scene_shift"], 4),
        "changed_px": changed,
        "raw_changed_ha": round(changed * px_m2 / 10000.0, 2),
        "change_ha": total_ha,
        "patches": len(patches),
        "largest_patch_ha": max(patches) if patches else 0.0,
        # How much raw signal the half-hectare floor removed. Without this a
        # quiet AOI and a speckle-heavy one report the same "0 ha".
        "patches_below_floor": len(dropped),
        "below_floor_ha": round(sum(dropped), 2),
        "valid_coverage_pct": round(
            100.0 * d["valid_px"] / max(d["total_px"], 1), 1),
        "geometry": (vec.round_coords(mapping(geom_ll))
                     if geom_ll is not None else None),
        "seconds": round(time.time() - t0, 1),
    }


def run_sar(key: str, cfg: dict, early_w: str, late_w: str) -> dict:
    """
    The same AOI, through radar instead of optical.

    Kept in this file rather than its own so the two detectors share the AOI
    list, the vectoriser and the output format. What differs is the physics,
    and that lives in fetch_sar.py.
    """
    from shapely.geometry import mapping

    import vectorise as vec
    import fetch_sar as sar

    t0 = time.time()
    d = sar.change(cfg["bbox"], early_w, late_w)
    mask = d["brighter"] | d["darker"]

    geom_ll, patches, dropped = vec.mask_to_polygons(
        mask, d["transform"], d["crs"])

    return {
        "key": key + "-sar",
        **{k: cfg[k] for k in ("name", "state", "district", "mineral", "note")},
        "name": cfg["name"] + " (radar)",
        "aoi_bbox": list(cfg["bbox"]),
        "observed_bbox": list(cfg["bbox"]),
        "aoi_fraction": 1.0,
        "early": {"id": d["early"]["id"], "datetime": d["early"]["datetime"],
                  "cloud_pct": None, "scenes": d["early"]["scenes"]},
        "late": {"id": d["late"]["id"], "datetime": d["late"]["datetime"],
                 "cloud_pct": None, "scenes": d["late"]["scenes"]},
        "sensor": "Sentinel-1 RTC (SAR)",
        "index_used": f"gamma0 log-ratio {d['polarisation']}",
        "pixel_m": d["pixel_m"],
        "threshold": d["threshold_db"],
        "scene_shift": d["scene_shift_db"],
        "changed_px": int(mask.sum()),
        "raw_changed_ha": d["changed_ha"],
        "change_ha": round(sum(patches), 2),
        "brighter_ha": d["brighter_ha"],
        "darker_ha": d["darker_ha"],
        "relative_orbit": d["relative_orbit"],
        "orbit_state": d["orbit_state"],
        "stacked_passes": d["stacked"],
        "cross_checked_vh": d["cross_checked_vh"],
        "patches": len(patches),
        "largest_patch_ha": max(patches) if patches else 0.0,
        # How much raw signal the half-hectare floor removed. Without this a
        # quiet AOI and a speckle-heavy one report the same "0 ha".
        "patches_below_floor": len(dropped),
        "below_floor_ha": round(sum(dropped), 2),
        "valid_coverage_pct": round(100.0 * d["valid_px"] / max(d["total_px"], 1), 1),
        "geometry": (vec.round_coords(mapping(geom_ll))
                     if geom_ll is not None else None),
        "seconds": round(time.time() - t0, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sar", action="store_true",
                    help="also run Sentinel-1 radar, which works through "
                         "monsoon cloud when optical returns nothing")
    ap.add_argument("--aoi", action="append",
                    help="AOI key; from the built-in list, or from the file "
                         "given by --aoi-file")
    ap.add_argument("--aoi-file",
                    help="a data/aoi_plan.json, so the windows come from "
                         "where mining actually is rather than from five "
                         "boxes somebody typed")
    ap.add_argument("--years", type=int, default=5,
                    help="how far back the early window sits")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    early_w, late_w = windows(args.years)
    aois = dict(AOIS)
    if args.aoi_file:
        plan = json.loads(pathlib.Path(args.aoi_file).read_text(encoding="utf-8"))
        # The plan replaces the built-ins rather than adding to them: mixing
        # hand-picked windows with derived ones makes a run impossible to
        # reproduce from the plan alone.
        aois = {a["key"]: {**a, "bbox": tuple(a["bbox"])} for a in plan["aois"]}
        print(f"  {len(aois)} AOI(s) from {args.aoi_file}")
    unknown = [k for k in (args.aoi or []) if k not in aois]
    if unknown:
        return print(f"unknown AOI(s): {', '.join(unknown)}") or 1
    keys = args.aoi or sorted(aois)
    print(f"Real Sentinel-2 change detection")
    print(f"  early window {early_w}")
    print(f"  late  window {late_w}")
    print(f"  source       {fs.STAC_URL} / {fs.COLLECTION}\n")

    results, failed = [], []
    for k in keys:
        cfg = aois[k]
        try:
            r = run_aoi(k, cfg, early_w, late_w)
            results.append(r)
            print(f"  {r['name']:<34} {r['early']['datetime']} -> "
                  f"{r['late']['datetime']}")
            print(f"    {r['change_ha']:>9.2f} ha in {r['patches']} patches "
                  f"(largest {r['largest_patch_ha']} ha) · "
                  f"shift {r['scene_shift']:+.4f} · "
                  f"coverage {r['valid_coverage_pct']}% · {r['seconds']}s")
        except fs.ImageryUnavailable as e:
            failed.append((k, str(e)))
            print(f"  {cfg['name']:<34} SKIPPED - {e}")
        except Exception as e:                       # noqa: BLE001
            failed.append((k, f"{type(e).__name__}: {e}"))
            print(f"  {cfg['name']:<34} FAILED  - {type(e).__name__}: {e}")

        if args.sar:
            try:
                r = run_sar(k, cfg, early_w, late_w)
                results.append(r)
                print(f"  {r['name']:<34} {r['early']['datetime']} -> "
                      f"{r['late']['datetime']}  [radar]")
                print(f"    {r['change_ha']:>9.2f} ha in {r['patches']} patches · "
                      f"orbit {r['relative_orbit']} {r['orbit_state']} · "
                      f"{r['stacked_passes']} passes · VH check "
                      f"{r['cross_checked_vh']} · {r['seconds']}s")
            except Exception as e:                   # noqa: BLE001
                failed.append((k + "-sar", f"{type(e).__name__}: {e}"))
                print(f"  {cfg['name']:<34} radar SKIPPED - {str(e)[:70]}")

    payload = {
        "generated": date.today().isoformat(),
        "source": {"stac": fs.STAC_URL, "collection": fs.COLLECTION,
                   "bands": ["red (B04)", "nir (B08)"], "pixel_m": 10.0},
        "early_window": early_w, "late_window": late_w,
        "detections": results,
        "skipped": [{"aoi": k, "reason": r} for k, r in failed],
        "disclaimer":
            "These detections are REAL observations from Sentinel-2 over real "
            "mining areas. They are NOT related to the 140 synthetic mines "
            "elsewhere in this platform. New bare ground is not by itself "
            "evidence of illegal mining - it is a prompt to check the lease.",
    }
    # Compact, not indented: these files are millions of coordinates with a
    # small report on top, and indent=1 spends a newline and a space on each
    # one -- 22 MB against 8.7 MB for byte-identical data, which put this
    # file over the 20 MB ceiling data/check_dockerfile.py holds the API
    # image to. Read the report fields with jq, not by eye.
    Path(args.out).write_text(json.dumps(payload, separators=(",", ":")),
                              encoding="utf-8")
    print(f"\n  wrote {args.out}")
    print(f"  {len(results)} AOIs detected, {len(failed)} skipped")
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
