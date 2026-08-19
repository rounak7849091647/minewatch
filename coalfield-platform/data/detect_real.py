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
    from shapely.geometry import box, mapping
    from shapely.ops import unary_union, transform as shp_transform
    from rasterio.transform import xy
    import pyproj

    t0 = time.time()
    d = fs.ndvi_difference(cfg["bbox"], early_w, late_w)
    corrected = d["corrected"]
    mask = np.isfinite(corrected) & (corrected < fs.summarise(d)["threshold"])
    changed = int(mask.sum())

    polys = []
    if changed:
        # Run-length along each row, exactly as detect_change.py does: one
        # box per RUN of changed pixels rather than per pixel. At 10 m a
        # square kilometre is ten thousand pixels and unioning them one at a
        # time is minutes of work for the same answer.
        tr = d["transform"]
        rows, cols = mask.shape
        for r in range(rows):
            row = mask[r]
            if not row.any():
                continue
            c = 0
            while c < cols:
                if not row[c]:
                    c += 1
                    continue
                c0 = c
                while c < cols and row[c]:
                    c += 1
                x0, y0 = xy(tr, r, c0, offset="ul")
                x1, y1 = xy(tr, r + 1, c, offset="ul")
                polys.append(box(min(x0, x1), min(y0, y1),
                                 max(x0, x1), max(y0, y1)))

    geom_ll = None
    patches = []
    if polys:
        merged = unary_union(polys)
        to_ll = pyproj.Transformer.from_crs(d["crs"], "EPSG:4326",
                                            always_xy=True).transform
        merged_ll = shp_transform(to_ll, merged)
        # Drop speckle. Below half a hectare at 10 m is fifty pixels, which is
        # as easily a misregistration edge or a harvested field as a pit.
        parts = ([merged_ll] if merged_ll.geom_type == "Polygon"
                 else list(merged_ll.geoms))
        keep = []
        for p in parts:
            ha = _area_ha(p)
            if ha >= 0.5:
                keep.append(p)
                patches.append(round(ha, 3))
        if keep:
            geom_ll = unary_union(keep)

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
        "valid_coverage_pct": round(
            100.0 * d["valid_px"] / max(d["total_px"], 1), 1),
        "geometry": mapping(geom_ll) if geom_ll is not None else None,
        "seconds": round(time.time() - t0, 1),
    }


def _area_ha(geom):
    """Planar area in hectares via a local scaling, good enough at this size."""
    import math
    from shapely.ops import transform as shp_transform
    lat0 = geom.centroid.y
    kx = 111320.0 * math.cos(math.radians(lat0))
    m = shp_transform(lambda x, y, z=None: (x * kx, y * 110574.0), geom)
    return m.area / 10000.0


def run_sar(key: str, cfg: dict, early_w: str, late_w: str) -> dict:
    """
    The same AOI, through radar instead of optical.

    Kept in this file rather than its own so the two detectors share the AOI
    list, the vectoriser and the output format. What differs is the physics,
    and that lives in fetch_sar.py.
    """
    import numpy as np
    from shapely.geometry import box, mapping
    from shapely.ops import unary_union, transform as shp_transform
    from rasterio.transform import xy
    import pyproj
    import fetch_sar as sar

    t0 = time.time()
    d = sar.change(cfg["bbox"], early_w, late_w)
    mask = d["brighter"] | d["darker"]

    polys = []
    tr = d["transform"]
    rows, cols = mask.shape
    for r in range(rows):
        row = mask[r]
        if not row.any():
            continue
        c = 0
        while c < cols:
            if not row[c]:
                c += 1
                continue
            c0 = c
            while c < cols and row[c]:
                c += 1
            x0, y0 = xy(tr, r, c0, offset="ul")
            x1, y1 = xy(tr, r + 1, c, offset="ul")
            polys.append(box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))

    geom_ll, patches = None, []
    if polys:
        to_ll = pyproj.Transformer.from_crs(d["crs"], "EPSG:4326",
                                            always_xy=True).transform
        merged = shp_transform(to_ll, unary_union(polys))
        parts = ([merged] if merged.geom_type == "Polygon" else list(merged.geoms))
        keep = []
        for pp in parts:
            ha = _area_ha(pp)
            if ha >= 0.5:
                keep.append(pp)
                patches.append(round(ha, 3))
        if keep:
            geom_ll = unary_union(keep)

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
        "valid_coverage_pct": round(100.0 * d["valid_px"] / max(d["total_px"], 1), 1),
        "geometry": mapping(geom_ll) if geom_ll is not None else None,
        "seconds": round(time.time() - t0, 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sar", action="store_true",
                    help="also run Sentinel-1 radar, which works through "
                         "monsoon cloud when optical returns nothing")
    ap.add_argument("--aoi", choices=sorted(AOIS), action="append")
    ap.add_argument("--years", type=int, default=5,
                    help="how far back the early window sits")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    early_w, late_w = windows(args.years)
    keys = args.aoi or sorted(AOIS)
    print(f"Real Sentinel-2 change detection")
    print(f"  early window {early_w}")
    print(f"  late  window {late_w}")
    print(f"  source       {fs.STAC_URL} / {fs.COLLECTION}\n")

    results, failed = [], []
    for k in keys:
        cfg = AOIS[k]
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
    Path(args.out).write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"\n  wrote {args.out}")
    print(f"  {len(results)} AOIs detected, {len(failed)} skipped")
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
