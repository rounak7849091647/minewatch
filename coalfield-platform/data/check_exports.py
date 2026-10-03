#!/usr/bin/env python3
"""
Are the exported files the formats they claim to be?

    python data/check_exports.py

No database and no network. A writer that produces a file with the right
extension and the wrong insides fails in somebody else's software, days later,
with no way back to this platform -- a GeoPackage whose metadata tables are
missing opens in QGIS as a table with no map, and the reporter blames QGIS.

SO EVERY FORMAT IS READ BACK, BY SOMETHING THAT DID NOT WRITE IT:

  gpkg  opened with sqlite3 and checked against OGC GeoPackage 1.3 -- the
        application_id, the three metadata tables, and the geometry BLOB
        header. The geometry is decoded from WKB and compared to the
        coordinates that went in.
  kml   read back with data/kml.py, the reader this platform already uses for
        real lease boundaries from PARIVESH. If an export cannot be
        re-imported by the importer, it is not the dialect it claims.
  csv   parsed with csv.reader, header and row count checked, and the BOM
        asserted -- Excel on Windows reads a BOM-less UTF-8 CSV as cp1252 and
        turns every Telugu place name into mojibake.
"""

import csv
import io
import pathlib
import sqlite3
import struct
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
sys.path.insert(0, str(ROOT / "data"))

import exports as xp                                        # noqa: E402
import kml                                                  # noqa: E402

failures = []
checks = 0


def check(name, ok, detail=""):
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        failures.append(name)


RING = [[79.1, 18.1], [79.2, 18.1], [79.2, 18.2], [79.1, 18.2], [79.1, 18.1]]
FC = {"type": "FeatureCollection", "features": [
    {"type": "Feature",
     "properties": {"mine_code": "ABC/OC/0001", "mine_name": "Pedda Quarry",
                    "area_ha": 311.1, "status": None},
     "geometry": {"type": "Polygon", "coordinates": [RING]}},
    {"type": "Feature",
     "properties": {"mine_code": "ABC/OC/0002", "mine_name": "Chinna Adit"},
     "geometry": {"type": "Point", "coordinates": [80.0, 19.0]}},
]}


def read_wkb_polygon(blob):
    """The first ring of a polygon out of a GeoPackage BLOB."""
    assert blob[:2] == b"GP", "not a GeoPackage geometry"
    flags = blob[3]
    envelope_words = {0: 0, 1: 4, 2: 6, 3: 6, 4: 8}[(flags >> 1) & 0x07]
    at = 8 + envelope_words * 8
    (order, gtype) = struct.unpack_from("<BI", blob, at)
    at += 5
    if gtype != 3:
        return gtype, None
    (nrings,) = struct.unpack_from("<I", blob, at); at += 4
    (npts,) = struct.unpack_from("<I", blob, at); at += 4
    pts = [struct.unpack_from("<dd", blob, at + 16 * i) for i in range(npts)]
    return gtype, pts


def main():
    print("MineWatch - exports\n")
    tmp = pathlib.Path(tempfile.mkdtemp())

    # ---- 1. GeoPackage ------------------------------------------------
    path = tmp / "mines.gpkg"
    path.write_bytes(xp.to_gpkg(FC, table="mines"))
    db = sqlite3.connect(path)
    check("a GeoPackage carries the GPKG application_id",
          db.execute("PRAGMA application_id").fetchone()[0] == 0x47504B47,
          hex(db.execute("PRAGMA application_id").fetchone()[0]))
    check("and declares version 1.3",
          db.execute("PRAGMA user_version").fetchone()[0] == 10300)
    tables = {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ("gpkg_spatial_ref_sys", "gpkg_contents", "gpkg_geometry_columns"):
        check(f"{t} exists", t in tables,
              "without it a reader has no way to know what is in the file")
    row = db.execute("SELECT data_type, srs_id, min_x, max_y FROM gpkg_contents "
                     "WHERE table_name='mines'").fetchone()
    check("gpkg_contents describes the layer as features in EPSG:4326",
          row and row[0] == "features" and row[1] == 4326, row)
    check("and carries a bounding box that matches the data",
          row and abs(row[2] - 79.1) < 1e-9 and abs(row[3] - 19.0) < 1e-9,
          f"min_x={row[2]} max_y={row[3]}")
    gc = db.execute("SELECT column_name, srs_id FROM gpkg_geometry_columns "
                    "WHERE table_name='mines'").fetchone()
    check("gpkg_geometry_columns names the geometry column", gc == ("geom", 4326), gc)
    check("every feature was written",
          db.execute("SELECT count(*) FROM mines").fetchone()[0] == 2)
    check("attributes survived, including a null",
          db.execute("SELECT mine_code, status FROM mines "
                     "WHERE mine_code='ABC/OC/0001'").fetchone() == ("ABC/OC/0001", ""),
          db.execute("SELECT mine_code, status FROM mines LIMIT 1").fetchone())

    blob = db.execute("SELECT geom FROM mines WHERE mine_code='ABC/OC/0001'").fetchone()[0]
    check("the geometry BLOB has the GP header and the right SRS",
          blob[:2] == b"GP" and struct.unpack_from("<i", blob, 4)[0] == 4326,
          f"{blob[:8]!r}")
    gtype, pts = read_wkb_polygon(blob)
    check("the WKB decodes back to the ring that went in",
          gtype == 3 and pts is not None
          and all(abs(a - b) < 1e-9 and abs(c - d) < 1e-9
                  for (a, c), (b, d) in zip(pts, RING)),
          f"type={gtype} first={pts[0] if pts else None}")
    db.close()

    # ---- 2. KML, read back by this platform's own importer ------------
    kpath = tmp / "mines.kml"
    kpath.write_bytes(xp.to_kml(FC))
    feats, report = kml.read(kpath)
    check("the KML this platform writes is one it can read",
          report["placemarks"] == 2 and report["polygons"] == 1,
          f"placemarks={report['placemarks']} polygons={report['polygons']}")
    # data/kml.py is a LEASE BOUNDARY importer and reads polygons only, so it
    # skipping the point is correct behaviour, not a defect in the writer --
    # and it says which placemark and why, which is the part worth asserting.
    check("a non-polygon placemark is skipped with a stated reason",
          len(report["skipped"]) == 1
          and "polygon" in report["skipped"][0]["reason"],
          report["skipped"])
    poly = next((f for f in feats if f["geometry"]["type"] == "Polygon"), None)
    check("the polygon round-trips with identical coordinates",
          poly is not None
          and all(abs(a - b) < 1e-9 and abs(c - d) < 1e-9
                  for (a, c), (b, d) in zip(poly["geometry"]["coordinates"][0], RING)),
          poly["geometry"]["coordinates"][0][:2] if poly else None)
    check("and its attributes come back with it",
          poly and poly["properties"].get("mine_code") == "ABC/OC/0001",
          poly["properties"] if poly else None)

    # ---- 3. CSV --------------------------------------------------------
    body = xp.to_csv(xp.flatten(FC))
    check("a CSV starts with a BOM, so Excel reads it as UTF-8",
          body.startswith(b"\xef\xbb\xbf"), body[:6])
    rows = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
    check("the header names every column any row has",
          rows[0] == ["mine_code", "mine_name", "area_ha", "status", "geometry_wkt"],
          rows[0])
    check("there is one row per feature", len(rows) == 3, len(rows))
    check("the geometry rides as WKT",
          rows[1][-1].startswith("POLYGON ((79.1 18.1"), rows[1][-1][:40])
    check("a missing attribute is blank, not the word None",
          rows[2][3] == "", repr(rows[2][3]))

    # ---- 4. refusals ----------------------------------------------------
    try:
        xp.to_gpkg({"type": "FeatureCollection", "features": []})
        check("a GeoPackage with nothing to write is refused", False,
              "an empty file was produced")
    except xp.ExportError:
        check("a GeoPackage with nothing to write is refused", True)
    try:
        xp.wkt({"type": "GeometryCollection", "geometries": []})
        check("an unsupported geometry type is refused", False, "it was written")
    except xp.ExportError:
        check("an unsupported geometry type is refused", True)

    check("every format in FORMATS has a media type",
          all(f in xp.MEDIA for f in xp.FORMATS),
          sorted(set(xp.FORMATS) - set(xp.MEDIA)))
    check("the spatial-only formats are a subset of the formats",
          set(xp.SPATIAL_ONLY) < set(xp.FORMATS))

    print()
    if checks < 24:
        print(f"FAILED - only {checks} checks ran; this file should assert more")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. Every format was read back by something "
          f"that did not write it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
