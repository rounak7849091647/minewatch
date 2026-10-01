"""
Reading the format Indian lease boundaries actually arrive in.

WHY THIS EXISTS. `ingest_leases.py` takes GeoJSON, and almost nothing in
Indian mining administration emits GeoJSON. What it emits is KML:

  * PARIVESH and the legacy forestsclearance.nic.in portal attach a
    "Boundary of Mining Lease.kml" to every forest-diversion proposal, and
    serve it publicly.
  * The MoEFCC SOP for proponents is written around drawing the lease in
    Google Earth Pro and exporting KML.
  * State directorates hand out boundary-pillar coordinates that are turned
    into KML before anybody looks at them.

So the gap between "this platform can measure a lease" and "this platform has
ever seen a real lease" was a file format.

WHAT IT DELIBERATELY DOES NOT DO. It does not reproject: KML is WGS84
longitude/latitude by definition (OGC 12-007r2), so a KML whose numbers are
not degrees is a broken file, and `ingest.py` already rejects out-of-range
coordinates rather than guessing. It does not read NetworkLinks -- a boundary
that arrives by reference to a server somebody else controls is not a
boundary you can put under a notice. It does not merge overlapping placemarks.

ALTITUDE IS DROPPED, AND THAT IS NOT A LOSS. KML tuples are lon,lat[,alt],
and Google Earth writes a 0 altitude on everything traced on the ground. The
ring is a ground extent; carrying a third ordinate into a 2-D area
calculation only invites something downstream to average it.

HOLES ARE READ AND THEN IGNORED, VISIBLY. A lease polygon can legitimately
have an interior exclusion -- a temple, a road reserve, a hamlet carved out.
`ingest.py` measures the EXTERIOR ring only, so a lease with a hole is
measured larger than it is. This reader reports `has_holes` on every feature
that has one, so the caller can refuse it rather than quietly over-measure
somebody's sanctioned area.
"""

import pathlib
import re
import zipfile
from xml.etree import ElementTree as ET

KML_NS = "{http://www.opengis.net/kml/2.2}"
# Files in the wild carry 2.0, 2.1 and Google's own namespace. Matching on the
# local tag name rather than a fixed namespace is the only thing that reads
# all of them, and a KML that parses everywhere except here is a support call.
_LOCAL = re.compile(r"^(?:\{[^}]*\})?(.*)$")


def _tag(el):
    return _LOCAL.match(el.tag).group(1)


def _find(el, name):
    for child in el:
        if _tag(child) == name:
            return child
    return None


def _findall(el, name):
    return [c for c in el if _tag(c) == name]


def _iter(el, name):
    for child in el.iter():
        if _tag(child) == name:
            yield child


def _text(el, name, default=None):
    c = _find(el, name)
    return (c.text or "").strip() if c is not None and c.text else default


def parse_coordinates(text):
    """
    A KML <coordinates> body into [[lon, lat], ...].

    Tuples are whitespace separated and ordinates comma separated, and real
    files use every kind of whitespace including newlines inside a tuple run.
    Altitude is dropped; see the module docstring.
    """
    ring = []
    for tok in (text or "").replace("\n", " ").replace("\t", " ").split():
        parts = tok.split(",")
        if len(parts) < 2:
            continue
        try:
            lon, lat = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        ring.append([lon, lat])
    return ring


def _polygon(el):
    """(exterior ring, number of interior rings) from a <Polygon>."""
    outer = _find(el, "outerBoundaryIs")
    if outer is None:
        return None, 0
    lr = _find(outer, "LinearRing")
    if lr is None:
        return None, 0
    ring = parse_coordinates(_text(lr, "coordinates", ""))
    if len(ring) >= 3 and ring[0] != ring[-1]:
        ring.append(ring[0])
    holes = len(_findall(el, "innerBoundaryIs"))
    return (ring if len(ring) >= 4 else None), holes


def _geometry(placemark):
    """
    Polygon or MultiPolygon, plus how many interior rings were dropped.

    Points and LineStrings are skipped rather than coerced: a lease boundary
    that arrived as a single point is not a boundary, and inventing a buffer
    around it would put a fabricated extent under an enforcement finding.
    """
    polys, holes = [], 0
    for poly in _iter(placemark, "Polygon"):
        ring, h = _polygon(poly)
        holes += h
        if ring:
            polys.append([ring])
    if not polys:
        return None, 0
    if len(polys) == 1:
        return {"type": "Polygon", "coordinates": polys[0]}, holes
    return {"type": "MultiPolygon", "coordinates": polys}, holes


def _properties(placemark):
    """
    Everything the file says about this placemark, flattened.

    Three shapes appear in real files and all three are read: <SimpleData
    name=..> inside a SchemaData (what ogr2ogr and ArcGIS write), <Data
    name=..><value> (what Google Earth writes), and the bare <name> and
    <description>. Later keys do not overwrite earlier ones, so a schema field
    is not silently replaced by a description with the same label.
    """
    props = {}
    name = _text(placemark, "name")
    if name:
        props["name"] = name
    desc = _text(placemark, "description")
    if desc:
        props["description"] = desc

    for sd in _iter(placemark, "SimpleData"):
        key = sd.get("name")
        if key and key not in props:
            props[key] = (sd.text or "").strip()
    for d in _iter(placemark, "Data"):
        key = d.get("name")
        if not key or key in props:
            continue
        v = _find(d, "value")
        props[key] = (v.text or "").strip() if v is not None and v.text else ""
    return props


def read(path):
    """
    (features, report). Features are GeoJSON, ready for ingest.py.

    The report is part of the deliverable, not diagnostics: a KML with 40
    placemarks of which 9 are the study-area outline, the access road and a
    北 arrow should not look like 40 leases.
    """
    path = pathlib.Path(path)
    raw = _read_bytes(path)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise ValueError(f"{path.name} is not parseable XML: {e}") from e

    features, skipped = [], []
    for i, pm in enumerate(_iter(root, "Placemark")):
        geom, holes = _geometry(pm)
        props = _properties(pm)
        label = props.get("name") or f"placemark #{i + 1}"
        if geom is None:
            skipped.append({"id": label,
                            "reason": "no polygon in this placemark"})
            continue
        if holes:
            # Surfaced, never silently dropped: ingest.py measures the
            # exterior ring, so a lease with an exclusion inside it is
            # measured larger than it was granted.
            props["has_holes"] = holes
        features.append({
            "id": props.get("name") or f"{path.stem}#{i + 1}",
            "type": "Feature",
            "geometry": geom,
            "properties": props,
        })

    report = {
        "file": path.name,
        "placemarks": len(features) + len(skipped),
        "polygons": len(features),
        "skipped": skipped,
        "with_holes": sum(1 for f in features
                          if f["properties"].get("has_holes")),
        "field_names": sorted({k for f in features for k in f["properties"]}),
    }
    return features, report


def _read_bytes(path):
    """KML, or the doc.kml inside a KMZ. A KMZ is just a zip and arrives often."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".kml")]
            if not names:
                raise ValueError(f"{path.name} is a KMZ with no .kml inside")
            # doc.kml by convention; otherwise the first, which is what every
            # reader does and what the writer intended.
            pick = next((n for n in names
                         if n.lower().endswith("doc.kml")), names[0])
            return z.read(pick)
    data = path.read_bytes()
    # Government exports are routinely UTF-8 with a BOM, and ElementTree
    # refuses those outright with "XML or text declaration not at start".
    return data[3:] if data[:3] == b"\xef\xbb\xbf" else data
