"""
The separation figure has to be arithmetic, not a vibe.

    python data/check_calibration.py

`data/calibrate.py` is what answers "why -0.25" when an operator's counsel
asks. Running it over real scenes shows that it runs; it cannot show that the
densities it reports are right, because nobody knows the true answer over
Talcher. So this builds a raster with a known number of changed pixels inside
and outside a known polygon, and requires the reported densities and their
ratio to match what was put in.

No network: the scene fetch is replaced.
"""

import math
import pathlib
import sys

import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import shape

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import calibrate as cal                                         # noqa: E402

FAILURES = []

CRS = "EPSG:32645"
PIXEL_M = 10.0


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def fake_diff(fill):
    def _fn(bbox, early_w, late_w, max_cloud=None):
        import pyproj
        minx, miny, maxx, maxy = bbox
        to_m = pyproj.Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
        x0, y1 = to_m.transform(minx, maxy)
        x1, y0 = to_m.transform(maxx, miny)
        cols, rows = int((x1 - x0) / PIXEL_M), int((y1 - y0) / PIXEL_M)
        transform = from_origin(x0, y1, PIXEL_M, PIXEL_M)
        corrected = np.zeros((rows, cols), dtype="float32")
        fill(corrected)
        return {"corrected": corrected, "transform": transform, "crs": CRS,
                "scene_shift": 0.0,
                "early": {"id": "E", "datetime": "2023-02-11", "cloud_pct": 0.0},
                "late": {"id": "L", "datetime": "2026-02-15", "cloud_pct": 0.0},
                "pixel_m": PIXEL_M, "valid_px": rows * cols,
                "total_px": rows * cols,
                "aoi_bbox": list(bbox), "observed_bbox": list(bbox),
                "aoi_fraction": 1.0}
    return _fn


def run():
    # An AOI 4 km across, with one 1 km square "mapped working" in it.
    lon, lat = 85.15, 20.92
    span_m = 4000.0
    dlon = span_m / (111320.0 * math.cos(math.radians(lat)))
    dlat = span_m / 110574.0
    bbox = (lon, lat, lon + dlon, lat + dlat)

    work_m = 1000.0
    wdlon = work_m / (111320.0 * math.cos(math.radians(lat)))
    wdlat = work_m / 110574.0
    ring = [[lon, lat], [lon + wdlon, lat], [lon + wdlon, lat + wdlat],
            [lon, lat + wdlat], [lon, lat]]

    cfg = {"bbox": bbox, "name": "Test AOI", "state": "Odisha",
           "district": "Angul", "mineral": "Coal", "note": ""}

    # The working sits at the bottom-left of the AOI, so in raster rows it is
    # the LAST rows and the first columns.
    def fill(a):
        rows, cols = a.shape
        w = int(work_m / PIXEL_M)
        # Half the working's pixels trip a -0.30 threshold.
        a[rows - w:rows - w // 2, 0:w] = -0.40
        # A tenth of one off-working block does too.
        a[0:w // 10, cols - w:cols] = -0.40

    original_diff = cal.fs.ndvi_difference
    original_work = cal._workings_in
    try:
        cal.fs.ndvi_difference = fake_diff(fill)
        working = shape({"type": "Polygon", "coordinates": [ring]})
        cal._workings_in = lambda _bbox: [working]

        r = cal.calibrate_aoi("test", cfg, "e", "l", [-0.30, -0.50])
        check("the AOI is usable", r.get("usable"), str(r.get("why")))
        if not r.get("usable"):
            return 1

        # A 1 km square is 100 ha, and the AOI is 1600 ha, so 1500 ha is off.
        # The tolerance is 5% because two approximations sit between the two
        # numbers, both of them correct: rasterize() burns a pixel only when
        # its CENTRE falls inside the polygon, which is the unbiased choice
        # for measuring a region and costs up to half a pixel on each edge;
        # and this fixture places the corners with a spherical approximation
        # while the areas are measured in UTM metres.
        check("the on-working area is measured from the polygon",
              abs(r["on_working_ha"] - 100.0) / 100.0 < 0.05,
              f"{r['on_working_ha']} ha")
        check("the off-working area is the rest of the scene",
              abs(r["off_working_ha"] - 1500.0) < 12.0, f"{r['off_working_ha']} ha")

        row = r["rows"][0]
        check("on-working density is half the working, as constructed",
              abs(row["on_density_pct"] - 50.0) < 2.0,
              f"{row['on_density_pct']}%")
        # 10 ha tripped off-working out of ~1500 ha = ~0.67%.
        check("off-working density counts only the control ground",
              abs(row["off_density_pct"] - 0.67) < 0.15,
              f"{row['off_density_pct']}%")
        check("separation is on-density divided by off-density",
              abs(row["separation"]
                  - row["on_density_pct"] / row["off_density_pct"]) < 0.05,
              f"{row['separation']}")

        quiet = r["rows"][1]
        check("a threshold nothing reaches reports zero, not an error",
              quiet["on_density_pct"] == 0.0 and quiet["separation"] is None)

        # An AOI too small to say anything about is refused, not averaged in.
        tiny = dict(cfg, bbox=(lon, lat, lon + wdlon / 8, lat + wdlat / 8))
        t = cal.calibrate_aoi("tiny", tiny, "e", "l", [-0.30])
        check("an AOI with too few pixels is reported unusable",
              t.get("usable") is False and "below" in t["why"], str(t))

        # The summary must pick on the WORST AOI, not the average.
        def aoi(key, rows):
            return {"key": key, "name": key, "usable": True, "rows": rows}

        good = aoi("good", [
            {"threshold": -0.25, "separation": 9.0,
             "on_density_pct": 4.0, "off_density_pct": 0.1},
            {"threshold": -0.30, "separation": 2.0,
             "on_density_pct": 2.0, "off_density_pct": 0.05}])
        bad = aoi("bad", [
            {"threshold": -0.25, "separation": 1.1,
             "on_density_pct": 3.3, "off_density_pct": 3.0},
            {"threshold": -0.30, "separation": 3.0,
             "on_density_pct": 3.0, "off_density_pct": 1.0}])
        s = cal.summarise([good, bad], [-0.25, -0.30])
        check("the best threshold is chosen on the worst AOI, not the mean",
              s["best_by_worst_case_separation"]["threshold"] == -0.30,
              str(s["best_by_worst_case_separation"]))
        check("the worst off-working density is carried, not smoothed",
              s["by_threshold"][0]["worst_off_density_pct"] == 3.0,
              str(s["by_threshold"][0]))
        check("the summary states the threshold actually in use",
              s["current_default"] == cal.fs.DEFAULT_THRESHOLD)

        # An AOI whose control is swamped by non-mining change must be named
        # and set aside. Folding it in reads as "the detector does not work"
        # when what failed was the control. Ramagundam did exactly this.
        saturated = aoi("saturated", [
            {"threshold": -0.25, "separation": 0.19,
             "on_density_pct": 2.6, "off_density_pct": 13.4},
            {"threshold": -0.30, "separation": 0.2,
             "on_density_pct": 1.8, "off_density_pct": 10.6}])
        s2 = cal.summarise([good, saturated], [-0.25, -0.30])
        check("an AOI whose control is saturated is set aside",
              [x["key"] for x in s2["set_aside"]] == ["saturated"],
              str(s2["set_aside"]))
        check("setting it aside says why",
              "control saturated" in s2["set_aside"][0]["why_set_aside"])
        check("a saturated AOI does not drag the worst case down",
              s2["by_threshold"][0]["worst_separation"] == 9.0,
              str(s2["by_threshold"][0]))

        # An AOI where the workings themselves did nothing is a true
        # observation and a useless calibration point. Ib Valley did this.
        dormant = aoi("dormant", [
            {"threshold": -0.25, "separation": 0.0,
             "on_density_pct": 0.0, "off_density_pct": 0.74},
            {"threshold": -0.30, "separation": 0.0,
             "on_density_pct": 0.0, "off_density_pct": 0.41}])
        s3 = cal.summarise([good, dormant], [-0.25, -0.30])
        check("an AOI where nothing changed on the workings is set aside",
              [x["key"] for x in s3["set_aside"]] == ["dormant"],
              str(s3["set_aside"]))
        check("that reason is distinguished from a saturated control",
              "nothing happening" in s3["set_aside"][0]["why_set_aside"])
        check("the count of interpretable AOIs is reported, not just usable",
              s3["usable_aois"] == 2 and s3["interpretable_aois"] == 1,
              str({k: s3[k] for k in ("usable_aois", "interpretable_aois")}))

        # And if nothing survives, say so rather than inventing a best.
        s4 = cal.summarise([saturated, dormant], [-0.25, -0.30])
        check("with no trustworthy control there is no recommendation",
              s4["by_threshold"] == []
              and s4["best_by_worst_case_separation"] is None, str(s4))
    finally:
        # ---- the radar path ------------------------------------------
        #
        # THE ONE THING THAT WOULD BE SILENTLY WRONG. An NDVI drop has one
        # direction; radar backscatter moves BOTH ways when ground is
        # excavated -- a pit floor cut smooth reflects the pulse away and
        # gamma-nought falls, the same pit worked in rough benches scatters
        # back and it rises. If the sweep kept the optical rule (corrected <
        # t) it would score only the darkening half, report roughly half the
        # on-working density, and produce a separation that is wrong in a
        # direction nobody would question.
        #
        # So this fills the working with change in BOTH directions and
        # asserts the calibrator counts all of it.
        def fill_sar(a):
            rows, cols = a.shape
            w = int(work_m / PIXEL_M)
            a[rows - w:rows - w // 2, 0:w] = -4.0      # darker: smooth floor
            a[rows - w // 2:rows, 0:w] = +4.0          # brighter: rough bench
            a[0:w // 10, cols - w:cols] = -4.0         # a little off-working

        import types
        fake_sar = types.SimpleNamespace(
            change=lambda bbox, e, l, **kw: {
                **fake_diff(fill_sar)(bbox, e, l),
                "scene_shift_db": 0.0, "polarisation": "VV",
                "cross_checked_vh": True, "relative_orbit": 99, "stacked": 8,
            },
            CHANGE_DB=3.0)
        sys.modules["fetch_sar"] = fake_sar
        rs = cal.calibrate_aoi("test-sar", cfg, "e", "l", [3.0], sar=True)
        check("the radar path produces a result", rs.get("usable"),
              str(rs.get("why")))
        if rs.get("usable"):
            check("it is labelled as the radar sensor",
                  "SAR" in (rs.get("sensor") or ""), rs.get("sensor"))
            row = rs["rows"][0]
            # Every pixel of the working changed, half down and half up.
            check("both directions of change are counted, not just one",
                  row["on_density_pct"] > 90,
                  f"on-working density {row['on_density_pct']}% at 3.0 dB; "
                  f"about 50% means the sweep kept the one-sided optical rule "
                  f"and threw away the brightening half of every excavation")
            check("the radar separation is computed the same way",
                  row["separation"] is not None and row["separation"] > 5,
                  row)
            summ = cal.summarise([rs], [3.0])
            check("a radar run is summarised at the radar default threshold, "
                  "not the optical one",
                  summ.get("interpreted_at_threshold") == 3.0,
                  f"{summ.get('interpreted_at_threshold')} -- taking "
                  f"fs.DEFAULT_THRESHOLD here set every AOI aside as 'not "
                  f"measured at -0.25', because a sweep in dB has no such row")
        sys.modules.pop("fetch_sar", None)

        cal.fs.ndvi_difference = original_diff
        cal._workings_in = original_work

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("calibration: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
