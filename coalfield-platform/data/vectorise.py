"""
Turning a changed-pixel mask into polygons, once.

WHY THIS IS ITS OWN FILE. `detect_real.py` vectorises NDVI change over named
areas; `detect_leases.py` vectorises the same mask against a lease boundary.
Two copies of this would be two detectors, and the moment one grew a different
speckle floor the platform would answer the same question two ways. That has
already happened here once, with grade bands (DECISIONS.md D5), and the fix
was one implementation both paths call.

THE TWO DECISIONS THAT MATTER, both inherited from detect_change.py:

- **Run-length, not per-pixel.** One box per horizontal run of changed pixels.
  At 10 m a square kilometre is ten thousand pixels; unioning them singly is
  minutes of work for an identical answer.
- **A half-hectare floor.** Below 0.5 ha at 10 m is fifty pixels, which is as
  easily a misregistration edge or a harvested field as a pit. Dropped patches
  are counted, not silently discarded, so a caller can see how much of the raw
  signal the floor removed.
"""

import math

MIN_PATCH_HA = 0.5
MLAT = 110574.0


# RFC 7946 §11.2's guidance, and the right number for this sensor: the sixth
# decimal place of a degree is about 11 cm, and these polygons are traced from
# 10 m pixels. Shapely hands back full float repr -- 14 decimal places, sub-
# nanometre -- which made data/real_change.json 29 MB, roughly 16 MB of which
# was digits describing precision the imagery does not have.
COORD_PRECISION = 6


def round_coords(obj, ndigits=COORD_PRECISION):
    """Round every coordinate in a GeoJSON geometry, in place-safe fashion."""
    if isinstance(obj, dict):
        return {k: (round_coords(v, ndigits) if k == "coordinates" else v)
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        if obj and isinstance(obj[0], (int, float)):
            return [round(float(v), ndigits) for v in obj]
        return [round_coords(v, ndigits) for v in obj]
    return obj


def area_ha(geom):
    """Planar area in hectares via a local scaling. Good enough at pit size."""
    lat = geom.centroid.y
    kx = 111320.0 * math.cos(math.radians(lat))
    return abs(geom.area) * kx * MLAT / 10000.0


def mask_to_polygons(mask, transform, crs, min_patch_ha=MIN_PATCH_HA):
    """
    (geometry in EPSG:4326 or None, kept patch areas, dropped patch areas).

    `mask` is a boolean array in the raster's own CRS; `transform` and `crs`
    are that raster's. The result is lon/lat because every consumer -- the
    boundary intersection, the portal, the notice -- works there.
    """
    from shapely.geometry import box
    from shapely.ops import unary_union, transform as shp_transform
    from rasterio.transform import xy
    import pyproj

    boxes = []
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
            x0, y0 = xy(transform, r, c0, offset="ul")
            x1, y1 = xy(transform, r + 1, c, offset="ul")
            boxes.append(box(min(x0, x1), min(y0, y1),
                             max(x0, x1), max(y0, y1)))

    if not boxes:
        return None, [], []

    merged = unary_union(boxes)
    to_ll = pyproj.Transformer.from_crs(crs, "EPSG:4326",
                                        always_xy=True).transform
    merged_ll = shp_transform(to_ll, merged)

    parts = ([merged_ll] if merged_ll.geom_type == "Polygon"
             else list(merged_ll.geoms))
    keep, kept_ha, dropped_ha = [], [], []
    for p in parts:
        ha = round(area_ha(p), 3)
        if ha >= min_patch_ha:
            keep.append(p)
            kept_ha.append(ha)
        else:
            dropped_ha.append(ha)

    return (unary_union(keep) if keep else None), kept_ha, dropped_ha
