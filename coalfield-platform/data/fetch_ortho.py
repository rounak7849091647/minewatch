"""
Find and prepare drone orthophotos for the map.

WHY THIS EXISTS
---------------
Free basemaps run out of real pixels. Measured over the Indian coalfields, Esri
World Imagery stops at zoom 18 -- about 0.6 m per pixel -- and all 196 Esri
Wayback releases stop at the same place. Past that the picture is enlargement,
not detail. No tile service, no provider key and no clever renderer changes
that, because the pixels were never flown.

A drone orthophoto is flown at 2-10 cm. That is six to thirty times finer than
anything free, and finer than Google. It is the only honest route to a sharper
map, and it arrives as a file rather than a URL, which is what this script is
for.

WHAT IT DOES
------------
  --search    ask OpenAerialMap what openly-licensed imagery covers an area,
              then ask OpenStreetMap whether any of it is actually over mining
              ground, and rank accordingly. A 2 cm survey of a plantation is
              useless here; a 10 cm survey of a quarry is not.

  --fetch     download one scene, measure what it really is, reproject to Web
              Mercator, write a Cloud-Optimized GeoTIFF, and record it in the
              manifest the map reads.

THREE THINGS IT REFUSES TO DO
-----------------------------
1. Trust the claimed resolution. `gsd` in the OAM record is what the uploader
   typed. The resolution this platform reports is measured from the file's own
   transform, because a claimed resolution that does not match the pixels is
   exactly the sort of quiet error that ends up in a notice.

2. Upscale anything. No super-resolution, no sharpening. On a map where
   somebody measures a pit edge that becomes a notice under MMDR Section 21,
   invented detail is indistinguishable from evidence.

3. Drop the attribution. Every scene here is CC-BY, which permits reuse and
   REQUIRES credit. The manifest carries the attribution string and the map
   displays it. Stripping it would make the platform's imagery layer a licence
   violation, which is not a thing to hand a government department.
"""

import argparse
import json
import math
import os
import pathlib
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
IMAGERY_DIR = ROOT / "data" / "imagery"
MANIFEST = IMAGERY_DIR / "manifest.json"

OAM_API = "https://api.openaerialmap.org/meta"
OVERPASS = "https://overpass-api.de/api/interpreter"
UA = {"User-Agent": "MineWatch/1.0 (mineral monitoring; contact via repo)"}

# Areas this platform actually covers. A bbox is easier to get wrong than a
# name, and getting it wrong means searching the wrong state.
REGIONS = {
    "odisha":       [83.0, 17.5, 87.6, 22.7],
    "telangana":    [77.0, 15.5, 81.5, 19.95],
    "andhra":       [76.7, 12.5, 85.0, 19.5],
    "chhattisgarh": [80.0, 17.5, 84.5, 24.5],
    "jharkhand":    [83.0, 21.5, 88.5, 25.6],
    "india":        [68.0, 6.0, 98.0, 36.0],
}

# Overpass is rate-limited and shared. Being polite here is not optional; the
# search does one query per candidate scene and sleeps between them.
OVERPASS_PAUSE = 3.0
MINING_RADIUS_DEG = 0.02          # ~2 km around a footprint


# ----------------------------------------------------------------- discovery

def oam_search(bbox, limit=100):
    """Openly-licensed imagery intersecting a bbox, finest first."""
    url = "%s?bbox=%s&limit=%d&order_by=gsd&sort=asc" % (
        OAM_API, ",".join(str(v) for v in bbox), limit)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA),
                                timeout=90) as r:
        return json.loads(r.read()).get("results", [])


def mining_features_batch(bboxes, pad=MINING_RADIUS_DEG, chunk=25):
    """
    Mining ground near many footprints, in as few Overpass queries as possible.

    One query per scene is the obvious way to write this and it is the wrong
    way. Overpass is a shared, rate-limited public service: a hundred scenes
    means a hundred queries, several of them come back 429, and the result is
    a table where half the rows say "unknown" -- which is indistinguishable
    from "no mining here" unless you are careful to keep the two apart.

    One query can carry many bounding boxes. Ask for `out center` and every
    returned feature says where it is, so the results can be assigned back to
    whichever footprints contain them. A hundred scenes becomes four queries.

    Returns a list of (count, names), aligned with `bboxes`, where None means
    the query failed rather than that nothing is there.
    """
    out = [None] * len(bboxes)
    for start in range(0, len(bboxes), chunk):
        group = list(enumerate(bboxes))[start:start + chunk]
        clauses = []
        for _, bb in group:
            s_, w_ = bb[1] - pad, bb[0] - pad
            n_, e_ = bb[3] + pad, bb[2] + pad
            box = f"({s_},{w_},{n_},{e_})"
            clauses += [
                f'way["landuse"="quarry"]{box};',
                f'rel["landuse"="quarry"]{box};',
                f'way["man_made"="mineshaft"]{box};',
                f'way["industrial"="mine"]{box};',
            ]
        q = ("[out:json][timeout:180];\n(" + "\n".join(clauses)
             + ");\nout center tags 400;")
        try:
            req = urllib.request.Request(
                OVERPASS, data=urllib.parse.urlencode({"data": q}).encode(),
                headers=UA)
            with urllib.request.urlopen(req, timeout=200) as r:
                els = json.loads(r.read()).get("elements", [])
        except Exception as e:
            print(f"    overpass chunk {start//chunk + 1}: "
                  f"{type(e).__name__} -- those rows stay 'unknown'")
            time.sleep(OVERPASS_PAUSE)
            continue

        for i, bb in group:
            hits = []
            for el in els:
                c = el.get("center") or {}
                if not c:
                    continue
                if (bb[0] - pad <= c["lon"] <= bb[2] + pad
                        and bb[1] - pad <= c["lat"] <= bb[3] + pad):
                    hits.append(el.get("tags", {}).get("name"))
            out[i] = (len(hits), list(dict.fromkeys(n for n in hits if n)))
        time.sleep(OVERPASS_PAUSE)
    return out


def mining_features(bbox, pad=MINING_RADIUS_DEG):
    """
    Mining ground near a footprint, from OpenStreetMap.

    This is the question that decides whether a scene is worth 200 MB. OAM has
    952 scenes over India and almost all of them are farmland, floods or
    plantations. Ranking by resolution alone gets you a beautiful 1.2 cm
    picture of somebody's field.

    Returns (count, names). An Overpass failure returns (None, []) so the
    caller can print "unknown" rather than "none", which are different things.
    """
    s, w = bbox[1] - pad, bbox[0] - pad
    n, e = bbox[3] + pad, bbox[2] + pad
    q = f"""[out:json][timeout:90];
(way["landuse"="quarry"]({s},{w},{n},{e});
 rel["landuse"="quarry"]({s},{w},{n},{e});
 way["man_made"="mineshaft"]({s},{w},{n},{e});
 way["industrial"="mine"]({s},{w},{n},{e});
 way["landuse"="industrial"]["name"~"[Mm]in(e|ing)|[Qq]uarry|[Cc]olliery",i]({s},{w},{n},{e});
);out center tags 60;"""
    try:
        req = urllib.request.Request(
            OVERPASS, data=urllib.parse.urlencode({"data": q}).encode(),
            headers=UA)
        with urllib.request.urlopen(req, timeout=120) as r:
            els = json.loads(r.read()).get("elements", [])
    except Exception:
        return None, []
    names = [e.get("tags", {}).get("name") for e in els
             if e.get("tags", {}).get("name")]
    return len(els), list(dict.fromkeys(names))


def extent_m(bbox):
    cy = (bbox[1] + bbox[3]) / 2
    return ((bbox[2] - bbox[0]) * 111320 * math.cos(math.radians(cy)),
            (bbox[3] - bbox[1]) * 110540)


def do_search(bbox, check_mining=True, limit=100, min_side_m=200,
              thumbs=True):
    scenes, seen = [], set()
    for s in oam_search(bbox, limit):
        if s.get("_id") in seen:
            continue
        seen.add(s.get("_id"))
        bb = s.get("bbox")
        if not bb:
            continue
        w, h = extent_m(bb)
        # A footprint smaller than a couple of hundred metres covers less than
        # one bench of an opencast pit. Fine for a demo, useless for monitoring.
        if min(w, h) < min_side_m:
            continue
        s["_extent"] = (w, h)
        scenes.append(s)

    print(f"\n  {len(scenes)} openly-licensed scenes larger than "
          f"{min_side_m} m across\n")
    if check_mining:
        print(f"  asking OpenStreetMap which of them sit on mining ground "
              f"({(len(scenes) + 24) // 25} batched quer"
              f"{'y' if len(scenes) <= 25 else 'ies'})\n")
        for sc, res in zip(scenes, mining_features_batch(
                [x["bbox"] for x in scenes])):
            if res is None:
                sc["_mining"], sc["_mining_names"] = None, []
            else:
                sc["_mining"], sc["_mining_names"] = res
    else:
        for s in scenes:
            s["_mining"], s["_mining_names"] = None, []

    # Mining ground first, then resolution. A 10 cm survey of a quarry beats a
    # 2 cm survey of a plantation for every purpose this platform has.
    scenes.sort(key=lambda s: (-(s.get("_mining") or 0), s.get("gsd") or 9))

    for i, s in enumerate(scenes):
        n = s.get("_mining")
        tag = ("MINING GROUND" if n else
               "unknown" if n is None else "no mining features")
        w, h = s["_extent"]
        print(f"  [{i}] {(s.get('gsd') or 0) * 100:>5.1f} cm  "
              f"{(s.get('title') or '')[:32]:<34} {w:>5.0f}x{h:<5.0f} m  "
              f"{(s.get('acquisition_end') or '')[:10]}  {tag}")
        if n:
            print(f"       {n} feature(s): "
                  f"{', '.join(s['_mining_names'])[:60] or 'unnamed'}")
        print(f"       {(s.get('provider') or '?')[:36]:<38} "
              f"{(s.get('properties', {}) or {}).get('license') or 'licence?'}")

    if thumbs:
        contact_sheet(scenes)

    out = IMAGERY_DIR / "_search.json"
    IMAGERY_DIR.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(scenes, indent=1), encoding="utf-8")
    print(f"\n  saved to {out}")
    print(f"  fetch one with:  python data/fetch_ortho.py --fetch <index>\n")
    return scenes



# ------------------------------------------------------------------- looking

def contact_sheet(scenes, limit=16, cell=300):
    """
    A single image of the candidates, so somebody can just look.

    THIS EXISTS BECAUSE THE TAGS LIE BY OMISSION.

    The OpenStreetMap cross-reference is a good filter and a bad oracle. Indian
    quarry coverage in OSM is thin: the Karenkapura survey in the Karauli /
    Dholpur red-sandstone belt shows benched faces, a flooded pit and haul
    roads across bare rock, and OSM reported ZERO mining features within two
    kilometres of it. Ranking on tags alone would have thrown it away.

    So the tags rank the list and a human confirms it. Thumbnails are a few
    hundred kilobytes each against a few hundred megabytes for the scene, which
    makes looking first the cheap option as well as the correct one.
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        print("  Pillow is not installed -- skipping the contact sheet")
        return None

    IMAGERY_DIR.mkdir(parents=True, exist_ok=True)
    tdir = IMAGERY_DIR / "_thumbs"
    tdir.mkdir(exist_ok=True)

    picked = []
    for sc in scenes[:limit]:
        url = ((sc.get("properties") or {}).get("thumbnail"))
        if not url:
            continue
        name = "".join(c if c.isalnum() else "_"
                       for c in (sc.get("title") or "scene"))[:30]
        f = tdir / f"{name}.png"
        if not f.exists():
            try:
                with urllib.request.urlopen(urllib.request.Request(
                        url, headers=UA), timeout=60) as r:
                    f.write_bytes(r.read())
            except Exception:
                continue
        picked.append((f, sc))

    if not picked:
        print("  no thumbnails available for these scenes")
        return None

    cols = 4
    rows = (len(picked) + cols - 1) // cols
    label = 34
    sheet = Image.new("RGB", (cols * cell, rows * (cell + label)), (22, 24, 28))
    draw = ImageDraw.Draw(sheet)
    for i, (f, sc) in enumerate(picked):
        try:
            im = Image.open(f).convert("RGB")
        except Exception:
            continue
        im.thumbnail((cell, cell))
        x = (i % cols) * cell + (cell - im.width) // 2
        y = (i // cols) * (cell + label)
        sheet.paste(im, (x, y))
        n = sc.get("_mining")
        mark = "MINING" if n else ("?" if n is None else "-")
        txt = (f"[{i}] {(sc.get('gsd') or 0)*100:.1f}cm {mark}  "
               f"{(sc.get('title') or '')[:22]}")
        draw.text(((i % cols) * cell + 4, y + cell + 8), txt, fill=(210, 214, 220))
    out = IMAGERY_DIR / "_contact_sheet.png"
    sheet.save(out)
    print(f"\n  contact sheet: {out}")
    print(f"  {len(picked)} scene(s) pictured. Look before you fetch -- the OSM\n"
          f"  tags rank the list, they do not decide it.")
    return out


# ------------------------------------------------------------------ fetching

def download(url, dest, label=""):
    print(f"  downloading {label or url[:60]}")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=300) as r:
        total = int(r.headers.get("Content-Length") or 0)
        got, chunk = 0, 1 << 20
        with open(dest, "wb") as fh:
            while True:
                b = r.read(chunk)
                if not b:
                    break
                fh.write(b)
                got += len(b)
                if total:
                    pct = got * 100 // total
                    sys.stdout.write(f"\r    {pct:>3}%  "
                                     f"{got / 1e6:.1f} / {total / 1e6:.1f} MB")
                else:
                    sys.stdout.write(f"\r    {got / 1e6:.1f} MB")
                sys.stdout.flush()
    print()
    return dest


def measure(path):
    """
    What the file actually is, as opposed to what its metadata claims.

    Returns ground sample distance in metres, CRS, size and band layout. The
    GSD is derived from the affine transform, with two corrections that are
    easy to skip and wrong to skip.

    GEOGRAPHIC CRS. Degrees are converted at the centre latitude, where a
    degree of longitude is shortest.

    WEB MERCATOR. A Mercator metre is not a ground metre. The projection
    stretches by 1/cos(latitude), so at 18 degrees north a pixel labelled
    10.9 cm covers 10.3 cm of actual ground -- a 5% error, and larger further
    from the equator. This matters because the number ends up in the sidebar
    beside imagery somebody may measure a pit edge against, and a distance
    read off a map that is 5% wrong about its own scale is a distance that
    will not survive being questioned. So the reported figure is ground
    resolution; the raw pixel size is kept separately for anyone who wants it.
    """
    import rasterio
    from rasterio.warp import transform_bounds
    with rasterio.open(path) as src:
        t, crs = src.transform, src.crs
        b = src.bounds
        pixel = abs(t.a)
        if crs and crs.is_geographic:
            lat = (b.bottom + b.top) / 2
            gsd = pixel * 111320 * math.cos(math.radians(lat))
        elif crs and crs.to_epsg() == 3857:
            wgs_b = transform_bounds(crs, "EPSG:4326", *b)
            lat = (wgs_b[1] + wgs_b[3]) / 2
            gsd = pixel * math.cos(math.radians(lat))
        else:
            gsd = pixel
        wgs = transform_bounds(crs, "EPSG:4326", *b) if crs else None
        return {
            "gsd_m": gsd,
            "pixel_size_crs_units": pixel,
            "crs": str(crs),
            "width": src.width, "height": src.height,
            "count": src.count,
            "dtypes": [str(d) for d in src.dtypes],
            "nodata": src.nodata,
            "colorinterp": [str(c) for c in src.colorinterp],
            "bounds_wgs84": list(wgs) if wgs else None,
            "overviews": src.overviews(1),
        }


# How the finished COG is compressed.
#
# WEBP is the default and the reason is arithmetic. These scenes arrive as
# JPEG-compressed TIFFs; re-encoding one losslessly produced a 341 MB file
# from a 28.7 MB source -- twelve times the size to preserve, bit for bit,
# the compression artefacts already baked into the original. That is not
# fidelity, it is storage spent on someone else's lossy encoder.
#
# WEBP at quality 85 gives 33 MB, keeps the alpha band that stops the flight
# polygon's corners landing on the basemap as a black rectangle, and its
# tiles were confirmed to be standard RGBA WebP that any browser decodes.
#
# JPEG is smaller than lossless but drops alpha to a mask band, which
# geotiff.js does not apply -- the black corners come back. DEFLATE is
# lossless and enormous; it is kept for anyone whose imagery arrived
# lossless in the first place and should stay that way.
COMPRESSION = {
    "webp":    dict(COMPRESS="WEBP", QUALITY=85),
    "jpeg":    dict(COMPRESS="JPEG", QUALITY=90),
    "deflate": dict(COMPRESS="DEFLATE"),
}


def survey_footprint(src, max_dim=4000, tol=12):
    """
    The outline of the ground the drone actually flew.

    THE PROBLEM. A drone orthophoto is a rotated, ragged polygon sitting inside
    a rectangular file, and the rest of the rectangle is fill. Draw that fill
    and the map gets a hard-edged box covering the ground around the survey --
    the single most obviously wrong thing this feature can do on screen.

    TWO WAYS I GOT THIS WRONG, both worth writing down.

    1. Per-pixel "is it black". The fill is nominally 0, so marking pixels with
       max(R,G,B) == 0 as transparent looks correct. It is not: these files
       arrive JPEG-compressed, and JPEG ringing lifts the fill off zero. Almost
       every fill pixel tests as real data. Sadanand came out with 40% of its
       area an opaque black rectangle.

    2. `WarpedVRT(add_alpha=True)`. The warper marks pixels no INPUT PIXEL
       reached -- but the fill is inside the input, so it is input. It only
       ever catches the sliver added by rotation during reprojection. And when
       the fill is white rather than black, as at Karenkapura, there is no
       "black" test to fall back on: 46% of it came out an opaque WHITE box.

    WHAT ACTUALLY WORKS. The footprint is a shape, not a set of pixel values,
    so find the shape. Downsample, take the fill colour from the corners rather
    than assuming it, mask everything within a tolerance of it, polygonise, and
    keep the largest polygon's OUTER RING.

    The outer ring matters. Interior holes in that polygon are real ground that
    happens to be the same colour as the fill -- wet asphalt, a shadowed pit
    floor, a white roof. Keeping only the exterior fills them back in, so the
    test never punches holes in the survey. A survey is one connected piece of
    ground; its outline is all that is needed.

    Returns a GeoJSON polygon in the source CRS, or None if the whole frame is
    data (a rectangular ortho, which is perfectly normal).
    """
    import numpy as np
    import rasterio
    from rasterio import features
    from shapely.geometry import shape, Polygon, mapping

    scale = max(src.width, src.height) / float(max_dim)
    scale = max(scale, 1.0)
    w, h = int(src.width / scale), int(src.height / scale)
    bands = list(range(1, min(src.count, 3) + 1))
    arr = src.read(bands, out_shape=(len(bands), h, w)).astype(np.int16)

    # The fill colour is read, not assumed -- Sadanand fills with black and
    # Karenkapura with white, so a hard-coded guess is wrong half the time.
    #
    # It is read from the WHOLE BORDER rather than the four corners. Corners
    # are four samples, and a file that has already been through a warp can
    # have a thin band of a different colour along its edge; sampling only the
    # corners then reports that band as the fill and misses the actual box.
    # The border is thousands of samples and its mode is the fill.
    #
    # Up to two colours are taken, because both can be present at once: a
    # white flight-fill from the drone software plus a black sliver added by
    # reprojection. Masking only one leaves the other on screen.
    border = np.concatenate([arr[:, 0, :], arr[:, -1, :],
                             arr[:, :, 0], arr[:, :, -1]], axis=1)
    q = (border // 8).astype(np.int32)
    keys = q[0] * 1024 + (q[1] * 32 if len(bands) > 1 else 0) \
        + (q[2] if len(bands) > 2 else 0)
    vals, counts = np.unique(keys, return_counts=True)
    order = counts.argsort()[::-1]

    is_fill = np.zeros(arr.shape[1:], dtype=bool)
    for k in order[:2]:                   # the two commonest edge colours
        if counts[k] < 0.05 * border.shape[1]:
            break
        cand = np.median(border[:, keys == vals[k]], axis=1)
        m = np.all(np.abs(arr - cand[:, None, None]) <= tol, axis=0)
        if m.mean() < 0.005:
            continue
        is_fill |= m
        print(f"    fill colour {[int(v) for v in cand]} covers "
              f"{m.mean()*100:.1f}% of the frame")

    data = (~is_fill).astype(np.uint8)
    frac = float(is_fill.mean())
    if frac < 0.005:
        print("    frame is all data -- a rectangular ortho, nothing to mask")
        return None                       # a genuinely rectangular ortho

    tr = src.transform * src.transform.scale(src.width / w, src.height / h)
    polys = [shape(g) for g, v in features.shapes(data, mask=data.astype(bool),
                                                  transform=tr) if v == 1]
    if not polys:
        return None
    biggest = max(polys, key=lambda p: p.area)
    outer = Polygon(biggest.exterior)     # holes are real ground, not fill
    return mapping(outer)


def to_cog(src_path, dst_path, target_crs="EPSG:3857", compress="webp"):
    """
    Reproject to Web Mercator and write a Cloud-Optimized GeoTIFF.

    Colour comes from the warper through a `WarpedVRT`, which is a description
    rather than a file, so no full-size intermediate of the reprojected bands
    is ever written. Transparency comes from the survey footprint (see
    `survey_footprint`), rasterised per block.

    The whole thing is written in ONE sequential pass. That is not a style
    choice: a second pass that edits an already-compressed file makes GDAL
    rewrite every tile whose size changed, appending the new copy and
    orphaning the old. Doing exactly that to a 1.9 gigapixel survey turned a
    290 MB intermediate into 2.0 GB of mostly dead space.

    OVERVIEWS come from the COG driver. Without them a zoomed-out view reads
    full-resolution pixels -- a hundred million of them to fill a 500-pixel box.
    """
    import numpy as np
    import rasterio
    import rasterio.shutil
    from rasterio.vrt import WarpedVRT
    from rasterio.enums import Resampling
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom

    kw = COMPRESSION.get(compress, COMPRESSION["webp"])
    tmp = pathlib.Path(str(dst_path) + ".build.tif")

    with rasterio.open(src_path) as src:
        has_alpha = any(str(c) == "ColorInterp.alpha" for c in src.colorinterp)
        print(f"    source {src.width}x{src.height}, {src.count} band(s), "
              f"{src.crs}" + (", alpha present" if has_alpha else ""))

        if has_alpha:
            # The survey already says where it is. Believe it.
            with WarpedVRT(src, crs=target_crs,
                           resampling=Resampling.cubic) as vrt:
                print(f"    warped {vrt.width}x{vrt.height} in {target_crs}, "
                      f"using the source's own alpha")
                print(f"    writing COG ({compress}, tiling + overviews)")
                rasterio.shutil.copy(vrt, dst_path, driver="COG",
                                     BLOCKSIZE=512,
                                     OVERVIEW_RESAMPLING="AVERAGE",
                                     BIGTIFF="IF_SAFER", **kw)
            return dst_path

        print("    finding the flight footprint")
        geom = survey_footprint(src)
        bands = list(range(1, min(src.count, 3) + 1))

        with WarpedVRT(src, crs=target_crs, resampling=Resampling.cubic,
                       add_alpha=True) as vrt:
            print(f"    warped {vrt.width}x{vrt.height} in {target_crs}")
            geom_t = (transform_geom(src.crs, target_crs, geom)
                      if geom else None)

            profile = dict(driver="GTiff", dtype="uint8",
                           count=len(bands) + 1,
                           crs=vrt.crs, transform=vrt.transform,
                           width=vrt.width, height=vrt.height,
                           tiled=True, blockxsize=512, blockysize=512,
                           compress="DEFLATE", BIGTIFF="IF_SAFER")
            with rasterio.open(tmp, "w", **profile) as dst:
                alpha_idx = len(bands) + 1
                nblk = 0
                for _, win in dst.block_windows(1):
                    rgb = vrt.read(bands, window=win)
                    # The warper's own alpha still counts: it marks the sliver
                    # outside the source that rotation introduces.
                    warp_a = vrt.read(vrt.count, window=win)
                    if geom_t is not None:
                        inside = ~geometry_mask(
                            [geom_t], out_shape=(int(win.height), int(win.width)),
                            transform=rasterio.windows.transform(
                                win, vrt.transform),
                            invert=False)
                        a = np.where(inside & (warp_a > 0), 255, 0).astype("uint8")
                    else:
                        a = (warp_a > 0).astype("uint8") * 255
                    dst.write(rgb, indexes=bands, window=win)
                    dst.write(a, alpha_idx, window=win)
                    nblk += 1
                print(f"    composed {nblk} block(s) of colour + transparency")

    print(f"    writing COG ({compress}, tiling + overviews)")
    rasterio.shutil.copy(tmp, dst_path, driver="COG", BLOCKSIZE=512,
                         OVERVIEW_RESAMPLING="AVERAGE", BIGTIFF="IF_SAFER",
                         **kw)
    tmp.unlink(missing_ok=True)
    return dst_path


def verify_no_fill_box(path, limit=0.05):
    """
    Did the fill actually get masked?

    This exists because the same defect shipped twice under two different
    "fixes", and both times the check I ran confirmed the wrong thing: it
    sampled where alpha was ALREADY zero, found fill colour there, and
    concluded the masking worked. It never asked what the rest of the frame
    was doing -- which was 40% of Sadanand drawn as an opaque black rectangle
    and 46% of Karenkapura as an opaque white one, sitting on top of the
    basemap.

    The question that catches it is the opposite one: of the pixels marked
    OPAQUE, how many are fill-coloured? On a real survey that is a fraction of
    a percent -- a shadow, a bright roof. Anything near half the frame is the
    box.

    Returns (ok, message). Called on every build, because a check that has to
    be remembered is a check that will not be run.
    """
    import numpy as np
    import rasterio
    with rasterio.open(path) as s:
        if s.count < 4:
            return True, "no alpha band to check"
        rgb = s.read([1, 2, 3], out_shape=(3, 600, 600))
        a = s.read(4, out_shape=(600, 600))
        opaque = a == 255
        if not opaque.any():
            return False, "nothing is opaque -- the mask removed everything"
        white = ((rgb.min(axis=0) >= 243) & opaque).mean()
        black = ((rgb.max(axis=0) <= 12) & opaque).mean()
        worst = max(white, black)
        msg = (f"opaque-and-fill-coloured: white {white*100:.1f}%, "
               f"black {black*100:.1f}% (transparent {(a == 0).mean()*100:.1f}%)")
        return worst <= limit, msg


def verify_cog(path):
    """
    A COG is only useful if it really is one.

    The whole point is that the browser fetches the header and then only the
    tiles covering the current view. A striped or overview-less GeoTIFF has to
    be downloaded whole before anything draws, which for a drone survey means
    hundreds of megabytes to look at one corner of a pit. Silently shipping one
    of those would look like the map was broken.
    """
    import rasterio
    ok, notes = True, []
    with rasterio.open(path) as src:
        if not src.profile.get("tiled"):
            ok = False
            notes.append("not tiled -- browser must fetch the whole file")
        ov = src.overviews(1)
        if not ov:
            ok = False
            notes.append("no overviews -- zoomed-out views read full resolution")
        else:
            notes.append(f"overviews {ov}")
        bs = src.profile.get("blockxsize")
        notes.append(f"block {bs}x{src.profile.get('blockysize')}")
        notes.append(f"{src.count} bands, {src.width}x{src.height}")
    return ok, notes


# ------------------------------------------------------------------ manifest

def load_manifest():
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"rasters": []}


def record(entry):
    m = load_manifest()
    m["rasters"] = [r for r in m.get("rasters", [])
                    if r.get("file") != entry["file"]]
    m["rasters"].append(entry)
    m["rasters"].sort(key=lambda r: r.get("resolution_m") or 9)
    MANIFEST.write_text(json.dumps(m, indent=1, ensure_ascii=False),
                        encoding="utf-8")


def do_fetch(scene, keep_source=False, compress="webp"):
    IMAGERY_DIR.mkdir(parents=True, exist_ok=True)
    url = scene.get("uuid")
    if not url:
        print("  scene has no download URL")
        return 1

    title = (scene.get("title") or "ortho").strip()
    slug = "".join(c if c.isalnum() else "_" for c in title.lower())[:40]
    slug = slug.strip("_") or "ortho"
    raw = IMAGERY_DIR / f"_raw_{slug}.tif"
    cog = IMAGERY_DIR / f"{slug}_cog.tif"

    if not raw.exists():
        w, h = scene.get("_extent", (0, 0))
        g = scene.get("gsd") or 0
        if w and g:
            mpx = (w / g) * (h / g) / 1e6
            print(f"  about {mpx:.0f} megapixels at {g*100:.1f} cm "
                  f"over {w:.0f}x{h:.0f} m")
        download(url, raw, title)
    else:
        print(f"  reusing already-downloaded {raw.name}")

    print("\n  what the file actually is:")
    src_info = measure(raw)
    claimed = scene.get("gsd")
    print(f"    measured  {src_info['gsd_m'] * 100:.2f} cm/px   "
          f"{src_info['width']}x{src_info['height']}  {src_info['crs']}  "
          f"{src_info['count']} bands")
    if claimed:
        drift = abs(src_info["gsd_m"] - claimed) / claimed * 100
        note = "matches" if drift < 10 else f"DIFFERS BY {drift:.0f}%"
        print(f"    claimed   {claimed * 100:.2f} cm/px  -- {note}")

    # Written under a working name and moved into place only once it verifies.
    # A COG is built by streaming gigapixels through a warper; if that is
    # interrupted the partial file is still a .tif sitting in the imagery
    # folder, and anything listing that folder will offer it in the picker.
    # A half-written raster loads as a broken layer, which reads as a bug in
    # the feature rather than a file that simply is not finished yet.
    print("\n  building a Cloud-Optimized GeoTIFF:")
    part = IMAGERY_DIR / f"_partial_{slug}.tif"
    to_cog(raw, part, compress=compress)
    ok, notes = verify_cog(part)
    for n in notes:
        print(f"    {n}")
    print(f"    {'valid COG' if ok else 'NOT A VALID COG'}")
    clean, why = verify_no_fill_box(part)
    print(f"    {why}")
    print(f"    {'no fill box' if clean else 'FILL BOX STILL PRESENT'}")
    if not ok or not clean:
        part.unlink(missing_ok=True)
        return 2
    os.replace(part, cog)

    out_info = measure(cog)
    props = scene.get("properties", {}) or {}
    provider = scene.get("provider") or "unknown"
    licence = props.get("license") or "see OpenAerialMap"

    entry = {
        "file": cog.name,
        "label": f"{title} — {out_info['gsd_m'] * 100:.1f} cm",
        # Measured, never the uploader's claim, and corrected for the Web
        # Mercator scale factor so it is GROUND metres. This is the number the
        # sidebar prints and somebody may rely on when reading a distance off
        # the map.
        "resolution_m": round(out_info["gsd_m"], 4),
        "pixel_size_mercator_m": round(out_info["pixel_size_crs_units"], 4),
        "resolution_claimed_m": claimed,
        "resolution_source_m": round(src_info["gsd_m"], 4),
        "acquired": (scene.get("acquisition_end") or "")[:10] or None,
        "source": f"OpenAerialMap — {provider}",
        # CC-BY permits reuse and requires credit. The map displays this.
        "attribution": f"{provider} via OpenAerialMap ({licence})",
        "licence": licence,
        "crs": "EPSG:3857",
        "bbox": out_info["bounds_wgs84"],
        "bands": out_info["count"],
        "compression": compress,
        "overviews": out_info["overviews"],
        "mining_features_within_2km": scene.get("_mining"),
        "oam_url": url,
    }
    record(entry)
    print(f"\n  wrote {cog.name}  ({cog.stat().st_size / 1e6:.1f} MB)")
    print(f"  manifest updated — resolution recorded as MEASURED "
          f"{entry['resolution_m']} m")
    print(f"  attribution: {entry['attribution']}")

    if not keep_source and raw.exists():
        raw.unlink()
        print(f"  removed the un-optimised download")
    return 0


# ---------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("--search", metavar="REGION",
                    help="region name (%s) or 'w,s,e,n'" % "|".join(REGIONS))
    ap.add_argument("--no-thumbs", action="store_true",
                    help="skip the contact sheet of candidate thumbnails")
    ap.add_argument("--no-mining-check", action="store_true",
                    help="skip the OpenStreetMap cross-reference (faster)")
    ap.add_argument("--min-side", type=int, default=200,
                    help="ignore footprints smaller than this many metres")
    ap.add_argument("--fetch", metavar="INDEX_OR_URL",
                    help="index from the last search, or a direct .tif URL")
    ap.add_argument("--keep-source", action="store_true")
    ap.add_argument("--compress", default="webp", choices=list(COMPRESSION),
                    help="webp keeps alpha at a tenth the size; deflate is "
                         "lossless and about ten times larger")
    ap.add_argument("--fetch-all", metavar="N", type=int,
                    help="fetch the top N results of the last search")
    a = ap.parse_args()

    if a.search:
        if a.search.lower() in REGIONS:
            bbox = REGIONS[a.search.lower()]
        else:
            try:
                bbox = [float(v) for v in a.search.split(",")]
                assert len(bbox) == 4
            except Exception:
                print(f"  unknown region '{a.search}' — "
                      f"use one of {', '.join(REGIONS)} or 'w,s,e,n'")
                return 1
        do_search(bbox, not a.no_mining_check, min_side_m=a.min_side,
                  thumbs=not a.no_thumbs)
        return 0

    if a.fetch_all:
        try:
            scenes = json.loads(
                (IMAGERY_DIR / "_search.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print("  no search results -- run --search first")
            return 1
        rc = 0
        for i, sc in enumerate(scenes[:a.fetch_all]):
            print(f"\n{'=' * 66}\n  [{i}] {sc.get('title')}\n{'=' * 66}")
            rc |= do_fetch(sc, a.keep_source, a.compress)
        return rc

    if a.fetch:
        if a.fetch.startswith("http"):
            scene = {"uuid": a.fetch, "title": pathlib.Path(
                urllib.parse.urlparse(a.fetch).path).stem}
        else:
            try:
                scenes = json.loads(
                    (IMAGERY_DIR / "_search.json").read_text(encoding="utf-8"))
                scene = scenes[int(a.fetch)]
            except (OSError, ValueError, IndexError):
                print("  no search results to index — run --search first")
                return 1
        return do_fetch(scene, a.keep_source, a.compress)

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
