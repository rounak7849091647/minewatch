#!/usr/bin/env python3
"""
Demonstration 360-degree panoramas, so the street-view feature has something
to open before anyone has been to site with a 360 camera.

    python data/generate_panoramas.py

WHAT THESE ARE. Procedurally drawn equirectangular pictures -- sky, horizon,
benched pit faces -- placed at the six planted "pit beyond sanctioned
boundary" mines, standing on the part of the pit that lies outside the line
and facing back into the excavation. They exist to exercise the viewer, the
map layer and the manifest end to end.

WHAT THEY ARE NOT. Photographs. Every one is stamped SYNTHETIC across the
horizon in eight places, so there is no direction you can look without
reading it, and every manifest row carries `"synthetic": true`, which the
portal shows as a banner. A generated picture of a pit that could be mistaken
for evidence gathered at a real mine would be the most misleading thing this
feature could produce, and the data it is placed on is invented anyway.

Deterministic, like generate_seed.py: the mine a panorama sits on in the dry
run is the mine it sits on in the room. Positions are read from the seed
through validate_seed.py's own parser, so they follow the data rather than
being typed in, and they stay right if the seed is regenerated.

Real field photographs go in the same folder via data/ingest_panoramas.py,
and replace these entirely -- run with --clear to remove the synthetic set.
"""

import argparse
import json
import math
import random
import re
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    sys.exit("Pillow is needed to draw the panoramas: pip install pillow")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import validate_seed as vs  # noqa: E402

PANO_DIR = HERE / "panoramas"
MANIFEST = PANO_DIR / "manifest.json"
W, H = 3000, 1500          # 2:1 is what makes a picture equirectangular
PREFIX = "synthetic_"


def _font(size):
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _fit(px, text, max_w, start):
    """Largest font size, at most `start`, at which `text` fits in max_w pixels."""
    size = start
    while size > 10:
        f = _font(size)
        left, _t, right, _b = px.textbbox((0, 0), text, font=f, stroke_width=4)
        if right - left <= max_w:
            return f
        size -= 2
    return _font(10)


def _bearing(a, b):
    """Initial compass bearing from lon/lat a to lon/lat b, degrees."""
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    x = math.sin(lon2 - lon1) * math.cos(lat2)
    y = (math.cos(lat1) * math.sin(lat2)
         - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1))
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _centroid(ring):
    pts = ring[:-1] if ring[0] == ring[-1] else ring
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _mine_codes(sql):
    out = {}
    for m in re.finditer(
            r"INSERT INTO mine_master\.mine \([^)]*\) VALUES \((\d+), '[^']*', '([^']*)', '([^']*)'",
            sql):
        out[int(m.group(1))] = (m.group(2), m.group(3))
    return out


def draw(heading, rng, code, name):
    """
    One equirectangular frame. Column x looks along yaw
    heading + (x/W - 0.5) * 360, so the centre of the picture faces the pit.
    """
    img = Image.new("RGB", (W, H))
    px = ImageDraw.Draw(img)
    horizon = H // 2

    # Sky: a plain vertical gradient. Anything cleverer would start to look
    # like a photograph, which is exactly what these must not do.
    for y in range(horizon):
        t = y / horizon
        px.line([(0, y), (W, y)], fill=(int(96 + 110 * t), int(150 + 70 * t), int(214 + 30 * t)))

    # Ground: flat laterite everywhere, benched pit walls facing the camera.
    for y in range(horizon, H):
        t = (y - horizon) / (H - horizon)
        px.line([(0, y), (W, y)], fill=(int(150 - 40 * t), int(110 - 35 * t), int(78 - 30 * t)))

    pit_half = W * (70 + rng.randint(0, 25)) / 360.0       # pit spans ~140-190 deg
    left, right = W / 2 - pit_half, W / 2 + pit_half
    benches = rng.randint(4, 6)
    for i in range(benches):
        top = horizon + 10 + i * 34
        shade = 70 + i * 14
        inset = i * pit_half * 0.09
        px.polygon([(left + inset, top), (right - inset, top),
                    (right - inset - 30, top + 30), (left + inset + 30, top + 30)],
                   fill=(shade + 40, shade + 25, shade + 10))
        px.line([(left + inset, top), (right - inset, top)], fill=(55, 45, 38), width=3)
    floor = horizon + 10 + benches * 34
    px.rectangle([left + pit_half * 0.5, floor, right - pit_half * 0.5, floor + 60],
                 fill=(52, 52, 60))

    # Compass letters on the horizon at their true positions for this heading.
    f_compass = _font(54)
    for label, yaw in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
        x = ((yaw - heading) / 360.0 + 0.5) % 1.0 * W
        px.text((x, horizon - 120), label, font=f_compass, fill=(255, 255, 255),
                anchor="mm", stroke_width=4, stroke_fill=(20, 20, 20))

    # The stamp. Eight times round the horizon, so every direction shows it,
    # each copy sized to fit its own slot. The first version used one long
    # string eight times and the copies overprinted into an unreadable band --
    # a warning nobody can read is not a warning.
    slot = W / 8
    big = _fit(px, "SYNTHETIC", slot * 0.85, 64)
    small = _fit(px, "NOT A FIELD PHOTOGRAPH", slot * 0.85, 30)
    caption = f"{code} - demonstration data"
    cap = _fit(px, caption, slot * 0.85, 26)
    for k in range(8):
        x = (k + 0.5) * slot
        px.text((x, horizon + 230), "SYNTHETIC", font=big, fill=(255, 230, 0),
                anchor="mm", stroke_width=5, stroke_fill=(0, 0, 0))
        px.text((x, horizon + 290), "NOT A FIELD PHOTOGRAPH", font=small,
                fill=(255, 230, 0), anchor="mm", stroke_width=4, stroke_fill=(0, 0, 0))
        px.text((x, H - 110), caption, font=cap, fill=(255, 255, 255),
                anchor="mm", stroke_width=3, stroke_fill=(0, 0, 0))
    del name  # the mine name is on the manifest row and in the viewer header
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clear", action="store_true",
                    help="remove the synthetic panoramas and their manifest rows")
    args = ap.parse_args()

    PANO_DIR.mkdir(exist_ok=True)
    manifest = {"panoramas": []}
    if MANIFEST.exists():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    kept = [r for r in manifest.get("panoramas", [])
            if not str(r.get("file", "")).startswith(PREFIX)]
    for old in PANO_DIR.glob(PREFIX + "*"):
        old.unlink()

    if args.clear:
        manifest["panoramas"] = kept
        MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                            encoding="utf-8")
        print(f"removed the synthetic set; {len(kept)} field panoramas remain")
        return 0

    sql = vs.SEED_SQL.read_text(encoding="utf-8")
    boundaries = {owner: ring for _rid, (ring, owner, cur)
                  in vs.extract(sql, "spatial.mine_boundary").items() if cur}
    # Latest survey only. working_pit keeps every survey back up to eleven
    # years and has no is_current flag, so "current" means the most recent
    # survey_date -- standing on where the pit edge was years ago would put
    # the camera on the wrong ground. Rings carry a floor level as Z, so only
    # x and y are kept.
    survey_date = {int(m.group(1)): m.group(2) for m in re.finditer(
        r"INSERT INTO spatial\.working_pit \([^)]*\) VALUES \((\d+), \d+, .*?'(\d{4}-\d{2}-\d{2})'",
        sql)}
    latest = {}
    for rid, (ring, owner, _c) in vs.extract(sql, "spatial.working_pit").items():
        d = survey_date.get(rid, "")
        if owner not in latest or d > latest[owner][0]:
            latest[owner] = (d, [(v[0], v[1]) for v in ring])
    pits = {owner: [ring] for owner, (_d, ring) in latest.items()}
    codes = _mine_codes(sql)
    planted = [i for i in vs.cheat_ids(sql, "Planted pits beyond") if isinstance(i, int)]

    rows = []
    for mid in planted:
        boundary = boundaries.get(mid)
        if not boundary:
            continue
        # Stand on the first pit vertex that is outside the sanctioned line --
        # the ground the finding is about -- and face the pit's centre.
        spot, pit = None, None
        for ring in pits.get(mid, []):
            for v in ring[:-1]:
                if not vs.point_in_ring(v, [(b[0], b[1]) for b in boundary]):
                    spot, pit = v, ring
                    break
            if spot:
                break
        if not spot:
            continue
        rng = random.Random(20260915 + mid)
        heading = round(_bearing(spot, _centroid(pit)), 1)
        code, name = codes.get(mid, (f"mine {mid}", ""))
        fname = f"{PREFIX}{code.replace('/', '-').lower()}.jpg"
        draw(heading, rng, code, name).save(PANO_DIR / fname, "JPEG", quality=80,
                                             optimize=True, progressive=True)
        rows.append({
            "file": fname, "lat": round(spot[1], 6), "lon": round(spot[0], 6),
            "heading_deg": heading, "captured": "2026-09-15",
            "captured_by": "generate_panoramas.py",
            "mine_id": mid, "mine_code": code,
            "caption": "Pit edge beyond the sanctioned boundary, facing the excavation",
            "source": "Procedurally drawn - not a photograph",
            "synthetic": True,
        })

    manifest["panoramas"] = kept + rows
    manifest.setdefault("about", (
        "Equirectangular 360 panoramas pinned on the map. Rows with "
        "synthetic=true are drawn by generate_panoramas.py; field photographs "
        "are added by ingest_panoramas.py."))
    MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print(f"wrote {len(rows)} synthetic panoramas for {len(planted)} planted mines"
          f" ({len(kept)} field panoramas kept)")
    for r in rows:
        print(f"  {r['mine_code']:<14} {r['lat']:.5f},{r['lon']:.5f}  heading {r['heading_deg']:>5}  {r['file']}")
    return 0 if len(rows) == len(planted) else 1


if __name__ == "__main__":
    sys.exit(main())
