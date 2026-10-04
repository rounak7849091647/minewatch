"""
Why -0.25, and not some other number.

    python data/calibrate.py                    # every AOI
    python data/calibrate.py --aoi talcher      # one
    python data/calibrate.py --sweep -0.10 -0.50 0.05

THE QUESTION THIS ANSWERS. `fetch_sentinel.summarise()` thresholds the
corrected NDVI difference at -0.25, and until now that number appeared in the
code with no stated basis anywhere. In a hearing it is the first thing an
operator's counsel goes after -- not the imagery, not the arithmetic, but
"who chose that, and why". "It is what the code does" loses.

THE CONTROL IS IN THE SAME SCENE, WHICH IS THE POINT. A threshold could be
calibrated against ground somebody labelled, and there is no such labelling
for Indian mining leases. So this uses the only control that needs no labels:
the rest of the scene. Every AOI here contains mapped workings (OSM outlines,
via data/ingest.py) and a great deal of ground that is not one. Both halves go
through the identical scene pair, the identical normalisation and the
identical threshold, so anything detected off the workings is not mining -- it
is what the method produces on ground where nothing is being dug.

That gives two numbers per threshold:

    on-working density    detected area per 100 ha of mapped working
    off-working density   detected area per 100 ha of everything else

and their ratio is the threshold's discriminating power on real ground.

WHAT THIS IS NOT. Not precision and recall: the OSM outlines are not a
complete or authoritative inventory, so ground that is genuinely being worked
but was never mapped counts as "off-working" and inflates the control. That
bias is one-directional and worth stating plainly -- it makes the separation
reported here a FLOOR, not a flattering estimate. It also cannot speak to
whether a detection is lawful; that needs the sanctioned boundary, which is
detect_leases.py's job.

Writes data/calibration.json.
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

import fetch_sentinel as fs                                      # noqa: E402
import detect_real as dr                                         # noqa: E402

BOUNDS = ROOT / "data" / "imported_boundaries.json"
OUT = ROOT / "data" / "calibration.json"

DEFAULT_SWEEP = (-0.10, -0.50, 0.05)

# SAR sweeps POSITIVE decibels, and the difference is not cosmetic. An NDVI
# drop has one direction: vegetation goes away. Radar backscatter moves BOTH
# ways when ground is excavated -- a pit floor cut smooth reflects the pulse
# away and gamma-nought falls, the same pit worked in rough benches scatters
# back and it rises -- so the hit rule is |corrected| > t, not corrected < t.
# Sweeping it the optical way would score only half of every excavation and
# report a separation that is wrong in a direction nobody would question.
DEFAULT_SWEEP_SAR = (1.0, 4.0, 0.5)

# Below this many valid pixels on either side the densities are noise and the
# AOI is reported as unusable rather than quietly averaged in.
MIN_PIXELS = 2000

# Two ways an AOI can produce a separation figure that means nothing. Both were
# found by running this: reporting them as weak discrimination would have been
# a wrong conclusion about the detector drawn from a bad control.
#
# CONTROL SATURATED. If this much of the non-working ground trips the
# threshold, the scene is dominated by change that is not mining -- Ramagundam
# sits in the irrigated Godavari valley and returns 13% off-working at -0.25,
# which is cropping, not excavation. The control is not a control any more.
CONTROL_SATURATED_PCT = 5.0
#
# NOTHING HAPPENING. If the mapped workings themselves show no change, the AOI
# says nothing about telling mining apart from anything else -- Ib Valley's one
# mapped polygon was dormant across the window. That is a true observation and
# a useless calibration point.
MIN_ON_DENSITY_PCT = 0.25


def _sweep(start, stop, step):
    """Inclusive sweep, in whichever direction start -> stop runs."""
    step = abs(step)
    out, v = [], start
    if stop <= start:
        while v >= stop - 1e-9:
            out.append(round(v, 4))
            v -= step
    else:
        while v <= stop + 1e-9:
            out.append(round(v, 4))
            v += step
    return out


def _workings_in(bbox):
    """OSM mine outlines whose centroid falls inside the AOI."""
    from shapely.geometry import shape
    doc = json.loads(BOUNDS.read_text(encoding="utf-8"))
    x1, y1, x2, y2 = bbox
    out = []
    for b in doc.get("boundaries") or []:
        cx, cy = b.get("centroid") or (None, None)
        if cx is None or not (x1 <= cx <= x2 and y1 <= cy <= y2):
            continue
        g = shape(b["geometry"])
        if not g.is_valid:
            g = g.buffer(0)
        if not g.is_empty:
            out.append(g)
    return out


def _working_mask(geoms, transform, crs, shape_hw):
    """Burn the outlines onto the scene grid, in the scene's own CRS."""
    import numpy as np
    from rasterio.features import rasterize
    from shapely.ops import transform as shp_transform
    import pyproj

    if not geoms:
        return np.zeros(shape_hw, dtype=bool)
    to_scene = pyproj.Transformer.from_crs("EPSG:4326", crs,
                                           always_xy=True).transform
    projected = [shp_transform(to_scene, g) for g in geoms]
    burned = rasterize(((g, 1) for g in projected), out_shape=shape_hw,
                       transform=transform, fill=0, dtype="uint8",
                       all_touched=False)
    return burned.astype(bool)


def calibrate_aoi(key, cfg, early_w, late_w, thresholds, *, sar=False):
    """
    One AOI, one sensor. Everything below the first three lines is identical
    between them, which is the point: the control, the mask, the densities and
    the separation are the same measurement, so the two numbers can be
    compared. Only the difference raster and the hit rule change.
    """
    import numpy as np

    if sar:
        import fetch_sar
        d = fetch_sar.change(cfg["bbox"], early_w, late_w)
    else:
        d = fs.ndvi_difference(cfg["bbox"], early_w, late_w)
    corrected = d["corrected"]
    valid = np.isfinite(corrected)

    geoms = _workings_in(cfg["bbox"])
    working = _working_mask(geoms, d["transform"], d["crs"], corrected.shape)

    on = valid & working
    off = valid & ~working
    px_ha = (d["pixel_m"] ** 2) / 10000.0
    on_ha, off_ha = on.sum() * px_ha, off.sum() * px_ha

    if on.sum() < MIN_PIXELS or off.sum() < MIN_PIXELS:
        return {"key": key, "name": cfg["name"],
                "usable": False,
                "why": (f"only {int(on.sum())} on-working and "
                        f"{int(off.sum())} off-working valid pixels; "
                        f"below {MIN_PIXELS} the densities are noise"),
                "mapped_workings": len(geoms)}

    rows = []
    for t in thresholds:
        # Both directions for radar; see DEFAULT_SWEEP_SAR.
        hit = valid & ((np.abs(corrected) > t) if sar else (corrected < t))
        hit_on = float((hit & working).sum()) * px_ha
        hit_off = float((hit & ~working).sum()) * px_ha
        den_on = 100.0 * hit_on / on_ha
        den_off = 100.0 * hit_off / off_ha
        rows.append({
            "threshold": t,
            "on_working_ha": round(hit_on, 2),
            "off_working_ha": round(hit_off, 2),
            "on_density_pct": round(den_on, 3),
            "off_density_pct": round(den_off, 3),
            # How many times more likely a pixel is to trip the threshold on a
            # mapped working than off one. This is the number that has to be
            # defensible, not the threshold itself.
            "separation": (round(den_on / den_off, 2) if den_off > 1e-9
                           else None),
        })

    return {
        "key": key,
        "name": cfg["name"],
        "state": cfg["state"], "district": cfg["district"],
        "mineral": cfg["mineral"],
        "usable": True,
        "mapped_workings": len(geoms),
        "on_working_ha": round(on_ha, 1),
        "off_working_ha": round(off_ha, 1),
        "sensor": "Sentinel-1 RTC (SAR)" if sar else "Sentinel-2 L2A (NDVI)",
        "early": d["early"], "late": d["late"],
        "scene_shift": round(d.get("scene_shift", d.get("scene_shift_db", 0.0)), 4),
        "valid_coverage_pct": round(
            100.0 * d["valid_px"] / max(d["total_px"], 1), 1),
        **({"polarisation": d.get("polarisation"),
            "cross_checked_vh": d.get("cross_checked_vh"),
            "relative_orbit": d.get("relative_orbit"),
            "stacked_scenes": d.get("stacked")} if sar else {}),
        "rows": rows,
    }


def usable_sensor_is_sar(results):
    """Whether this run measured radar. Read off the results, not a flag, so
    `--from` re-summarises an old file correctly without being told."""
    for r in results:
        if r.get("usable") and "SAR" in (r.get("sensor") or ""):
            return True
    return False


def _sar_default():
    import fetch_sar
    return fetch_sar.CHANGE_DB


def interpretable(result, at_threshold):
    """
    (ok, why not). An AOI can be perfectly usable and still be unable to say
    anything about discrimination -- see CONTROL_SATURATED_PCT and
    MIN_ON_DENSITY_PCT. Folding one of those into a worst case turns a bad
    control into a false conclusion about the detector.
    """
    if not result.get("usable"):
        return False, result.get("why", "not usable")
    row = next((x for x in result["rows"]
                if x["threshold"] == at_threshold), None)
    if row is None:
        return False, f"not measured at {at_threshold}"
    if row["off_density_pct"] > CONTROL_SATURATED_PCT:
        return False, (f"control saturated: {row['off_density_pct']}% of "
                       f"non-working ground trips {at_threshold}, so the "
                       f"scene is dominated by change that is not mining")
    if row["on_density_pct"] < MIN_ON_DENSITY_PCT:
        return False, (f"nothing happening: {row['on_density_pct']}% of the "
                       f"mapped workings changed, so this AOI cannot "
                       f"distinguish anything from anything")
    return True, None


def summarise(results, thresholds, at_threshold=None):
    """
    The best threshold is the one that separates worst-case best, not the one
    that wins on average -- an average is carried by whichever AOI happens to
    have the most ground in it. AOIs whose control cannot be trusted are named
    and set aside rather than dragging the worst case to zero.
    """
    # The default threshold is the SENSOR's, not optical's. Taking
    # fs.DEFAULT_THRESHOLD for a radar run set every AOI aside as "not
    # measured at -0.25" -- a sweep in dB has no such row -- and reported that
    # no control could be trusted, which was not what the numbers said.
    sar = bool(usable_sensor_is_sar(results))
    at = (at_threshold if at_threshold is not None
          else (_sar_default() if sar else fs.DEFAULT_THRESHOLD))
    usable = [r for r in results if r.get("usable")]
    if not usable:
        return {"usable_aois": 0, "interpretable_aois": 0}

    keep, set_aside = [], []
    for r in usable:
        ok, why = interpretable(r, at)
        (keep if ok else set_aside).append(
            r if ok else {"key": r.get("key"), "name": r.get("name"),
                          "why_set_aside": why})

    per = []
    for t in thresholds:
        seps, offs = [], []
        for r in keep:
            row = next(x for x in r["rows"] if x["threshold"] == t)
            if row["separation"] is not None:
                seps.append(row["separation"])
            offs.append(row["off_density_pct"])
        if not seps:
            continue
        per.append({
            "threshold": t,
            "worst_separation": round(min(seps), 2),
            "median_separation": round(sorted(seps)[len(seps) // 2], 2),
            "worst_off_density_pct": round(max(offs), 3),
            "aois": len(seps),
        })

    best = max(per, key=lambda p: p["worst_separation"]) if per else None
    return {
        "usable_aois": len(usable),
        "interpretable_aois": len(keep),
        "interpreted_at_threshold": at,
        "set_aside": set_aside,
        "by_threshold": per,
        "best_by_worst_case_separation": best,
        "current_default": _sar_default() if sar else fs.DEFAULT_THRESHOLD,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--aoi", action="append",
                    help="limit to these AOI keys (repeatable)")
    ap.add_argument("--years", type=int, default=3)
    ap.add_argument("--sar", action="store_true",
                    help="calibrate the Sentinel-1 radar path instead of "
                         "optical NDVI. Writes calibration_sar.json.")
    ap.add_argument("--sweep", nargs=3, type=float, metavar=("FROM", "TO", "STEP"),
                    help="default -0.10 -0.50 0.05 for NDVI, 1.0 4.0 0.5 for SAR")
    ap.add_argument("--out")
    ap.add_argument("--from", dest="from_file", metavar="calibration.json",
                    help="re-read a previous run and summarise it again "
                         "without refetching a single scene")
    args = ap.parse_args(argv)
    # A separate file, so a radar run cannot silently replace the optical
    # calibration the portal and the detector both read.
    if not args.out:
        args.out = str(OUT.with_name("calibration_sar.json") if args.sar
                       else OUT)

    if args.from_file:
        prev = json.loads(Path(args.from_file).read_text(encoding="utf-8"))
        thresholds = [r["threshold"]
                      for r in next(a for a in prev["aois"]
                                    if a.get("usable"))["rows"]]
        return _report(prev["aois"], thresholds, prev.get("window", {}),
                       args.out, prev.get("generated"))

    keys = args.aoi or list(dr.AOIS)
    unknown = [k for k in keys if k not in dr.AOIS]
    if unknown:
        return print(f"unknown AOI(s): {', '.join(unknown)}") or 1

    sweep = args.sweep or (DEFAULT_SWEEP_SAR if args.sar else DEFAULT_SWEEP)
    thresholds = _sweep(*sweep)
    early_w, late_w = dr.windows(args.years)
    print(f"  {len(keys)} AOI(s) · {early_w} -> {late_w}")
    print(f"  thresholds {thresholds[0]} to {thresholds[-1]} "
          f"({len(thresholds)} steps)\n")

    results = []
    for k in keys:
        try:
            r = calibrate_aoi(k, dr.AOIS[k], early_w, late_w, thresholds,
                              sar=args.sar)
        except Exception as e:                                 # noqa: BLE001
            print(f"    {k:12} no result - {type(e).__name__}: {e}")
            results.append({"key": k, "usable": False,
                            "why": f"{type(e).__name__}: {e}"})
            continue
        results.append(r)
        if not r["usable"]:
            print(f"    {k:12} unusable - {r['why']}")
            continue
        print(f"    {k:12} {r['mapped_workings']:3d} mapped workings · "
              f"{r['on_working_ha']:.0f} ha on / {r['off_working_ha']:.0f} ha off")
        for row in r["rows"]:
            sep = ("  —" if row["separation"] is None
                   else f"{row['separation']:6.1f}x")
            label = (f"{row['threshold']:5.1f}dB" if args.sar
                     else f"{row['threshold']:+.2f}  ")
            print(f"        {label}   on "
                  f"{row['on_density_pct']:6.2f}%   off "
                  f"{row['off_density_pct']:6.2f}%   {sep}")
        print()

    return _report(results, thresholds, {"early": early_w, "late": late_w},
                   args.out)


def _report(results, thresholds, window, out_path, generated=None):
    summary = summarise(results, thresholds)
    payload = {
        "generated": generated or dt.date.today().isoformat(),
        "window": window,
        "control": ("ground in the same scene that carries no mapped mine "
                    "outline; identical dates, normalisation and threshold"),
        "control_bias": ("OSM outlines are not a complete inventory, so "
                         "unmapped workings fall in the control and inflate "
                         "it. The separation reported here is therefore a "
                         "floor, not a best estimate."),
        "summary": summary,
        "aois": results,
    }
    Path(out_path).write_text(json.dumps(payload, indent=1), encoding="utf-8")

    for s in summary.get("set_aside", []):
        print(f"  set aside · {s['key']}: {s['why_set_aside']}")
    if summary.get("set_aside"):
        print()

    if summary.get("by_threshold"):
        print(f"  across the {summary['interpretable_aois']} AOI(s) whose "
              f"control can be trusted:\n")
        print("      thresh   worst sep   median sep   worst off-density")
        for p in summary["by_threshold"]:
            print(f"      {p['threshold']:+.2f}   {p['worst_separation']:8.1f}x"
                  f"   {p['median_separation']:9.1f}x"
                  f"   {p['worst_off_density_pct']:14.2f}%")
        b = summary["best_by_worst_case_separation"]
        print(f"\n  best worst-case separation at {b['threshold']:+.2f} "
              f"({b['worst_separation']}x)")
        print(f"  the detector currently uses "
              f"{summary['current_default']:+.2f}")
    else:
        print("  no AOI had a control that could be trusted; nothing here "
              "supports a threshold choice")
    print(f"\n  wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
