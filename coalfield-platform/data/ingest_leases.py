"""
The authoritative lease register: the one boundary an enforcement finding may
be measured against.

WHY THIS IS SEPARATE FROM ingest.py. `ingest.py` brings in outlines of visible
workings -- OSM today, anything tomorrow -- and says plainly that they carry no
legal status. This does the opposite job. A lease boundary is the sanctioned
extent of a mineral concession, and a finding that says "you dug 36 ha outside
your lease" is only defensible if that line came from the grant. So this
importer refuses anything that cannot name its legal provenance, and it writes
to its own register that the OSM store never touches.

WHAT THE DEPARTMENT HAS TO SUPPLY. Geometry in EPSG:4326, plus these per
feature. There is no default for any of them; a missing one is a rejection
with a reason, not a null in the register:

    lease_id      the grant/lease number as the Directorate issues it
    lessee        the holder named on the grant
    mineral       the mineral(s) sanctioned
    area_ha       the sanctioned area as WRITTEN ON THE GRANT
    status        active | expired | surrendered | suspended
    granted_on    ISO date of grant
    expires_on    ISO date of expiry

THE AREA CROSS-CHECK, WHICH IS THE POINT OF THIS FILE. The grant states an
area in words and the polygon states one in coordinates, and in real registers
they disagree -- transcription, an old survey re-digitised, a boundary revised
without the paperwork following. Every downstream number depends on the
polygon, so a polygon that does not match its own grant is not usable evidence.
Records over the tolerance are kept but marked `area_mismatch`, and
`--strict-area` rejects them outright. Silence here would let a 12% error walk
into a show-cause notice.

WHAT IT DOES NOT DO. It does not reproject: a file that is not EPSG:4326 is a
rejection, because guessing a source CRS is how ground moves a kilometre
without anyone noticing. Convert first and keep the conversion in the record:

    ogr2ogr -t_srs EPSG:4326 leases.geojson LEASE_POLY.shp

Usage:

    python data/ingest_leases.py --features leases.geojson \\
        --source "Telangana DGM" \\
        --map lease_id=LEASE_NO,lessee=LESSEE_NM,mineral=MINERAL, \\
              area_ha=AREA_HA,status=STATUS,granted_on=GRANT_DT, \\
              expires_on=EXPIRY_DT

Writes data/lease_register.json.
"""

import argparse
import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import ingest as base                                            # noqa: E402

OUT = pathlib.Path(__file__).resolve().parent / "lease_register.json"

REQUIRED = ("lease_id", "lessee", "mineral", "declared_area_ha",
            "status", "granted_on", "expires_on")

# What the caller writes on the command line, before the rename above.
REQUIRED_PUBLIC = tuple("area_ha" if f == "declared_area_ha" else f
                        for f in REQUIRED)

STATUSES = {"active", "expired", "surrendered", "suspended"}

# A grant and its polygon rarely agree to the hectare. 5% is wide enough for
# honest re-digitising of an old survey and narrow enough that a transcription
# error or a revised boundary still shows up.
AREA_TOLERANCE_PCT = 5.0


def _date(value):
    if value in (None, ""):
        return None
    s = str(value).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return dt.date(*dt.datetime.strptime(s, fmt).timetuple()[:3]).isoformat()
        except ValueError:
            continue
    return None


def _float(value):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def build_leases(features, *, source, field_map, strict_area=False,
                 tolerance_pct=AREA_TOLERANCE_PCT, today=None,
                 authoritative=False):
    """
    Geometry through the same gate the synthetic set passes, then the legal
    fields. Returns (leases, report).
    """
    today = today or dt.date.today()

    # `area_ha` in base.ingest is measured from the ring. The grant's declared
    # figure travels under its own name so the two never merge; comparing them
    # is the whole point of this importer.
    field_map = dict(field_map or {})
    if "area_ha" in field_map:
        field_map["declared_area_ha"] = field_map.pop("area_ha")
    records, report = base.ingest(features, source=source, field_map=field_map)

    leases, rejected = [], []
    reasons = {}

    def reject(fid, why, detail=None):
        reasons[why] = reasons.get(why, 0) + 1
        rejected.append({"id": fid, "reason": why, "detail": detail})

    seen_ids = {}
    for rec in records:
        fid = rec["source_id"]

        missing = [("area_ha" if f == "declared_area_ha" else f)
                   for f in REQUIRED if rec.get(f) in (None, "")]
        if missing:
            reject(fid, "missing required lease fields", missing)
            continue

        lease_id = str(rec["lease_id"]).strip()
        if lease_id in seen_ids:
            reject(fid, "lease_id already in the register", lease_id)
            continue

        status = str(rec["status"]).strip().lower()
        if status not in STATUSES:
            reject(fid, "unrecognised status", rec["status"])
            continue

        granted, expires = _date(rec["granted_on"]), _date(rec["expires_on"])
        if not granted:
            reject(fid, "granted_on is not a date", rec["granted_on"])
            continue
        if not expires:
            reject(fid, "expires_on is not a date", rec["expires_on"])
            continue
        if expires <= granted:
            reject(fid, "expires_on is not after granted_on", [granted, expires])
            continue

        declared = _float(rec["declared_area_ha"])
        if declared is None or declared <= 0:
            reject(fid, "area_ha is not a positive number",
                   rec["declared_area_ha"])
            continue

        # base.ingest computes area into `area_ha`, and the field map has just
        # overwritten that with the grant's declared figure. Recompute from the
        # ring it accepted so the two are genuinely independent.
        measured = round(base._area_ha(rec["geometry"]["coordinates"][0]), 3)

        delta_pct = round(100.0 * (measured - declared) / declared, 2)
        mismatch = abs(delta_pct) > tolerance_pct
        if mismatch and strict_area:
            reject(fid, f"polygon area differs from the grant by more than "
                        f"{tolerance_pct}%", {"declared_ha": declared,
                                              "measured_ha": measured,
                                              "delta_pct": delta_pct})
            continue

        lease = {
            "source": source,
            "source_id": fid,
            "lease_id": lease_id,
            "lessee": str(rec["lessee"]).strip(),
            "mineral": str(rec["mineral"]).strip(),
            "status": status,
            "granted_on": granted,
            "expires_on": expires,
            "expired": expires < today.isoformat(),
            "sanctioned_area_ha": declared,
            "measured_area_ha": measured,
            "area_delta_pct": delta_pct,
            "area_mismatch": mismatch,
            "centroid": rec["centroid"],
            "geometry": rec["geometry"],
        }
        for extra in ("district", "state", "village"):
            if rec.get(extra):
                lease[extra] = str(rec[extra]).strip()

        seen_ids[lease_id] = fid
        leases.append(lease)

    # A lease whose expiry has passed but whose status still says active is a
    # register error worth naming, not a geometry problem. It stays in, flagged.
    stale = [l["lease_id"] for l in leases
             if l["status"] == "active" and l["expired"]]

    lease_report = {
        "source": source,
        "generated_on": today.isoformat(),
        # Whether these polygons are the sanctioned extents from the grant, or
        # outlines standing in for them. Nothing downstream can infer this from
        # the geometry, so it is asserted once here by whoever loaded the file
        # and carried with every finding that follows. `detect_leases.py`
        # refuses to say "beyond the sanctioned boundary" when it is false.
        "authoritative": bool(authoritative),
        "geometry_stage": report,
        "features_offered": report["features_offered"],
        "geometry_accepted": report["accepted"],
        "leases_accepted": len(leases),
        "rejected_at_lease_stage": len(rejected),
        "reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
        "examples": rejected[:12],
        "sanctioned_area_ha_total": round(
            sum(l["sanctioned_area_ha"] for l in leases), 1),
        "area_mismatches": sum(1 for l in leases if l["area_mismatch"]),
        "active_but_expired": stale,
        "rules": {
            "required_fields": list(REQUIRED_PUBLIC),
            "statuses": sorted(STATUSES),
            "area_tolerance_pct": tolerance_pct,
            "strict_area": strict_area,
            "crs": "EPSG:4326 - not reprojected, rejected if out of range",
        },
    }
    return leases, lease_report


def _parse_map(spec):
    field_map = {}
    for pair in spec.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "=" not in pair:
            sys.exit(f"--map entry is not out=SOURCE: {pair!r}")
        out, src = pair.split("=", 1)
        field_map[out.strip()] = src.strip()
    return field_map


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--features", required=True,
                    help="GeoJSON FeatureCollection, or a .kml/.kmz "
                         "(what PARIVESH and the state portals actually emit)")
    ap.add_argument("--placemark",
                    help="keep only placemarks whose name contains this "
                         "(case-insensitive). A forest-clearance KML holds "
                         "the lease AND its land-use components; without "
                         "this every dump and crusher pad becomes a lease.")
    ap.add_argument("--source", required=True,
                    help='who issued it, e.g. "Telangana DGM"')
    ap.add_argument("--map", required=True,
                    help="out=SOURCE pairs, comma separated")
    ap.add_argument("--strict-area", action="store_true",
                    help="reject rather than flag a polygon that disagrees "
                         "with its grant")
    ap.add_argument("--tolerance-pct", type=float, default=AREA_TOLERANCE_PCT)
    ap.add_argument("--authoritative", action="store_true",
                    help="assert that these polygons ARE the sanctioned "
                         "extents from the grants, not outlines standing in "
                         "for them. Only this unlocks enforcement findings.")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)

    src = pathlib.Path(args.features)
    if src.suffix.lower() in (".kml", ".kmz"):
        import kml as kml_reader
        features, kml_report = kml_reader.read(src)
        print(f"{src.name}: {kml_report['placemarks']} placemark(s), "
              f"{kml_report['polygons']} polygon(s)")
        for s in kml_report["skipped"]:
            print(f"    skipped {s['id']}: {s['reason']}")
        if kml_report["with_holes"]:
            print(f"    {kml_report['with_holes']} polygon(s) have interior "
                  f"rings, which are NOT measured - the area reported for "
                  f"those is the outer extent")
    else:
        doc = json.loads(src.read_text(encoding="utf-8"))
        features = doc.get("features") if isinstance(doc, dict) else doc
    if not features:
        sys.exit("no features in the input")

    if args.placemark:
        # A forest-clearance KML is a land-use plan, not a lease: one file
        # carries the lease boundary AND the overburden dump, the crusher
        # pad, the topsoil stack and the safety zone. Importing all of them
        # would invent six leases per mine, each overlapping the others.
        want = args.placemark.lower()
        features = [f for f in features
                    if want in str((f.get("properties") or {}).get("name", "")).lower()]
        print(f"    --placemark {args.placemark!r} keeps {len(features)}")
        if not features:
            sys.exit("no placemark matched; run without --placemark to list them")

    leases, report = build_leases(
        features, source=args.source, field_map=_parse_map(args.map),
        strict_area=args.strict_area, tolerance_pct=args.tolerance_pct,
        authoritative=args.authoritative)

    pathlib.Path(args.out).write_text(
        json.dumps({"report": report, "leases": leases}, indent=1),
        encoding="utf-8")

    print(f"offered  {report['features_offered']}")
    print(f"geometry {report['geometry_accepted']}")
    print(f"leases   {report['leases_accepted']}  "
          f"({report['sanctioned_area_ha_total']} ha sanctioned)")
    if report["reasons"]:
        print("rejected at the lease stage:")
        for why, n in report["reasons"].items():
            print(f"  {n:5d}  {why}")
    if report["area_mismatches"]:
        print(f"  {report['area_mismatches']} polygons disagree with their "
              f"grant by more than {args.tolerance_pct}% - flagged, not dropped")
    if report["active_but_expired"]:
        print(f"  {len(report['active_but_expired'])} leases are 'active' but "
              f"past expiry: {', '.join(report['active_but_expired'][:5])}")
    if not args.authoritative:
        print("  register is NOT marked authoritative: findings from it can "
              "say what changed, not that a boundary was breached")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
