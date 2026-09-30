"""
The boundary split, checked against an answer worked out by hand.

    python data/check_lease_detection.py

WHY THIS DOES NOT TOUCH THE NETWORK. `detect_leases.py` against real imagery
tells you the pipeline runs; it cannot tell you the split is right, because
nobody knows what the true answer over Talcher is. So the scene fetch is
replaced with a raster built to a known shape: a block of changed pixels laid
deliberately across a lease boundary, with the hectares either side computed
in advance. If the detector reports something else, the arithmetic an officer
would have to defend in a hearing is wrong.

The gate is checked here too. A register that is not marked authoritative must
never produce a field claiming ground outside the *sanctioned* boundary, and
that is a property of the code, not of the data it happened to be run on.
"""

import math
import pathlib
import sys

import numpy as np
from rasterio.transform import from_origin

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import detect_leases as dl                                      # noqa: E402

FAILURES = []

# A local metric CRS over the Talcher longitudes, so pixel size is metres and
# the expected hectares are exact rather than approximate.
CRS = "EPSG:32645"
PIXEL_M = 10.0


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + (f"   {detail}" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def lease_at(lon, lat, side_m, lease_id="TS/ML/0001"):
    dlon = side_m / (111320.0 * math.cos(math.radians(lat)))
    dlat = side_m / 110574.0
    ring = [[lon, lat], [lon + dlon, lat], [lon + dlon, lat + dlat],
            [lon, lat + dlat], [lon, lat]]
    return {"lease_id": lease_id, "lessee": "Test Lessee", "mineral": "Coal",
            "status": "active", "expired": False, "district": "Angul",
            "state": "Odisha", "sanctioned_area_ha": round(side_m ** 2 / 10000.0, 2),
            "source": "Test DGM",
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


def fake_diff(mask_spec):
    """
    Stand in for fetch_sentinel.ndvi_difference with a raster whose changed
    pixels are placed exactly where the test wants them.
    """
    def _fn(bbox, early_w, late_w, max_cloud=None):
        import pyproj
        minx, miny, maxx, maxy = bbox
        to_m = pyproj.Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
        x0, y1 = to_m.transform(minx, maxy)
        x1, y0 = to_m.transform(maxx, miny)
        cols = int((x1 - x0) / PIXEL_M)
        rows = int((y1 - y0) / PIXEL_M)
        transform = from_origin(x0, y1, PIXEL_M, PIXEL_M)

        corrected = np.zeros((rows, cols), dtype="float32")
        mask_spec(corrected, transform, (rows, cols), to_m)

        return {"corrected": corrected, "transform": transform, "crs": CRS,
                "scene_shift": 0.0,
                "early": {"id": "TEST_EARLY", "datetime": "2023-02-11",
                          "cloud_pct": 0.0, "platform": "test"},
                "late": {"id": "TEST_LATE", "datetime": "2026-02-15",
                         "cloud_pct": 0.0, "platform": "test"},
                "pixel_m": PIXEL_M, "valid_px": rows * cols,
                "total_px": rows * cols,
                "aoi_bbox": list(bbox), "observed_bbox": list(bbox),
                "aoi_fraction": 1.0}
    return _fn


def run():
    lon, lat, side_m = 85.15, 20.92, 1000.0          # a 100 ha lease
    lease = lease_at(lon, lat, side_m)

    def straddle(corrected, transform, shape, to_m):
        """
        A 400 m x 500 m block of change, half inside the lease and half out:
        it starts 200 m inside the eastern edge and runs 200 m past it.
        """
        rows, cols = shape
        ex, _ = to_m.transform(lon + side_m / (111320.0 * math.cos(math.radians(lat))),
                               lat)
        ox = transform.c
        edge_col = int((ex - ox) / PIXEL_M)
        top = rows // 2 - 25
        corrected[top:top + 50, edge_col - 20:edge_col + 20] = -0.60

    original = dl.fs.ndvi_difference
    try:
        dl.fs.ndvi_difference = fake_diff(straddle)

        f = dl.run_lease(lease, "e", "l", authoritative=True,
                         min_report_ha=dl.MIN_REPORT_HA)
        inside, outside = f["change_inside_ha"], f["change_outside_sanctioned_boundary_ha"]

        # 40 x 50 pixels at 10 m = 20 ha, split 10 / 10 by construction.
        check("the total change area is right",
              abs(f["change_total_ha"] - 20.0) < 0.6, f"got {f['change_total_ha']}")
        check("change inside the boundary is right",
              abs(inside - 10.0) < 0.6, f"got {inside}")
        check("change beyond the boundary is right",
              abs(outside - 10.0) < 0.6, f"got {outside}")
        check("inside and outside sum to the total",
              abs((inside + outside) - f["change_total_ha"]) < 0.1,
              f"{inside} + {outside} vs {f['change_total_ha']}")
        check("an authoritative register names the sanctioned boundary",
              "change_outside_sanctioned_boundary_ha" in f
              and "change_beyond_mapped_outline_ha" not in f)
        check("the scene identifiers reach the finding",
              f["early_scene"] == "TEST_EARLY" and f["late_scene"] == "TEST_LATE")
        check("the beyond-boundary geometry is returned for the map",
              f["geometry"] is not None)
        check("percentage is taken against the sanctioned area",
              abs(f["pct_of_sanctioned"] - 10.0) < 0.8,
              f"got {f['pct_of_sanctioned']}")

        # The same pixels, on a register nobody has vouched for.
        g = dl.run_lease(lease, "e", "l", authoritative=False,
                         min_report_ha=dl.MIN_REPORT_HA)
        check("a non-authoritative register never claims a sanctioned breach",
              "change_outside_sanctioned_boundary_ha" not in g
              and "change_beyond_mapped_outline_ha" in g)
        check("the geometry is identical either way - only the claim changes",
              abs(g["change_beyond_mapped_outline_ha"] - outside) < 0.001)
        check("the finding records which kind of boundary it used",
              g["authoritative_boundary"] is False
              and f["authoritative_boundary"] is True)

        # Two pixels clipping the edge: real registration noise, not a breach.
        def sliver(corrected, transform, shape, to_m):
            rows, cols = shape
            ex, _ = to_m.transform(
                lon + side_m / (111320.0 * math.cos(math.radians(lat))), lat)
            edge_col = int((ex - transform.c) / PIXEL_M)
            corrected[rows // 2:rows // 2 + 2, edge_col:edge_col + 2] = -0.60

        dl.fs.ndvi_difference = fake_diff(sliver)
        s = dl.run_lease(lease, "e", "l", authoritative=True,
                         min_report_ha=dl.MIN_REPORT_HA)
        check("a sub-hectare edge sliver is not reported as a breach",
              s["change_outside_sanctioned_boundary_ha"] == 0.0
              and s["geometry"] is None,
              f"got {s['change_outside_sanctioned_boundary_ha']} ha")

        # Nothing changed at all.
        dl.fs.ndvi_difference = fake_diff(lambda c, t, s_, m: None)
        q = dl.run_lease(lease, "e", "l", authoritative=True,
                         min_report_ha=dl.MIN_REPORT_HA)
        check("a quiet lease reports zero, not an error",
              q["change_total_ha"] == 0.0 and q["changed_px"] == 0
              and q["geometry"] is None)
    finally:
        dl.fs.ndvi_difference = original

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for f_ in FAILURES:
            print(f"  - {f_}")
        return 1
    print("lease detection: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
