#!/usr/bin/env python3
"""
Does the catalogue describe things that exist?

    python data/check_catalogue.py                              # the wiring
    python data/check_catalogue.py --base http://127.0.0.1:8000 # and the links

WHY A CATALOGUE IS WORTH CHECKING AT ALL. It is the one endpoint whose entire
job is to point at other endpoints, so a broken record is not a broken record
-- it is a harvester, or an evaluator, discovering that this platform
advertises things it does not serve. A link that 404s is worse than an absent
record, because an absent record costs a question and a dead one costs trust.

WHAT THE WIRING HALF COMPARES. The map layers are named in three places: the
publish() calls in geoserver/init-geoserver.sh, WMS_LAYERS in api/main.py and
WMS_LAYERS in data/preview_server.py. The first is the only one that actually
publishes anything; the other two describe it. They are compared here rather
than trusted to a comment.

WHAT THE LIVE HALF DOES. Walks every link in every record and requires 200.
Links into /geoserver are skipped -- that is a different service, and this
check must not fail because somebody has not run init-geoserver.sh.
"""

import argparse
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

import ogc                                                  # noqa: E402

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


def wiring():
    print("MineWatch - catalogue wiring\n")
    sh = (ROOT / "geoserver" / "init-geoserver.sh").read_text(encoding="utf-8")
    main = (ROOT / "api" / "main.py").read_text(encoding="utf-8")
    preview = (ROOT / "data" / "preview_server.py").read_text(encoding="utf-8")

    published = tuple(re.findall(r'^publish\s+"([a-z_]+)"', sh, re.M))
    check(f"geoserver/init-geoserver.sh publishes layers ({len(published)})",
          len(published) >= 5,
          "the publish() pattern matched almost nothing, so the comparison "
          "below is vacuous")

    def listed(src, where):
        m = re.search(r"WMS_LAYERS = \(([^)]*)\)", src)
        check(f"{where} names the layers", bool(m))
        return tuple(re.findall(r'"([a-z_]+)"', m.group(1))) if m else ()

    for src, where in ((main, "api/main.py"),
                       (preview, "data/preview_server.py")):
        names = listed(src, where)
        check(f"{where} matches what GeoServer publishes",
              sorted(names) == sorted(published),
              f"only published: {sorted(set(published) - set(names))}\n"
              f"only listed:    {sorted(set(names) - set(published))}")

    # ---- the records themselves, built without a server ----------------
    recs = ogc.records("/api/v1",
                       exports=[("mines", "mine boundaries", ["gpkg", "csv"]),
                                ("demands", "royalty demands", ["csv", "xlsx"])],
                       wms_layers=published)
    check(f"records are produced ({len(recs)})", len(recs) > 10, len(recs))

    ids = [r["id"] for r in recs]
    check("every record id is unique", len(ids) == len(set(ids)),
          [i for i in ids if ids.count(i) > 1])
    check("one record per feature collection, and none missing",
          all(f"features-{c['id']}" in ids for c in ogc.COLLECTIONS),
          [c["id"] for c in ogc.COLLECTIONS
           if f"features-{c['id']}" not in ids])
    check("one record per published map layer",
          all(f"wms-{l}" in ids for l in published),
          [l for l in published if f"wms-{l}" not in ids])

    for r in recs:
        p = r["properties"]
        if not (p.get("title") and p.get("description")):
            check("every record has a title and a description", False, r["id"])
            break
    else:
        check("every record has a title and a description", True)

    check("every record carries links", all(r["links"] for r in recs),
          [r["id"] for r in recs if not r["links"]])
    check("every record states the data is synthetic",
          all("ynthetic" in (r["properties"]["rights"] or "") for r in recs),
          "a catalogue is the first thing a harvester reads and the last "
          "thing a human does; the provenance has to ride on the record")
    check("records declare a type a client can filter on",
          {r["properties"]["type"] for r in recs} <= {"dataset", "service"},
          sorted({r["properties"]["type"] for r in recs}))

    check("the conformance classes are OGC API - Records, not CSW",
          any("ogcapi-records" in c for c in ogc.RECORDS_CONFORMANCE)
          and all("csw" not in c.lower() for c in ogc.RECORDS_CONFORMANCE),
          ogc.RECORDS_CONFORMANCE)
    landing = ogc.records_landing("/api/v1")
    rels = {l["rel"] for l in landing["links"]}
    check("the landing page links to conformance and data",
          {"self", "conformance", "data"} <= rels, sorted(rels))


TOKEN = ""


def live(base):
    print(f"\nMineWatch - catalogue links, against {base}\n")
    base = base.rstrip("/")

    def fetch(path):
        url = path if path.startswith("http") else base + path
        req = urllib.request.Request(url)
        if TOKEN:
            req.add_header("Authorization", f"Bearer {TOKEN}")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                # Only JSON is parsed. Half the links in this catalogue point
                # at a CSV, a GeoPackage or a KML, and decoding every response
                # as JSON reported each of them broken -- the check failing on
                # exports that resolve perfectly well, which is the one way a
                # link checker can be worse than none.
                ctype = r.headers.get("Content-Type", "")
                body = r.read()
                if "json" in ctype:
                    return r.status, json.loads(body)
                return r.status, None
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception as e:                              # noqa: BLE001
            return f"ERR {type(e).__name__}", None

    status, doc = fetch("/api/v1/ogc/records/collections/minewatch/items"
                        "?limit=500")
    check("the catalogue answers", status == 200, status)
    if doc is None:
        return
    recs = doc.get("features") or []
    check(f"it carries records ({len(recs)})", len(recs) > 10,
          "a catalogue with nothing in it advertises nothing")
    check("numberMatched agrees with what was returned",
          doc.get("numberMatched") == len(recs),
          f"{doc.get('numberMatched')} vs {len(recs)}")

    broken, walked, skipped = [], 0, 0
    for r in recs:
        for link in r["links"]:
            href = link["href"]
            if href.startswith("/geoserver"):
                skipped += 1          # a different service; see the header
                continue
            walked += 1
            s, _b = fetch(href)
            if s != 200:
                broken.append(f"{r['id']} [{link['rel']}] {href} -> {s}")
    check(f"every link into this service resolves ({walked} walked, "
          f"{skipped} GeoServer links skipped)", not broken,
          "\n".join(broken[:10]))

    s, one = fetch(f"/api/v1/ogc/records/collections/minewatch/items/"
                   f"{recs[0]['id']}")
    check("a single record can be fetched by id", s == 200 and one is not None,
          s)
    s, _ = fetch("/api/v1/ogc/records/collections/minewatch/items/nope")
    check("an unknown record is 404, not an empty 200", s == 404, s)
    s, _ = fetch("/api/v1/ogc/records/collections/not-a-catalogue")
    check("an unknown catalogue is 404", s == 404, s)
    s, filt = fetch("/api/v1/ogc/records/collections/minewatch/items"
                    "?type=service")
    check("filtering by type narrows the result",
          s == 200 and filt and 0 < filt["numberMatched"] < len(recs),
          filt.get("numberMatched") if filt else s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", help="a running API, e.g. http://127.0.0.1:8000")
    ap.add_argument("--token", default="",
                    help="bearer token, when the API is behind the gateway")
    args = ap.parse_args()
    global TOKEN
    TOKEN = args.token
    wiring()
    if args.base:
        live(args.base)
    print()
    if checks < 14:
        print(f"FAILED - only {checks} checks ran")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. The catalogue describes things that "
          f"exist" + (", and every link to them resolves." if args.base else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
