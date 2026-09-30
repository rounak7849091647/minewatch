#!/usr/bin/env python3
"""
Satellite change detection — automated detection of new excavation.

WHAT IS REAL HERE AND WHAT IS NOT. The detection pipeline is real: spectral
index differencing, scene normalisation, thresholding, vectorisation, and
intersection against the sanctioned boundary. It is the same code that would
run against Sentinel-2 in production.

The IMAGERY is synthesised. There is no rasterio, no GDAL and no scene access
on this machine, so two-date index rasters are generated over each mine with
the pit smaller on the earlier date. That exercises the algorithm end to end
against a known answer, which is the only way to tell whether it works — but
nothing here has processed a real satellite scene, and no output of this script
should be described as though it had.

To point this at real data, replace `_synthetic_scene()` with a read of
Sentinel-2 L2A bands B04/B08 through rasterio and clip to the mine extent.
Everything downstream is unchanged.

WHY NO MODEL. Vegetation index differencing is arithmetic on reflectance. An
officer can be shown the two scenes, the threshold and the resulting polygon,
and can disagree with any of them. A segmentation network would score better on
a benchmark and could not be interrogated in a hearing, which is the wrong
trade for enforcement. See OPEN_SOURCE_DELIVERY_PLAN.md section 2.4 -- a
bid document held outside this repository; see DECISIONS.md D6.

    pip install numpy shapely
    python data/detect_change.py

Writes db/03_change_detection.sql, applied after the seed.
"""

import math
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

try:
    import numpy as np
    import shapely
    from shapely import wkt as shapely_wkt
    from shapely.geometry import box
    from shapely.ops import unary_union
    from shapely.affinity import scale as shp_scale
except ImportError:
    sys.exit("numpy and shapely are required:  pip install numpy shapely")

ROOT = Path(__file__).resolve().parent.parent
SEED_SQL = ROOT / "db" / "02_seed.sql"
OUT = ROOT / "db" / "03_change_detection.sql"

SEED = 20260807
rng = random.Random(SEED)
nprng = np.random.default_rng(SEED)

TODAY = date(2026, 8, 6)

# --------------------------------------------------------------------------
# Detection parameters. Stated here rather than buried, because every one of
# them is a defensible-or-not decision an operator is entitled to challenge.
# --------------------------------------------------------------------------

# Ground sample distance of the working raster. 10 m is not an arbitrary
# choice: Sentinel-2 bands B04 (red) and B08 (NIR) — the two NDVI is computed
# from — are natively 10 m. Working at 30 m threw away two thirds of the
# resolution the sensor actually provides, and a 30 m pixel cannot resolve a
# 20 m encroachment at all.
PIXEL_M = 10.0
NDVI_DROP_THRESHOLD = -0.25   # index fall that counts as vegetation removed
MIN_PATCH_HA = 0.5        # ignore anything smaller: speckle, not a pit
BUFFER_M = 400.0          # margin around the pit so the scene has context

MLAT = 110574.0


def mlon(lat):
    return 111320.0 * math.cos(math.radians(lat))


# --------------------------------------------------------------------------
# Reading the seeded geometry back out of the SQL
# --------------------------------------------------------------------------

INSERT_RE = re.compile(
    r"INSERT INTO (\w+\.\w+)\s*\(([^)]*?)\)\s*VALUES\s*\((.*?)\);",
    re.IGNORECASE | re.DOTALL)
GEOM_RE = re.compile(
    r"ST_SetSRID\(\s*ST_GeomFromText\('(.*?)'\)\s*,\s*\d+\s*\)",
    re.IGNORECASE | re.DOTALL)


def force2d(g):
    return shapely_wkt.loads(shapely_wkt.dumps(g, output_dimension=2)) if g.has_z else g


def load():
    sql = SEED_SQL.read_text(encoding="utf-8")
    pits, boundaries, mines = {}, {}, {}
    for m in INSERT_RE.finditer(sql):
        table = m.group(1).lower()
        if table not in ("spatial.working_pit", "spatial.mine_boundary",
                         "mine_master.mine"):
            continue
        cols = [c.strip() for c in m.group(2).split(",")]
        vals = m.group(3)
        head = [c.strip() for c in GEOM_RE.sub("GEOM", vals).split(",")]
        try:
            row_id = int(head[0])
        except ValueError:
            continue
        if table == "mine_master.mine":
            mines[row_id] = {
                "mine_code": head[cols.index("mine_code")].strip("'"),
                "status": head[cols.index("status")].strip("'"),
                "mine_type": head[cols.index("mine_type")].strip("'"),
            }
            continue
        g = GEOM_RE.search(vals)
        if not g:
            continue
        geom = force2d(shapely_wkt.loads(g.group(1)))
        mine_id = int(head[cols.index("mine_id")])
        if table == "spatial.working_pit":
            pits[mine_id] = geom
        else:
            if head[cols.index("is_current")].lower() == "true":
                boundaries[mine_id] = geom
    return mines, boundaries, pits


# --------------------------------------------------------------------------
# The synthetic scene. REPLACE THIS to use real imagery.
# --------------------------------------------------------------------------

def _synthetic_scene(pit_then, pit_now, bounds, lat0, seasonal_shift):
    """
    Two dates of a vegetation index over one mine.

    Bare ground reads low, vegetation reads high, and the whole of the later
    scene is offset by `seasonal_shift` because it was taken in a drier month.
    That offset is the confounder the pipeline has to survive: it is larger
    than the signal being looked for, so a naive difference flags everything.
    """
    x1, y1, x2, y2 = bounds
    dx = PIXEL_M / mlon(lat0)
    dy = PIXEL_M / MLAT
    nx = max(4, int((x2 - x1) / dx))
    ny = max(4, int((y2 - y1) / dy))

    xs = x1 + (np.arange(nx) + 0.5) * dx
    ys = y1 + (np.arange(ny) + 0.5) * dy
    gx, gy = np.meshgrid(xs, ys)

    def mask_of(poly):
        """Point-in-polygon per pixel centre, vectorised over the grid."""
        return shapely.contains_xy(poly, gx, gy)

    m_then, m_now = mask_of(pit_then), mask_of(pit_now)

    veg = 0.58 + nprng.normal(0, 0.05, (ny, nx))
    bare = 0.07 + nprng.normal(0, 0.03, (ny, nx))

    a = np.where(m_then, bare, veg)
    b = np.where(m_now, bare + nprng.normal(0, 0.01, (ny, nx)),
                 veg + seasonal_shift + nprng.normal(0, 0.05, (ny, nx)))
    # Bare ground barely moves with season; vegetation does. Applying the shift
    # to the pit as well would cancel it out and hide the problem.
    return a, b, xs, ys, dx, dy


# --------------------------------------------------------------------------
# The pipeline. This part is production code.
# --------------------------------------------------------------------------

def detect(idx_a, idx_b, xs, ys, dx, dy, lat0):
    """
    Difference two index rasters and return change polygons.

    The scene-wide median difference is removed first. Two scenes months apart
    differ everywhere — sun angle, soil moisture, phenology — and that offset
    is routinely bigger than the change being looked for. Subtracting the
    median normalises against the scene's own unchanged majority instead of
    against an absolute expectation, which is what makes a fixed threshold
    mean the same thing in March and in October.
    """
    delta = idx_b - idx_a
    scene_shift = float(np.median(delta))
    corrected = delta - scene_shift

    mask = corrected < NDVI_DROP_THRESHOLD
    if not mask.any():
        return None, scene_shift, 0

    # Vectorise. One box per changed pixel and union them: contiguous pixels
    # merge into single polygons, so the parts of the result ARE the connected
    # components without a separate labelling pass.
    #
    # At 10 m there are nine times as many pixels as at 30 m, and unioning them
    # individually is the slow way round. Merge each row's consecutive runs
    # into one rectangle first — a 200-pixel-wide change becomes one box rather
    # than 200, which is roughly an order of magnitude fewer geometries to
    # union for an identical result.
    ny, nx = mask.shape
    boxes = []
    for r in range(ny):
        row = mask[r]
        if not row.any():
            continue
        c = 0
        y0 = ys[r] - dy / 2
        y1 = y0 + dy
        while c < nx:
            if not row[c]:
                c += 1
                continue
            start = c
            while c < nx and row[c]:
                c += 1
            boxes.append(box(xs[start] - dx / 2, y0, xs[c - 1] + dx / 2, y1))
    merged = unary_union(boxes)

    parts = list(merged.geoms) if merged.geom_type == "MultiPolygon" else [merged]
    keep = []
    for p in parts:
        ha = _area_ha(p, lat0)
        if ha >= MIN_PATCH_HA:
            keep.append(p)
    if not keep:
        return None, scene_shift, int(mask.sum())
    return unary_union(keep), scene_shift, int(mask.sum())


def _area_ha(geom, lat0):
    return shp_scale(geom, xfact=mlon(lat0), yfact=MLAT,
                     origin=(0, 0)).area / 10000.0


def q(s):
    return "'" + str(s).replace("'", "''") + "'"


def main():
    mines, boundaries, pits = load()
    print(f"loaded {len(mines)} mines, {len(pits)} surveyed pits")

    out = []
    w = out.append
    w("-- =====================================================================")
    w("-- Change detection results.")
    w("--")
    w("-- Produced by data/detect_change.py from SYNTHETIC two-date index")
    w("-- rasters. The detection pipeline is real; the imagery is not. Nothing")
    w("-- here has processed a satellite scene.")
    w("-- =====================================================================")
    w("")
    w("SET client_min_messages TO WARNING;")
    w("")

    cid = 0
    notes = []
    for mine_id, pit_now in sorted(pits.items()):
        bnd = boundaries.get(mine_id)
        if bnd is None:
            continue
        lat0 = pit_now.centroid.y

        # The earlier scene: the same pit, smaller. A real pipeline gets this
        # from the archive rather than by construction.
        pit_then = shp_scale(pit_now, xfact=0.78, yfact=0.78,
                             origin=pit_now.centroid)

        pad_x = BUFFER_M / mlon(lat0)
        pad_y = BUFFER_M / MLAT
        x1, y1, x2, y2 = pit_now.bounds
        bounds = (x1 - pad_x, y1 - pad_y, x2 + pad_x, y2 + pad_y)

        seasonal = rng.uniform(-0.18, -0.06)
        a, b, xs, ys, dx, dy = _synthetic_scene(
            pit_then, pit_now, bounds, lat0, seasonal)

        change, scene_shift, px = detect(a, b, xs, ys, dx, dy, lat0)
        if change is None:
            continue

        change_ha = _area_ha(change, lat0)
        outside = change.difference(bnd)
        outside_ha = _area_ha(outside, lat0) if not outside.is_empty else 0.0

        to_d = TODAY - timedelta(days=rng.randint(5, 40))
        from_d = to_d - timedelta(days=rng.choice([180, 270, 365]))

        cid += 1
        w(f"INSERT INTO spatial.change_detection "
          f"(id, mine_id, geom, from_date, to_date, sensor, index_used, "
          f"threshold, scene_shift, changed_pixels, change_ha, outside_boundary_ha) "
          f"VALUES ({cid}, {mine_id}, "
          f"ST_SetSRID(ST_GeomFromText({q(change.wkt)}), 4326), "
          f"{q(from_d)}, {q(to_d)}, {q('Sentinel-2 L2A (synthetic)')}, "
          f"{q('NDVI')}, {NDVI_DROP_THRESHOLD}, {round(scene_shift, 4)}, "
          f"{px}, {round(change_ha, 3)}, {round(outside_ha, 3)});")
        notes.append((mine_id, mines.get(mine_id, {}).get("mine_code", "?"),
                      round(change_ha, 2), round(outside_ha, 2),
                      round(scene_shift, 3)))

    w(f"SELECT setval('spatial.change_detection_id_seq', {max(cid, 1)});")
    w("")
    w("-- Detections with new ground broken OUTSIDE the sanctioned boundary:")
    for mid, code, ch, out_ha, shift in sorted(notes, key=lambda x: -x[3]):
        if out_ha > 0.01:
            w(f"--   {mid:>4}  {code:<18} {ch:>8} ha changed, {out_ha:>8} ha outside")

    OUT.write_text("\n".join(out) + "\n", encoding="utf-8")

    with_outside = [n for n in notes if n[3] > 0.01]
    print(f"wrote {OUT}")
    print(f"  detections           : {cid}")
    print(f"  with change outside  : {len(with_outside)}")
    print(f"  total changed area   : {sum(n[2] for n in notes):.1f} ha")
    print(f"  scene shift range    : {min(n[4] for n in notes):.3f} .. "
          f"{max(n[4] for n in notes):.3f} (removed before thresholding)")
    print()
    for mid, code, ch, out_ha, shift in sorted(with_outside, key=lambda x: -x[3])[:8]:
        print(f"      {code:<18} {ch:>8} ha new bare ground, {out_ha:>8} ha beyond boundary")


if __name__ == "__main__":
    main()
