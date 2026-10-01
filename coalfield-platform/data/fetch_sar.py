"""
Sentinel-1 radar, for the four months a year optical imagery cannot see.

WHY THIS EXISTS. Measured over Talcher for June-September 2025: ten Sentinel-1
passes, and zero Sentinel-2 scenes under 10% cloud. The optical detector is
blind for the entire Indian monsoon, which is precisely the season when
extraction is least observed. Radar does not care about cloud.

WHICH PRODUCT, AND WHY IT MATTERS. Not raw GRD. Earth Search publishes GRD as
`s3://` on a requester-pays bucket, and the measurement rasters are in slant
range with no CRS at all -- rasterio opens one and reports `CRS is invalid:
None`, because the pixels are not on the ground yet. Turning GRD into
something comparable between two dates means orbit correction, calibration,
terrain correction and geocoding, which is ESA SNAP's job and not a thing to
approximate.

Microsoft's Planetary Computer publishes `sentinel-1-rtc`: Radiometrically
Terrain Corrected gamma-nought, already geocoded to UTM at 10 m. Assets need a
signature, which `planetary_computer.sign_inplace` obtains anonymously. That
is the difference between a contained change and a month of work.

THE TWO THINGS SAR WILL PUNISH YOU FOR.

1. Geometry. Backscatter depends on incidence angle, so two passes from
   different relative orbits differ for reasons that have nothing to do with
   the ground. Scenes are matched on relative orbit AND orbit direction before
   anything is differenced -- the radar equivalent of not mosaicking across
   MGRS tiles.

2. Direction of change is not fixed. Clearing vegetation for a smooth pit
   floor LOWERS backscatter, because a flat surface reflects the pulse away.
   Clearing it for rubble and benches RAISES it, because rough ground scatters
   back. An excavation can therefore move the signal either way, and a
   detector that only looks for a drop -- the optical NDVI assumption -- will
   miss half of them. Magnitude is thresholded, and the direction is reported
   separately rather than assumed.
"""

import os

os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "3")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "2")

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "sentinel-1-rtc"

# Speckle is multiplicative noise inherent to coherent imaging: a uniform field
# looks grainy in every SAR image ever taken. Averaging over a window trades
# resolution for radiometric stability, and without it a per-pixel threshold
# fires on noise everywhere. 5 x 5 at 10 m is a 50 m effective footprint, which
# is still far finer than anything being looked for.
SPECKLE_WIN = 5

# Change threshold in decibels on the speckle-filtered log-ratio. 3 dB is a
# doubling of backscattered power - large enough that speckle residual and
# soil-moisture drift do not reach it, small enough to catch a bench being cut.
CHANGE_DB = 3.0


# Passes stacked per epoch. Speckle falls as 1/sqrt(n) and transient wetting
# is voted out; beyond about four the gain is small and the download is not.
STACK = 4


class SarUnavailable(RuntimeError):
    """No usable pair on matching geometry. Callers fall back, never fabricate."""


def _client():
    try:
        from pystac_client import Client
        import planetary_computer as pc
    except ImportError as e:                                # pragma: no cover
        raise SarUnavailable(
            "pip install pystac-client planetary-computer rasterio") from e
    return Client.open(STAC_URL, modifier=pc.sign_inplace)


def search_pair(bbox, early_window, late_window):
    """
    One scene from each window, on the same relative orbit and direction.

    Returns (early_items, late_items, relative_orbit) — every pass on that
    geometry, because the caller stacks several per epoch rather than trusting
    one. Matching geometry is not a nicety:
    the same field imaged from a different incidence angle returns a different
    backscatter, and differencing across orbits produces a change image full of
    terrain rather than change.
    """
    cat = _client()

    def hits(window):
        return list(cat.search(collections=[COLLECTION], bbox=list(bbox),
                               datetime=window, max_items=60).items())

    early, late = hits(early_window), hits(late_window)
    if not early or not late:
        which = "early" if not early else "late"
        raise SarUnavailable(f"no Sentinel-1 RTC scene in the {which} window")

    def geom(i):
        p = i.properties
        return (p.get("sat:relative_orbit"), p.get("sat:orbit_state"))

    shared = {geom(i) for i in early} & {geom(i) for i in late}
    shared.discard((None, None))
    if not shared:
        raise SarUnavailable(
            "no relative orbit covered in both windows - differencing across "
            "orbits would measure incidence angle, not ground")

    best = max(shared, key=lambda g: sum(1 for i in early + late if geom(i) == g))
    e_all = sorted((i for i in early if geom(i) == best), key=lambda i: i.datetime)
    l_all = sorted((i for i in late if geom(i) == best), key=lambda i: i.datetime)
    return e_all, l_all, best


def _boxcar(a, win):
    """Mean filter that ignores NaN, via cumulative sums. No SciPy needed."""
    import numpy as np
    m = np.isfinite(a)
    x = np.where(m, a, 0.0).astype("float64")
    w = m.astype("float64")

    def blur(v):
        c = np.cumsum(np.cumsum(v, axis=0), axis=1)
        c = np.pad(c, ((1, 0), (1, 0)))
        r = win // 2
        H, W = v.shape
        i0 = np.clip(np.arange(H) - r, 0, H)
        i1 = np.clip(np.arange(H) + r + 1, 0, H)
        j0 = np.clip(np.arange(W) - r, 0, W)
        j1 = np.clip(np.arange(W) + r + 1, 0, W)
        return (c[np.ix_(i1, j1)] - c[np.ix_(i0, j1)]
                - c[np.ix_(i1, j0)] + c[np.ix_(i0, j0)])

    s, n = blur(x), blur(w)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(n > 0, s / n, np.nan)
    return out.astype("float32")


def read_db(item, bbox, pol="vv"):
    """
    Terrain-corrected gamma0 over `bbox`, in decibels.

    RTC is delivered as linear power. Decibels are used for differencing
    because backscatter ratios are multiplicative — a difference of logs is
    the ratio, which is the quantity that behaves consistently across a scene.
    """
    import numpy as np
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds

    asset = item.assets.get(pol)
    if asset is None:
        raise SarUnavailable(f"{item.id} has no {pol.upper()} polarisation")
    with rasterio.open(asset.href) as src:
        wb = transform_bounds("EPSG:4326", src.crs, *bbox)
        win = from_bounds(*wb, transform=src.transform)
        arr = src.read(1, window=win, boundless=True, fill_value=0).astype("float32")
        transform = src.window_transform(win)
        crs = src.crs
    # Zero and negative power is nodata or a numerical floor, not a real
    # measurement; log of it would be -inf and would poison every statistic.
    arr = np.where(arr > 1e-6, arr, np.nan)
    return 10.0 * np.log10(arr), transform, crs


def _epoch_median(items, bbox, pol):
    """Per-pixel median across several passes of one epoch, in decibels."""
    import numpy as np
    stack, transform, crs = [], None, None
    for it in items:
        try:
            db, t, c = read_db(it, bbox, pol)
        except Exception:            # one bad pass must not lose the epoch
            continue
        if transform is None:
            transform, crs = t, c
        elif db.shape != stack[0].shape:
            continue
        stack.append(db)
    if not stack:
        raise SarUnavailable("no readable scene in this epoch")
    with np.errstate(invalid="ignore"):
        med = np.nanmedian(np.stack(stack, axis=0), axis=0)
    return med.astype("float32"), transform, crs


def change(bbox, early_window, late_window, pol="vv",
           threshold_db=CHANGE_DB, require_both_pols=True):
    """
    Speckle-filtered, scene-normalised log-ratio between two radar dates.

    The scene-wide median is removed exactly as it is for NDVI, and for a
    sharper reason: SAR backscatter moves with soil moisture, so a dry-season
    pass and a wet-season pass differ across the whole landscape. Subtracting
    the scene median normalises against the unchanged majority instead of
    against an absolute expectation.
    """
    import numpy as np

    early_all, late_all, orbit = search_pair(bbox, early_window, late_window)

    # Match on day-of-year, not on nearest date. The first attempt took the
    # last scene of the early window and the first of the late one, which
    # minimised the gap in time and maximised it in SEASON: end-of-monsoon
    # against pre-monsoon. Backscatter tracks soil moisture, so that pair
    # reported 3,002 ha of "change" over Talcher where the optical detector
    # found 388 ha in five years. Almost all of it was wet fields drying out.
    def doy(i):
        return i.datetime.timetuple().tm_yday

    ref = doy(late_all[len(late_all) // 2])

    def season_sort(items):
        return sorted(items, key=lambda i: min(abs(doy(i) - ref),
                                               365 - abs(doy(i) - ref)))

    early_sel = season_sort(early_all)[:STACK]
    late_sel = season_sort(late_all)[:STACK]

    # Stack several passes per epoch and take the per-pixel median. Speckle is
    # random between passes and a transient wetting is not repeated, so both
    # average out; an excavation is present in every pass and survives. One
    # scene per epoch cannot distinguish "changed" from "was raining".
    a, transform, crs = _epoch_median(early_sel, bbox, pol)
    b, _t, _c = _epoch_median(late_sel, bbox, pol)
    if a.shape != b.shape:
        raise SarUnavailable(f"grids differ between epochs: {a.shape} vs {b.shape}")

    early, late = early_sel[0], late_sel[0]
    a, b = _boxcar(a, SPECKLE_WIN), _boxcar(b, SPECKLE_WIN)
    delta = b - a
    finite = delta[np.isfinite(delta)]
    if finite.size == 0:
        raise SarUnavailable("no valid pixels in the overlap")
    shift = float(np.median(finite))
    corrected = delta - shift

    # Both directions. A pit floor cut smooth reflects the pulse away and the
    # backscatter falls; the same pit worked in rough benches scatters back and
    # it rises. Reporting only one would silently discard half the excavations.
    brighter = np.isfinite(corrected) & (corrected > threshold_db)
    darker = np.isfinite(corrected) & (corrected < -threshold_db)

    # Dual-polarisation agreement. VV and VH respond to different things: VV is
    # the more moisture-sensitive, VH the more sensitive to vegetation
    # structure. A genuine change of surface moves both; a field that merely
    # got wet moves VV far more than VH. Requiring the same sign in both is the
    # cheapest large reduction in false positives available here, at the cost
    # of one more read per epoch.
    cross_checked = False
    if require_both_pols and pol.lower() == "vv":
        try:
            a2, _t2, _c2 = _epoch_median(early_sel, bbox, "vh")
            b2, _t3, _c3 = _epoch_median(late_sel, bbox, "vh")
            if a2.shape == a.shape:
                d2 = _boxcar(b2, SPECKLE_WIN) - _boxcar(a2, SPECKLE_WIN)
                f2 = d2[np.isfinite(d2)]
                if f2.size:
                    c2 = d2 - float(np.median(f2))
                    # VH is the quieter channel; holding it to the same
                    # threshold would reject nearly everything, so it only has
                    # to agree on direction with meaningful magnitude.
                    half = threshold_db / 2.0
                    brighter &= np.isfinite(c2) & (c2 > half)
                    darker &= np.isfinite(c2) & (c2 < -half)
                    cross_checked = True
        except SarUnavailable:
            pass                     # single-pol answer, reported as such

    px_ha = (10.0 ** 2) / 10000.0
    return {
        "corrected": corrected,
        "brighter": brighter,
        "darker": darker,
        "transform": transform,
        "crs": crs,
        "polarisation": pol.upper(),
        "cross_checked_vh": cross_checked,
        "relative_orbit": orbit[0],
        "orbit_state": orbit[1],
        "threshold_db": threshold_db,
        "speckle_window": SPECKLE_WIN,
        "scene_shift_db": round(shift, 4),
        "early": {"id": early.id, "datetime": str(early.datetime)[:10],
                  "scenes": [str(i.datetime)[:10] for i in early_sel]},
        "late": {"id": late.id, "datetime": str(late.datetime)[:10],
                 "scenes": [str(i.datetime)[:10] for i in late_sel]},
        "stacked": len(early_sel) + len(late_sel),
        "brighter_ha": round(int(brighter.sum()) * px_ha, 2),
        "darker_ha": round(int(darker.sum()) * px_ha, 2),
        "changed_ha": round(int((brighter | darker).sum()) * px_ha, 2),
        "valid_px": int(finite.size),
        "total_px": int(delta.size),
        "pixel_m": 10.0,
    }
