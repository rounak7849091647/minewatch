"""
The lease importer has to refuse the right things.

Every case here is a defect that has actually appeared in a government
geospatial export: a lease number reused across two grants, an area typed in
acres into a hectares column, a status that is past its own expiry date, a
file that was never reprojected. A loader that accepted any of them would put
an indefensible boundary under an enforcement finding.

    python data/check_lease_ingest.py
"""

import math
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import ingest_leases as il                                      # noqa: E402

MAP = {"lease_id": "LEASE_NO", "lessee": "LESSEE_NM", "mineral": "MINERAL",
       "area_ha": "AREA_HA", "status": "STATUS", "granted_on": "GRANT_DT",
       "expires_on": "EXPIRY_DT", "district": "DISTRICT"}

FAILURES = []


def tmp_kml(text):
    d = pathlib.Path(tempfile.mkdtemp()) / "boundary.kml"
    d.write_text(text, encoding="utf-8")
    return d


def _refuses_bad_xml(mod, path):
    try:
        mod.read(path)
        return False
    except ValueError:
        return True


def square(lon, lat, area_ha):
    """
    A closed ring enclosing `area_ha` on the ground. Sized in metres and then
    converted, because a square in degrees is a rectangle in hectares and the
    area cross-check is exactly what these tests are about.
    """
    side_m = math.sqrt(area_ha * 10000.0)
    dlon = side_m / (111320.0 * math.cos(math.radians(lat)))
    dlat = side_m / 110574.0
    return [[lon, lat], [lon + dlon, lat], [lon + dlon, lat + dlat],
            [lon, lat + dlat], [lon, lat]]


def feature(fid, ring, **props):
    base = {"LEASE_NO": f"TS/ML/{fid}", "LESSEE_NM": "Kakatiya Mining Ltd",
            "MINERAL": "Limestone", "AREA_HA": 123.0, "STATUS": "active",
            "GRANT_DT": "2015-04-01", "EXPIRY_DT": "2035-03-31",
            "DISTRICT": "Rangareddy"}
    base.update(props)
    return {"id": f"src/{fid}",
            "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": base}


def check(name, condition, detail=""):
    print(f"{'ok  ' if condition else 'FAIL'}  {name}"
          + (f"   {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(name)


def run():
    # 123 ha of real ground, declared as 123.0 ha, so the clean case is clean.
    good_ring = square(78.40, 17.30, 123.0)
    leases, rep = il.build_leases(
        [feature("0001", good_ring)], source="Test DGM", field_map=MAP)
    check("a complete record is accepted", len(leases) == 1, str(rep["reasons"]))
    if leases:
        l = leases[0]
        check("declared and measured areas are both kept",
              l["sanctioned_area_ha"] == 123.0 and l["measured_area_ha"] > 0)
        check("an agreeing polygon is not flagged", not l["area_mismatch"],
              f"delta {l.get('area_delta_pct')}%")
        check("the optional district is carried through",
              l.get("district") == "Rangareddy")

    def one(name, expect_reason, **props):
        ls, r = il.build_leases([feature("0002", good_ring, **props)],
                                source="Test DGM", field_map=MAP)
        got = list(r["reasons"])
        check(name, len(ls) == 0 and any(expect_reason in g for g in got),
              f"accepted={len(ls)} reasons={got}")

    one("a blank lessee is refused", "missing required", LESSEE_NM="")
    one("a missing expiry is refused", "missing required", EXPIRY_DT=None)
    one("an unknown status is refused", "unrecognised status", STATUS="live")
    one("an unparseable grant date is refused", "granted_on is not a date",
        GRANT_DT="April 2015")
    one("expiry before grant is refused", "not after granted_on",
        GRANT_DT="2035-04-01", EXPIRY_DT="2015-03-31")
    one("a non-numeric area is refused", "not a positive number",
        AREA_HA="approx 123")
    one("a zero area is refused", "not a positive number", AREA_HA=0)

    # Acres typed into a hectares column: 123 ha of ground declared as 304.
    ls, r = il.build_leases([feature("0003", good_ring, AREA_HA=304.0)],
                            source="Test DGM", field_map=MAP)
    check("an area in the wrong unit is flagged, not dropped",
          len(ls) == 1 and ls[0]["area_mismatch"] and r["area_mismatches"] == 1,
          f"accepted={len(ls)}")
    ls, r = il.build_leases([feature("0003", good_ring, AREA_HA=304.0)],
                            source="Test DGM", field_map=MAP, strict_area=True)
    check("--strict-area drops it instead", len(ls) == 0, str(r["reasons"]))

    # Two grants, same number. The second must not overwrite the first.
    dup = [feature("0004", good_ring, LEASE_NO="TS/ML/0044"),
           feature("0005", square(78.60, 17.40, 123.0),
                   LEASE_NO="TS/ML/0044")]
    ls, r = il.build_leases(dup, source="Test DGM", field_map=MAP)
    check("a reused lease number keeps the first and refuses the second",
          len(ls) == 1 and any("already in the register" in g
                               for g in r["reasons"]), str(r["reasons"]))

    # Projected coordinates (UTM metres) reaching the loader unconverted.
    utm = [[250000.0, 1900000.0], [251000.0, 1900000.0],
           [251000.0, 1901000.0], [250000.0, 1901000.0], [250000.0, 1900000.0]]
    ls, r = il.build_leases([feature("0006", utm)], source="Test DGM",
                            field_map=MAP)
    check("unprojected metres are refused at the geometry stage",
          len(ls) == 0 and any("outside the geographic range" in g
                               for g in r["geometry_stage"]["reasons"]),
          str(r["geometry_stage"]["reasons"]))

    # Active, but expired three years ago.
    ls, r = il.build_leases(
        [feature("0007", good_ring, GRANT_DT="2000-01-01",
                 EXPIRY_DT="2023-01-01")],
        source="Test DGM", field_map=MAP, today=il.dt.date(2026, 9, 29))
    check("a lease that is 'active' past its expiry is named",
          len(ls) == 1 and ls[0]["expired"] and r["active_but_expired"],
          str(r["active_but_expired"]))

    # ------------------------------------------------------------- KML
    # The format a Directorate export actually arrives in. These cases are
    # taken from a real forest-clearance KML downloaded from
    # forestsclearance.nic.in: a UTF-8 BOM, lon/lat/alt tuples, a land-use
    # plan rather than a single lease, and placemarks that are not polygons.
    import kml as K

    doc = ('﻿<?xml version="1.0" encoding="UTF-8"?>\n'
           '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
           '<Placemark><name>MEL Mining Lease for Diversion</name>'
           '<ExtendedData><SchemaData><SimpleData name="Area">22.30</SimpleData>'
           '</SchemaData></ExtendedData><Polygon><outerBoundaryIs><LinearRing>'
           '<coordinates>78.40,17.30,0 78.41,17.30,0 78.41,17.31,0 78.40,17.31,0'
           '</coordinates></LinearRing></outerBoundaryIs>'
           '<innerBoundaryIs><LinearRing><coordinates>'
           '78.402,17.302,0 78.404,17.302,0 78.404,17.304,0 78.402,17.302,0'
           '</coordinates></LinearRing></innerBoundaryIs></Polygon></Placemark>'
           '<Placemark><name>Area for Over Burden 7.70Ha</name><Polygon>'
           '<outerBoundaryIs><LinearRing><coordinates>'
           '78.42,17.30,0 78.43,17.30,0 78.43,17.31,0 78.42,17.30,0'
           '</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>'
           '<Placemark><name>Gollarahalli Sy.No.12</name>'
           '<Point><coordinates>78.40,17.30,0</coordinates></Point></Placemark>'
           '</Document></kml>')
    kpath = tmp_kml(doc)
    feats, rep = K.read(kpath)

    check("a KML with a UTF-8 BOM parses", len(feats) == 2, str(rep))
    check("a non-polygon placemark is skipped with a reason",
          len(rep["skipped"]) == 1
          and "Sy.No.12" in rep["skipped"][0]["id"], str(rep["skipped"]))
    check("altitude is dropped from lon,lat,alt tuples",
          all(len(pt) == 2
              for f in feats for pt in f["geometry"]["coordinates"][0]))
    check("an unclosed ring is closed",
          feats[0]["geometry"]["coordinates"][0][0]
          == feats[0]["geometry"]["coordinates"][0][-1])
    check("schema fields are carried through",
          feats[0]["properties"].get("Area") == "22.30")
    check("an interior ring is reported, not silently ignored",
          feats[0]["properties"].get("has_holes") == 1
          and rep["with_holes"] == 1,
          "ingest.py measures the exterior only, so a lease with an "
          "exclusion would be measured larger than it was granted")

    # The whole point of --placemark: this file is a land-use plan.
    lease_only = [f for f in feats
                  if "mining lease" in f["properties"]["name"].lower()]
    check("the lease can be picked out of a land-use plan",
          len(lease_only) == 1
          and "Over Burden" not in lease_only[0]["properties"]["name"])

    ls, r = il.build_leases(
        [{**lease_only[0], "id": "kml/1",
          "properties": {**lease_only[0]["properties"],
                         "LEASE_NO": "TS/ML/9001", "LESSEE_NM": "Real Lessee",
                         "MINERAL": "Coal", "AREA_HA": 123.0,
                         "STATUS": "active", "GRANT_DT": "2015-04-01",
                         "EXPIRY_DT": "2035-03-31"}}],
        source="Test DGM", field_map=MAP)
    check("a KML feature goes straight into the lease importer",
          len(ls) == 1 and ls[0]["lease_id"] == "TS/ML/9001", str(r["reasons"]))

    check("a KML that is not XML is refused clearly",
          _refuses_bad_xml(K, tmp_kml("this is not xml")))

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("lease importer: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
