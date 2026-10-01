"""
Real Sentinel-2 imagery, fetched from the open catalogue.

WHY THIS EXISTS. Every change detection in this project has run the real
pipeline over SYNTHETIC pixels. The NDVI differencing, the scene-wide
normalisation, the thresholding and the vectorisation were all genuine; the
imagery they consumed was generated. That was a deliberate compromise while
the target was Cloudflare Pages, which cannot run a raster pipeline at all.
On a live server there is no such constraint, so there is no longer a reason
to look at invented pixels.

WHAT THIS TALKS TO. Earth Search (Element 84), the free public STAC API over
the Sentinel-2 L2A archive on AWS Open Data. No key, no account, no cost. The
assets are Cloud-Optimised GeoTIFFs, so a mine-sized window is a range request
against a file rather than a download of a 100 km tile -- a few hundred
kilobytes and a couple of seconds instead of a gigabyte.

Bands are `red` (B04) and `nir` (B08), both natively 10 m. That is the
finest resolution Sentinel-2 offers and it is why the change polygons are
worth vectorising at all: at 20 m the smallest honest patch would be four
times larger.

WHAT IT DELIBERATELY DOES NOT DO. It does not mosaic across tiles. A scene
pair is chosen from a single MGRS tile so that both dates are the same
geometry and the difference is a difference in the ground rather than in the
projection. An AOI straddling a tile boundary gets the tile with the most
coverage and a stated caveat, because a silent mosaic seam looks exactly like
a change front.
"""

import os
import statistics

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("AWS_NO_SIGN_REQUEST", "YES")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "3")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "1")

STAC_URL = "https://earth-search.aws.element84.com/v1"
COLLECTION = "sentinel-2-l2a"

# Above this the scene is not worth differencing: cloud and its shadow both
# read as an NDVI collapse, which is the same signature as new bare ground.
MAX_CLOUD_PCT = 10.0

# How far NDVI has to fall, after the scene-wide shift is removed, before a
# pixel counts as changed.
#
# WHERE THIS NUMBER COMES FROM. `data/calibrate.py` measures it on real
# scenes, using the only control that needs no labelling: ground in the SAME
# scene that carries no mapped mine outline, through the identical dates,
# normalisation and threshold. It reports, per threshold, how much more often
# a pixel trips on a mapped working than off one. Run it before changing this,
# and record what it said.
#
# WHAT IT ACTUALLY SAID, measured 2026-09-29 over a 2022/23 -> 2025/26 dry
# season pair, five AOIs, of which only Talcher and Joda had a control worth
# trusting (see calibrate.py for why the other three were set aside):
#
#       threshold   worst separation   worst off-working density
#          -0.20          1.2x                  2.67%
#          -0.25          1.7x                  1.49%
#          -0.30          1.8x                  1.06%
#          -0.35          1.2x                  0.85%
#
# Separation peaks across -0.20 to -0.30 and falls away either side, and
# -0.25 sits inside that band. That is the basis for the number, and it is a
# very different statement from "it is what the code does".
#
# IT IS ALSO NOT A FLATTERING RESULT, which is the point of having measured
# it. 1.7x to 2.4x is weak discrimination -- roughly 3% of mapped workings
# trip the threshold against 1.2-1.5% of everything else. The synthetic
# validation in detect_change.py recovers planted pits almost perfectly and
# says nothing about this, because synthetic pixels contain no cropping, no
# harvest, no haul roads and no monsoon. Treat a single detection as a reason
# to look, never as a finding on its own.
#
# The control is biased one way and the bias is worth stating: OSM outlines
# are not a complete inventory, so genuinely worked ground that nobody mapped
# lands in the control. The separation above is therefore a FLOOR.
DEFAULT_THRESHOLD = -0.25


class ImageryUnavailable(RuntimeError):
    """No usable scene pair. Callers fall back rather than fabricate."""


def _client():
    try:
        from pystac_client import Client
    except ImportError as e:                      # pragma: no cover
        raise ImageryUnavailable(
            "pystac-client is not installed - pip install pystac-client rasterio"
        ) from e
    return Client.open(STAC_URL)


def search_pair(bbox, early_window, late_window, max_cloud=MAX_CLOUD_PCT):
    """
    One scene from each window, both from the same MGRS tile.

    Returns (early_item, late_item, aoi_fraction). Same tile matters more than
    the lowest cloud figure: two scenes from adjacent tiles are resampled onto different
    grids, and the resulting difference image carries a seam that a change
    detector will happily vectorise into a straight-edged "excavation".
    """
    cat = _client()

    def hits(window):
        return list(cat.search(
            collections=[COLLECTION], bbox=list(bbox), datetime=window,
            query={"eo:cloud_cover": {"lt": max_cloud}}, max_items=40,
        ).items())

    early, late = hits(early_window), hits(late_window)
    if not early or not late:
        raise ImageryUnavailable(
            f"no scene under {max_cloud}% cloud in "
            f"{'the early' if not early else 'the late'} window")

    def tile(item):
        p = item.properties
        return (p.get("grid:code")
                or f"{p.get('mgrs:utm_zone')}{p.get('mgrs:latitude_band')}"
                   f"{p.get('mgrs:grid_square')}")

    shared = {tile(i) for i in early} & {tile(i) for i in late}
    if not shared:
        raise ImageryUnavailable("no MGRS tile covered in both windows")

    # Choose the tile that covers the most of the AOI, not the one with the
    # least cloud. A tile clipping the corner of the area of interest can be
    # perfectly clear and still leave 97% of it unobserved -- and an area in
    # hectares computed over 2% of the ground is not a partial answer, it is a
    # wrong one. Cloud breaks the tie once coverage is settled.
    ax1, ay1, ax2, ay2 = bbox
    aoi = max((ax2 - ax1) * (ay2 - ay1), 1e-12)

    def overlap(item):
        bx1, by1, bx2, by2 = item.bbox
        w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
        h = max(0.0, min(ay2, by2) - max(ay1, by1))
        return (w * h) / aoi

    best = None
    for t in shared:
        e = min((i for i in early if tile(i) == t),
                key=lambda i: i.properties.get("eo:cloud_cover", 100))
        l = min((i for i in late if tile(i) == t),
                key=lambda i: i.properties.get("eo:cloud_cover", 100))
        cov = min(overlap(e), overlap(l))
        cloud = (e.properties.get("eo:cloud_cover", 100)
                 + l.properties.get("eo:cloud_cover", 100))
        key = (-round(cov, 3), cloud)
        if best is None or key < best[0]:
            best = (key, e, l, cov)
    _k, e, l, cov = best
    return e, l, cov


def read_ndvi(item, bbox):
    """
    NDVI over `bbox` from one scene, at the native 10 m grid.

    Returns (ndvi, transform, crs, shape). Reflectance is read as raw DN and
    the ratio cancels the scale factor, so no radiometric conversion is needed
    for a vegetation index -- and doing one badly would be worse than not
    doing it.
    """
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds

    bands = {}
    transform = crs = None
    for name in ("red", "nir"):
        asset = item.assets.get(name)
        if asset is None:
            raise ImageryUnavailable(f"scene {item.id} has no {name} band")
        with rasterio.open(asset.href) as src:
            wb = transform_bounds("EPSG:4326", src.crs, *bbox)
            win = from_bounds(*wb, transform=src.transform)
            arr = src.read(1, window=win, boundless=True, fill_value=0)
            bands[name] = arr.astype("float32")
            if transform is None:
                transform = src.window_transform(win)
                crs = src.crs

    red, nir = bands["red"], bands["nir"]
    if red.size == 0 or red.shape != nir.shape:
        raise ImageryUnavailable(
            f"scene {item.id}: red {red.shape} and nir {nir.shape} do not align")

    denom = nir + red
    ndvi = np.where(denom > 0, (nir - red) / np.maximum(denom, 1e-6), 0.0)
    # A zero in both bands is nodata, not bare ground. Left as 0.0 it would
    # sit in the middle of the NDVI range and drag the scene median with it.
    ndvi = np.where(denom > 0, ndvi, float("nan"))
    return ndvi, transform, crs, ndvi.shape


def ndvi_difference(bbox, early_window, late_window, max_cloud=MAX_CLOUD_PCT):
    """
    Corrected NDVI difference between two real dates over one AOI.

    The scene-wide median shift is removed before anything is thresholded.
    Between a wet-season and a dry-season pass the whole landscape browns off
    together, and without that correction every field in the AOI is a
    detection. This is the same correction the synthetic pipeline applies, for
    the same reason -- only here the seasonal signal is real.
    """
    import numpy as np

    early, late, cov = search_pair(bbox, early_window, late_window, max_cloud)

    # Only ask for the ground the tile actually holds. Reading the full AOI
    # and letting the rest come back as nodata reports an area over pixels
    # that were never observed.
    bx1, by1, bx2, by2 = early.bbox
    ax1, ay1, ax2, ay2 = bbox
    clipped = (max(ax1, bx1), max(ay1, by1), min(ax2, bx2), min(ay2, by2))
    if clipped[0] >= clipped[2] or clipped[1] >= clipped[3]:
        raise ImageryUnavailable("chosen tile does not overlap the AOI")

    a, transform, crs, _ = read_ndvi(early, clipped)
    b, _t, _c, _s = read_ndvi(late, clipped)

    if a.shape != b.shape:
        # Same tile should guarantee the same grid; if it has not, say so
        # rather than resampling one onto the other behind the scenes.
        raise ImageryUnavailable(
            f"grids differ between dates: {a.shape} vs {b.shape}")

    delta = b - a
    finite = delta[np.isfinite(delta)]
    if finite.size == 0:
        raise ImageryUnavailable("no valid pixels in the overlap")
    shift = float(np.median(finite))
    corrected = np.where(np.isfinite(delta), delta - shift, np.nan)

    return {
        "corrected": corrected,
        "transform": transform,
        "crs": crs,
        "scene_shift": shift,
        "early": {
            "id": early.id, "datetime": str(early.datetime)[:10],
            "cloud_pct": round(float(early.properties.get("eo:cloud_cover", 0)), 3),
            "platform": early.properties.get("platform"),
        },
        "late": {
            "id": late.id, "datetime": str(late.datetime)[:10],
            "cloud_pct": round(float(late.properties.get("eo:cloud_cover", 0)), 3),
            "platform": late.properties.get("platform"),
        },
        "pixel_m": 10.0,
        "valid_px": int(finite.size),
        "total_px": int(delta.size),
        # What was actually looked at, as a fraction of what was asked for.
        # Reported rather than hidden: a caller comparing two AOIs needs to
        # know if one of them was only half observed.
        "aoi_bbox": list(bbox),
        "observed_bbox": list(clipped),
        "aoi_fraction": round(cov, 3),
    }


def summarise(diff, threshold=DEFAULT_THRESHOLD):
    """Counts only — vectorisation belongs to the detector, not the fetcher."""
    import numpy as np
    c = diff["corrected"]
    mask = np.isfinite(c) & (c < threshold)
    n = int(mask.sum())
    px_ha = (diff["pixel_m"] ** 2) / 10000.0
    return {
        "changed_px": n,
        "changed_ha": round(n * px_ha, 3),
        "threshold": threshold,
        "scene_shift": round(diff["scene_shift"], 4),
        "coverage_pct": round(100.0 * diff["valid_px"] / max(diff["total_px"], 1), 1),
    }
