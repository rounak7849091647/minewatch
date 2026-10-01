"""
Street-level 360-degree photographs, pinned where they were taken.

WHAT THIS IS. A catalogue of equirectangular panoramas held on disk in
data/panoramas/, described by data/panoramas/manifest.json, served to the
portal as point features and opened in an in-browser 360 viewer (Pannellum,
MIT, github.com/mpetroff/pannellum).

WHY IT IS OUR OWN IMAGERY AND NOT A STREET-VIEW SERVICE. Street-level
photographs of places other people photographed only ever come from that
someone's service -- Google, Mapillary, KartaView -- and reaching them
without the service's API means scraping, which their terms forbid. The
viewer is open source; the pictures have to be ours. For a regulator that is
the stronger evidence anyway: a panorama taken at an inspection, with its
capture time and position on record, can be put in front of an operator. A
stranger's photograph from an unknown year cannot.

WHY IT IS NOT IN THE DATABASE. Same reason as data/imagery: these are
pictures of ground, not records about a lease. Both backends import this
module, so the catalogue exists once -- the project has already paid for two
implementations of one fact drifting apart.

No dependencies beyond the standard library. Reading GPS out of a camera's
EXIF is done ahead of time by data/ingest_panoramas.py, which writes the
manifest; the server only ever reads the manifest.
"""

import json
import os
import re

PANO_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "panoramas")

# Only plain file names, only picture formats. The name arrives in a URL, so
# anything that could climb out of the directory is refused before the path
# is even built.
_NAME = re.compile(r"^[A-Za-z0-9][\w.-]*\.(?:jpe?g|png|webp)$", re.I)


def _manifest():
    try:
        with open(os.path.join(PANO_DIR, "manifest.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def catalogue():
    """
    Every panorama that is both described and actually present.

    A manifest row whose file is missing is dropped rather than offered: a pin
    that opens a broken viewer is the blank-basemap mistake again. A file with
    no manifest row is dropped too, because without a position it cannot be
    put on a map, and guessing one would be worse than leaving it off.
    """
    described = {r.get("file"): r for r in _manifest().get("panoramas", [])
                 if isinstance(r, dict)}
    try:
        present = {n for n in os.listdir(PANO_DIR)
                   if _NAME.match(n) and not n.startswith("_")}
    except OSError:
        present = set()

    out = []
    for name in sorted(present & set(described)):
        r = described[name]
        lat, lon = r.get("lat"), r.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        out.append({
            "id": os.path.splitext(name)[0],
            "file": name,
            "url": f"/api/v1/streetview/image/{name}",
            "lat": lat, "lon": lon,
            # Compass bearing of the centre of the image, so the viewer can
            # open facing the direction the camera was actually pointed.
            "heading_deg": r.get("heading_deg"),
            "captured": r.get("captured"),
            "captured_by": r.get("captured_by"),
            "mine_id": r.get("mine_id"),
            "mine_code": r.get("mine_code"),
            "caption": r.get("caption") or "",
            "source": r.get("source") or "",
            # Stated on every item, not only in a README. A generated picture
            # that could be mistaken for a field photograph is the single most
            # misleading thing this feature could put on screen.
            "synthetic": bool(r.get("synthetic", False)),
        })
    return out


def geojson():
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [p["lon"], p["lat"]]},
             "properties": p}
            for p in catalogue()
        ],
    }


def image_path(name):
    """Absolute path of a catalogued panorama, or None. Never outside PANO_DIR."""
    if not isinstance(name, str) or not _NAME.match(name):
        return None
    if name not in {p["file"] for p in catalogue()}:
        return None
    base = os.path.realpath(PANO_DIR)
    full = os.path.realpath(os.path.join(base, name))
    if os.path.dirname(full) != base or not os.path.isfile(full):
        return None
    return full
