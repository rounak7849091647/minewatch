#!/usr/bin/env python3
"""
Put real 360-degree field photographs on the map.

    python data/ingest_panoramas.py path/to/photos/ [--mine-id 112] [--by "A. Officer"]

Copies each equirectangular JPEG into data/panoramas/ and writes its manifest
row from what the camera recorded: position and capture time from EXIF GPS,
compass heading from EXIF GPSImgDirection or the XMP GPano:PoseHeadingDegrees
tag that Ricoh Theta, Insta360 and GoPro Max cameras write.

WHAT IT REFUSES, and why each refusal is reported rather than skipped quietly
(a loader that drops bad rows silently hides the gap -- see ingest.py):

  * not 2:1            -- not equirectangular; the viewer would wrap a flat
                          photo round a sphere and it would look like evidence
                          of something it is not
  * no GPS             -- a picture with no position cannot be pinned, and a
                          guessed position is worse than none
  * GPS outside India  -- almost always a camera clock/GPS fault, or the wrong
                          folder

Heading is optional. Without it the viewer opens facing the picture's centre
and the manifest says the bearing is unknown instead of inventing one.

Needs Pillow for EXIF (pip install pillow). The server does not: it only
reads the manifest this writes.
"""

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

try:
    from PIL import Image
    from PIL.ExifTags import GPSTAGS, TAGS
except ImportError:
    sys.exit("Pillow is needed to read camera EXIF: pip install pillow")

HERE = Path(__file__).resolve().parent
PANO_DIR = HERE / "panoramas"
MANIFEST = PANO_DIR / "manifest.json"
INDIA = (68.0, 6.0, 98.0, 37.5)       # lon/lat box; generous on purpose


def _rational(v):
    try:
        return float(v[0]) / float(v[1]) if isinstance(v, tuple) else float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms(vals, ref):
    parts = [_rational(x) for x in vals]
    if len(parts) != 3 or any(p is None for p in parts):
        return None
    deg = parts[0] + parts[1] / 60 + parts[2] / 3600
    return -deg if ref in ("S", "W") else deg


def read_camera(path):
    """Position, heading and capture time as the camera recorded them."""
    img = Image.open(path)
    size = img.size
    exif = img.getexif()
    tags = {TAGS.get(k, k): v for k, v in exif.items()}
    gps_raw = exif.get_ifd(0x8825) if hasattr(exif, "get_ifd") else {}
    gps = {GPSTAGS.get(k, k): v for k, v in gps_raw.items()}

    lat = lon = heading = None
    if "GPSLatitude" in gps and "GPSLongitude" in gps:
        lat = _dms(gps["GPSLatitude"], gps.get("GPSLatitudeRef", "N"))
        lon = _dms(gps["GPSLongitude"], gps.get("GPSLongitudeRef", "E"))
    if "GPSImgDirection" in gps:
        heading = _rational(gps["GPSImgDirection"])

    # XMP GPano, if the camera wrote it. Read from the raw bytes: Pillow's XMP
    # support needs defusedxml, and one attribute does not justify a parser.
    if heading is None:
        head = Path(path).read_bytes()[:200_000].decode("latin-1", "ignore")
        m = re.search(r'GPano:PoseHeadingDegrees(?:="|>)\s*([-\d.]+)', head)
        if m:
            heading = float(m.group(1))

    captured = str(tags.get("DateTimeOriginal") or tags.get("DateTime") or "")
    m = re.match(r"(\d{4}):(\d{2}):(\d{2})", captured)
    captured = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None
    return size, lat, lon, heading, captured


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="a JPEG, or a folder of them")
    ap.add_argument("--mine-id", type=int, help="mine the photographs belong to")
    ap.add_argument("--mine-code", help="its code, for the viewer header")
    ap.add_argument("--by", help="who took them")
    ap.add_argument("--caption", default="")
    args = ap.parse_args()

    src = Path(args.source)
    # One pass with a case-insensitive suffix test. Two globs, *.jpg and *.JPG,
    # both match every file on Windows (the filesystem ignores case), so each
    # photograph was counted and processed twice.
    if src.is_dir():
        files = sorted(f for f in src.iterdir()
                       if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg"))
    else:
        files = [src]
    PANO_DIR.mkdir(exist_ok=True)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    rows = {r["file"]: r for r in manifest.get("panoramas", [])}

    accepted, refused = 0, []
    for f in files:
        try:
            (w, h), lat, lon, heading, captured = read_camera(f)
        except Exception as e:                             # noqa: BLE001
            refused.append((f.name, f"unreadable: {e}"))
            continue
        if abs(w - 2 * h) > max(2, h * 0.01):
            refused.append((f.name, f"{w}x{h} is not 2:1, so not equirectangular"))
            continue
        if lat is None or lon is None:
            refused.append((f.name, "no GPS position in EXIF"))
            continue
        if not (INDIA[0] <= lon <= INDIA[2] and INDIA[1] <= lat <= INDIA[3]):
            refused.append((f.name, f"GPS {lat:.4f},{lon:.4f} is outside India"))
            continue

        name = re.sub(r"[^\w.-]", "_", f.name)
        if name.startswith(("_", "synthetic_")):
            name = "field_" + name.lstrip("_")
        shutil.copy2(f, PANO_DIR / name)
        rows[name] = {
            "file": name, "lat": round(lat, 7), "lon": round(lon, 7),
            "heading_deg": None if heading is None else round(heading % 360, 1),
            "captured": captured, "captured_by": args.by,
            "mine_id": args.mine_id, "mine_code": args.mine_code,
            "caption": args.caption, "source": "Field capture (EXIF)",
            "synthetic": False,
        }
        accepted += 1

    manifest["panoramas"] = list(rows.values())
    MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print(f"offered  {len(files)}")
    print(f"accepted {accepted}")
    print(f"refused  {len(refused)}")
    for n, why in refused:
        print(f"     {n}: {why}")
    return 0 if accepted or not files else 1


if __name__ == "__main__":
    sys.exit(main())
