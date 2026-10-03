"""
Getting the data back out, in the formats a department already uses.

WHY NOT JUST GeoJSON. The platform has served GeoJSON since the first week
and a GIS cell cannot do much with it. What they open is QGIS or ArcMap, what
they attach to a file is a spreadsheet, and what they send to a surveyor who
will walk the boundary is KML, because that is what opens on a phone. An
export surface that offers only the format the web client happens to use is a
platform you cannot get your own data out of.

WHAT IS HERE, AND WHY NOTHING WAS INSTALLED FOR IT:

  csv    stdlib. The geometry rides as WKT in a column, which QGIS imports
         directly and Excel leaves alone.
  xlsx   openpyxl, already present for reading bulk production returns.
  kml    hand-written, and deliberately in the dialect data/kml.py reads, so
         an export can be re-imported by this same platform -- the round trip
         is asserted in data/check_exports.py rather than assumed.
  gpkg   OGC GeoPackage 1.3, written with stdlib sqlite3. A GeoPackage IS a
         SQLite database with four metadata tables and a documented BLOB, so
         it needs no GDAL, no fiona and no 300 MB of wheels. One file, opens
         natively in QGIS, and it is an OGC standard, which the WMS/WFS story
         should have had a file-level counterpart to all along.

SHAPEFILE IS NOT HERE, on purpose. It is still what most Indian government
GIS exchanges use, so leaving it out is a real gap and is recorded as one --
but it needs a binary writer and a sidecar DBF with a 10-character field-name
limit and no null support, and GeoPackage is the format OGC published to
replace it. If a department requires .shp, the honest answer is one dependency
(pyshp) and a day, not a silent approximation.

NOTHING HERE REFORMATS NUMBERS. A tonnage is written as the figure the
database holds. Rounding on the way out is how two reports of the same
quarter come to disagree.
"""

import csv
import datetime as dt
import io
import os
import sqlite3
import struct
import tempfile
from decimal import Decimal
from xml.sax.saxutils import escape

FORMATS = ("csv", "xlsx", "kml", "gpkg", "geojson")

# Spatial formats cannot carry a row that has no geometry; tabular ones cannot
# carry geometry except as text. Asking for the wrong pair is a 400 with the
# reason, not an empty file.
SPATIAL_ONLY = ("kml", "gpkg")

MEDIA = {
    "csv":     "text/csv",
    "xlsx":    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "kml":     "application/vnd.google-earth.kml+xml",
    "gpkg":    "application/geopackage+sqlite3",
    "geojson": "application/geo+json",
}


class ExportError(Exception):
    """A combination of dataset and format that cannot be produced."""


def _scalar(v):
    """One cell, as text, without inventing precision."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return format(v, "f")
    return str(v)


# ------------------------------------------------------------------- WKT/WKB
def _rings(coords):
    return [[(float(x), float(y)) for x, y, *_ in ring] for ring in coords]


def wkt(geom):
    """WKT for the GeoJSON geometries this platform actually produces."""
    if not geom:
        return ""
    t = geom.get("type")
    c = geom.get("coordinates")
    if t == "Point":
        return f"POINT ({float(c[0])} {float(c[1])})"
    if t == "LineString":
        pts = ", ".join(f"{float(x)} {float(y)}" for x, y, *_ in c)
        return f"LINESTRING ({pts})"
    if t == "Polygon":
        rings = ", ".join(
            "(" + ", ".join(f"{x} {y}" for x, y in r) + ")" for r in _rings(c))
        return f"POLYGON ({rings})"
    if t == "MultiPolygon":
        polys = ", ".join(
            "(" + ", ".join(
                "(" + ", ".join(f"{x} {y}" for x, y in r) + ")"
                for r in _rings(p)) + ")" for p in c)
        return f"MULTIPOLYGON ({polys})"
    if t == "MultiLineString":
        lines = ", ".join(
            "(" + ", ".join(f"{float(x)} {float(y)}" for x, y, *_ in ls) + ")"
            for ls in c)
        return f"MULTILINESTRING ({lines})"
    if t == "MultiPoint":
        pts = ", ".join(f"({float(x)} {float(y)})" for x, y, *_ in c)
        return f"MULTIPOINT ({pts})"
    raise ExportError(f"geometry type {t!r} cannot be exported")


_WKB_TYPE = {"Point": 1, "LineString": 2, "Polygon": 3,
             "MultiPoint": 4, "MultiLineString": 5, "MultiPolygon": 6}


def _wkb_pts(pts):
    out = struct.pack("<I", len(pts))
    for x, y, *_ in pts:
        out += struct.pack("<dd", float(x), float(y))
    return out


def _wkb_poly(rings):
    out = struct.pack("<I", len(rings))
    for ring in rings:
        out += _wkb_pts(ring)
    return out


def wkb(geom):
    """Little-endian WKB. The body of a GeoPackage geometry BLOB."""
    t = geom.get("type")
    c = geom.get("coordinates")
    if t not in _WKB_TYPE:
        raise ExportError(f"geometry type {t!r} cannot be exported")
    head = struct.pack("<BI", 1, _WKB_TYPE[t])
    if t == "Point":
        return head + struct.pack("<dd", float(c[0]), float(c[1]))
    if t == "LineString":
        return head + _wkb_pts(c)
    if t == "Polygon":
        return head + _wkb_poly(c)
    if t == "MultiPoint":
        return head + struct.pack("<I", len(c)) + b"".join(
            struct.pack("<BI", 1, 1) + struct.pack("<dd", float(p[0]), float(p[1]))
            for p in c)
    if t == "MultiLineString":
        return head + struct.pack("<I", len(c)) + b"".join(
            struct.pack("<BI", 1, 2) + _wkb_pts(ls) for ls in c)
    # MultiPolygon
    return head + struct.pack("<I", len(c)) + b"".join(
        struct.pack("<BI", 1, 3) + _wkb_poly(p) for p in c)


def gpkg_blob(geom, srs_id=4326):
    """
    A GeoPackage geometry BLOB: the "GP" header, then WKB.

    Flags 0x01 is little-endian with NO envelope. An envelope is optional in
    the standard and writing one that disagrees with the geometry is worse
    than writing none -- readers trust it for spatial filtering.
    """
    header = b"GP" + struct.pack("<BB", 0, 0x01) + struct.pack("<i", srs_id)
    return header + wkb(geom)


# ------------------------------------------------------------------- writers
def _columns(rows):
    """Every key any row has, in first-seen order. A row missing one is blank."""
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def flatten(fc):
    """FeatureCollection -> rows, with the geometry as WKT in `geometry_wkt`."""
    rows = []
    for f in fc.get("features", []):
        row = dict(f.get("properties") or {})
        row["geometry_wkt"] = wkt(f.get("geometry"))
        rows.append(row)
    return rows


def to_csv(rows):
    cols = _columns(rows)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([_scalar(r.get(c)) for c in cols])
    # utf-8-sig: Excel on Windows reads a BOM-less UTF-8 CSV as cp1252 and
    # turns every Telugu place name into mojibake.
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx(rows, sheet="export"):
    try:
        from openpyxl import Workbook
    except ImportError:
        raise ExportError("this build cannot write .xlsx; openpyxl is not "
                          "installed. Export CSV instead.")
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31] or "export"
    cols = _columns(rows)
    ws.append(cols)
    for r in rows:
        ws.append([_scalar(r.get(c)) for c in cols])
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_kml(fc, name="MineWatch export", label_key=None):
    """
    KML in the dialect data/kml.py reads back.

    Placemark names come from whichever of a few obvious keys the layer has,
    because a KML whose placemarks are all called "Untitled" is one nobody can
    use on a phone at the boundary, which is the whole reason for the format.
    """
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"<name>{escape(str(name))}</name>"]
    for f in fc.get("features", []):
        props = f.get("properties") or {}
        geom = f.get("geometry")
        if not geom:
            continue
        label = None
        for k in ([label_key] if label_key else []) + [
                "mine_name", "name", "mine_code", "case_id", "id"]:
            if k and props.get(k) not in (None, ""):
                label = _scalar(props[k])
                break
        out.append("<Placemark>")
        out.append(f"<name>{escape(label or 'feature')}</name>")
        rows = "".join(
            f"<Data name=\"{escape(str(k))}\"><value>"
            f"{escape(_scalar(v))}</value></Data>" for k, v in props.items())
        out.append(f"<ExtendedData>{rows}</ExtendedData>")
        out.append(_kml_geometry(geom))
        out.append("</Placemark>")
    out.append("</Document></kml>")
    return "\n".join(out).encode("utf-8")


def _coords(pts):
    return " ".join(f"{float(x)},{float(y)}" for x, y, *_ in pts)


def _kml_polygon(rings):
    outer = (f"<outerBoundaryIs><LinearRing><coordinates>{_coords(rings[0])}"
             f"</coordinates></LinearRing></outerBoundaryIs>")
    inner = "".join(
        f"<innerBoundaryIs><LinearRing><coordinates>{_coords(r)}"
        f"</coordinates></LinearRing></innerBoundaryIs>" for r in rings[1:])
    return f"<Polygon>{outer}{inner}</Polygon>"


def _kml_geometry(geom):
    t, c = geom.get("type"), geom.get("coordinates")
    if t == "Point":
        return f"<Point><coordinates>{float(c[0])},{float(c[1])}</coordinates></Point>"
    if t == "LineString":
        return f"<LineString><coordinates>{_coords(c)}</coordinates></LineString>"
    if t == "Polygon":
        return _kml_polygon(c)
    if t == "MultiPolygon":
        return ("<MultiGeometry>"
                + "".join(_kml_polygon(p) for p in c) + "</MultiGeometry>")
    if t == "MultiLineString":
        return ("<MultiGeometry>" + "".join(
            f"<LineString><coordinates>{_coords(ls)}</coordinates></LineString>"
            for ls in c) + "</MultiGeometry>")
    if t == "MultiPoint":
        return ("<MultiGeometry>" + "".join(
            f"<Point><coordinates>{float(p[0])},{float(p[1])}</coordinates></Point>"
            for p in c) + "</MultiGeometry>")
    raise ExportError(f"geometry type {t!r} cannot be written to KML")


_GPKG_GEOM = {"Point": "POINT", "LineString": "LINESTRING",
              "Polygon": "POLYGON", "MultiPoint": "MULTIPOINT",
              "MultiLineString": "MULTILINESTRING",
              "MultiPolygon": "MULTIPOLYGON"}


def to_gpkg(fc, table="export", srs_id=4326):
    """
    An OGC GeoPackage 1.3, written with sqlite3 and nothing else.

    The four metadata tables are not optional decoration: a reader looks at
    gpkg_contents to find out what is in the file and at gpkg_geometry_columns
    to learn which column is geometry and in what SRS. A SQLite file with a
    blob column and neither of those opens as a table with no map.
    """
    features = [f for f in fc.get("features", []) if f.get("geometry")]
    if not features:
        raise ExportError("there is nothing with a geometry to write")

    types = {f["geometry"]["type"] for f in features}
    unknown = types - set(_GPKG_GEOM)
    if unknown:
        raise ExportError(f"geometry type(s) {sorted(unknown)} cannot be exported")
    geom_type = _GPKG_GEOM[next(iter(types))] if len(types) == 1 else "GEOMETRY"

    rows = [dict(f.get("properties") or {}) for f in features]
    cols = _columns(rows)

    fd, path = tempfile.mkstemp(suffix=".gpkg")
    os.close(fd)
    os.unlink(path)                      # sqlite3 wants to create it itself
    try:
        db = sqlite3.connect(path)
        db.execute("PRAGMA application_id = 1196444487")   # 'GPKG'
        db.execute("PRAGMA user_version = 10300")          # 1.3.0
        db.executescript("""
            CREATE TABLE gpkg_spatial_ref_sys (
                srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY,
                organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL,
                definition TEXT NOT NULL, description TEXT);
            CREATE TABLE gpkg_contents (
                table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL,
                identifier TEXT UNIQUE, description TEXT DEFAULT '',
                last_change DATETIME NOT NULL
                    DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
                srs_id INTEGER REFERENCES gpkg_spatial_ref_sys(srs_id));
            CREATE TABLE gpkg_geometry_columns (
                table_name TEXT NOT NULL, column_name TEXT NOT NULL,
                geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL,
                z TINYINT NOT NULL, m TINYINT NOT NULL,
                CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name));
        """)
        # The three rows the standard requires, plus WGS84.
        db.executemany(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)", [
                ("Undefined cartesian SRS", -1, "NONE", -1, "undefined", None),
                ("Undefined geographic SRS", 0, "NONE", 0, "undefined", None),
                ("WGS 84 geodetic", 4326, "EPSG", 4326,
                 'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,'
                 '298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",'
                 '0.0174532925199433],AUTHORITY["EPSG","4326"]]',
                 "longitude/latitude in degrees"),
            ])

        quoted = ", ".join(f'"{c}" TEXT' for c in cols)
        db.execute(f'CREATE TABLE "{table}" (fid INTEGER PRIMARY KEY AUTOINCREMENT, '
                   f'geom BLOB{"," if cols else ""} {quoted})')
        placeholders = ", ".join(["?"] * (1 + len(cols)))
        xs, ys = [], []
        for f, row in zip(features, rows):
            geom = f["geometry"]
            db.execute(
                f'INSERT INTO "{table}" (geom{"," if cols else ""} '
                f'{", ".join(chr(34) + c + chr(34) for c in cols)}) '
                f"VALUES ({placeholders})",
                [gpkg_blob(geom, srs_id)] + [_scalar(row.get(c)) for c in cols])
            for x, y in _flat_coords(geom):
                xs.append(x); ys.append(y)

        db.execute(
            "INSERT INTO gpkg_contents (table_name, data_type, identifier, "
            "min_x, min_y, max_x, max_y, srs_id) VALUES (?,?,?,?,?,?,?,?)",
            (table, "features", table, min(xs), min(ys), max(xs), max(ys), srs_id))
        db.execute("INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)",
                   (table, "geom", geom_type, srs_id, 0, 0))
        db.commit()
        db.close()
        with open(path, "rb") as fh:
            return fh.read()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _flat_coords(geom):
    """Every (x, y) in a geometry, for the bounding box gpkg_contents needs."""
    t, c = geom.get("type"), geom.get("coordinates")
    if t == "Point":
        yield float(c[0]), float(c[1])
    elif t in ("LineString", "MultiPoint"):
        for p in c:
            yield float(p[0]), float(p[1])
    elif t in ("Polygon", "MultiLineString"):
        for part in c:
            for p in part:
                yield float(p[0]), float(p[1])
    elif t == "MultiPolygon":
        for poly in c:
            for ring in poly:
                for p in ring:
                    yield float(p[0]), float(p[1])
