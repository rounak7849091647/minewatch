"""
Copernicus DEM, and what it says about the flat-floor assumption.

WHY THIS EXISTS. `api/volumetry.py` computes a pit's void between the surveyed
floor and a horizontal plane at the single `surface_rl_m` the survey records,
and says so in its own output:

    "Reference surface is a plane at the recorded surface RL, not a
     pre-mining DEM. On rolling ground that is itself an approximation."

That caveat is honest but useless to a recipient, because it does not say how
large the approximation is. This module measures it. Copernicus DEM GLO-30 is
free, key-less AWS Open Data, and over the real mining districts it shows
Joda-Barbil carrying 517 m of relief across a single area of interest. A
single elevation for a whole pit there is not a small simplification.

WHAT IT DOES NOT DO, AND WHY.

It does not substitute DEM terrain into the volume calculation for the 140
seeded mines. Those are synthetic polygons at invented positions, and their
floor levels were generated from an invented surface RL. Dropping real terrain
underneath an imaginary hole would produce a number that is neither -- and
could easily come out negative. The same separation the imagery keeps.

Instead the DEM is used to derive an honest uncertainty band: how much does
real terrain in real mining country vary across a pit-sized footprint, and
what does that do to a volume computed from one elevation? That figure belongs
in the notice, because it is what an operator's surveyor will raise first.

THE OTHER THING TO KNOW. Copernicus DEM is derived from TanDEM-X acquired
between 2011 and 2015. It is not a pre-mining surface for anything worked
before then -- over an old pit the DEM already contains the hole. Any future
use of it as a reference surface has to handle that; measuring relief in the
ground *around* a pit, which is what this does, does not.
"""

import os

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "3")

STAC_URL = "https://earth-search.aws.element84.com/v1"
COLLECTION = "cop-dem-glo-30"

# TanDEM-X acquisition window behind GLO-30. Stated wherever the DEM is used.
DEM_EPOCH = "2011-2015"


class DemUnavailable(RuntimeError):
    """No tile. Callers state the absence rather than assume flat ground."""


def _https(href: str) -> str:
    """
    s3://bucket/key -> https://bucket.s3.amazonaws.com/key

    The Copernicus DEM buckets are public AWS Open Data, so nothing here is
    authenticated. rasterio simply cannot open the s3:// scheme without boto3
    configured, and the STAC catalogue publishes only that form.
    """
    if href.startswith("s3://"):
        bucket, _, key = href[5:].partition("/")
        return f"https://{bucket}.s3.amazonaws.com/{key}"
    return href


def elevation(bbox):
    """
    Elevation over `bbox`, mosaicked across tiles if it straddles them.

    GLO-30 is tiled one degree square, so any area of interest near a whole
    degree spans two. Reading only the first tile silently returns a strip --
    the same failure the imagery fetcher hit, where a confident area was
    computed over 2% of the ground.
    """
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds
    from pystac_client import Client

    items = list(Client.open(STAC_URL).search(
        collections=[COLLECTION], bbox=list(bbox), max_items=8).items())
    if not items:
        raise DemUnavailable(f"no {COLLECTION} tile covering {bbox}")

    pieces = []
    px_m = None
    for it in items:
        asset = it.assets.get("data")
        if asset is None:
            continue
        try:
            with rasterio.open(_https(asset.href)) as src:
                wb = transform_bounds("EPSG:4326", src.crs, *bbox)
                win = from_bounds(*wb, transform=src.transform)
                arr = src.read(1, window=win, boundless=True,
                               fill_value=float("nan")).astype("float32")
                if px_m is None:
                    px_m = abs(src.res[0]) * 111320.0
        except Exception:
            continue
        if arr.size:
            pieces.append(arr)
    if not pieces:
        raise DemUnavailable("no readable tile")

    # Same window in the same CRS for every tile, so the pieces align and a
    # nan-aware max recombines them: each tile contributes where it has data.
    h = max(p.shape[0] for p in pieces)
    w = max(p.shape[1] for p in pieces)
    stack = []
    for p in pieces:
        if p.shape != (h, w):
            pad = np.full((h, w), np.nan, dtype="float32")
            pad[:p.shape[0], :p.shape[1]] = p
            p = pad
        # GLO-30 uses a large negative for sea/void; treat it as absent.
        p = np.where(p > -400, p, np.nan)
        stack.append(p)
    import numpy as _np
    with _np.errstate(all="ignore"):
        dem = _np.nanmax(_np.stack(stack, axis=0), axis=0)
    return dem, px_m


def footprint_relief(bbox, footprint_m=1000.0):
    """
    How much real terrain rises and falls across one pit-sized footprint.

    This is the quantity the flat-plane datum ignores. Windows of
    `footprint_m` are tiled across the area and the relief within each is
    recorded; the distribution of those is what bounds the error in a volume
    computed from a single elevation.
    """
    import numpy as np
    dem, px_m = elevation(bbox)
    step = max(1, int(round(footprint_m / max(px_m, 1e-6))))
    reliefs, sds = [], []
    H, W = dem.shape
    for r in range(0, H - step + 1, step):
        for c in range(0, W - step + 1, step):
            w = dem[r:r + step, c:c + step]
            v = w[np.isfinite(w)]
            if v.size < step * step * 0.6:
                continue
            reliefs.append(float(v.max() - v.min()))
            sds.append(float(v.std()))
    if not reliefs:
        raise DemUnavailable("no complete footprint window in this area")
    a = np.array(reliefs)
    return {
        "footprint_m": footprint_m,
        "pixel_m": round(px_m, 1),
        "windows": int(a.size),
        "relief_median_m": round(float(np.median(a)), 1),
        "relief_p90_m": round(float(np.percentile(a, 90)), 1),
        "relief_max_m": round(float(a.max()), 1),
        "sd_median_m": round(float(np.median(sds)), 2),
        "dem_epoch": DEM_EPOCH,
    }
