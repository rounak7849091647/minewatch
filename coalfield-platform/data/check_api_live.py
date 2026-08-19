"""
Hit a running API and check every endpoint answers.

    python data/check_api_live.py                       # defaults to :8000
    python data/check_api_live.py --base http://api:8000

This is the step none of the other checks can be: it needs a server, and
therefore a database. `check_api_parity.py` proves the two backends offer the
same routes; `check_api_runtime.py` proves every handler runs and every
statement it builds is valid PostgreSQL. Neither executes a query. A join that
names the wrong column, a numeric that arrives as a string, a query that works
on one row and not on 140 -- those only surface against a real PostGIS, which
is what CI starts.

The route list is read from the preview server rather than hard-coded, so an
endpoint added there is automatically exercised here too and cannot be
forgotten.
"""

import argparse
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Endpoints that need arguments to mean anything.
ARGS = {
    "/spatial/analysis/buffer": "?mine_id=1&distance_m=1000",
    "/exploration/assess": "?lon=79.6&lat=18.4&radius_m=1500",
    "/exploration/sweep": "?district_id=12&cell_km=2",
    "/documents/search": "?q=lease",
    # suggest() declares q as required, so FastAPI answers 422 without it.
    # That is the API behaving correctly and the checker asking wrongly --
    # a 422 here was never an API fault.
    "/mines/suggest": "?q=ram",
    "/analytics/expiring": "?days=365",
    "/analytics/clearance-expiry": "?days=365",
}

# Parameterised routes, with ids that exist in the seed.
EXTRA = [
    "/mines/1", "/mines/1/pit-history", "/exploration/blocks/1", "/documents/1",
    "/spatial/reference/forest.geojson", "/spatial/boundary-versions/1.geojson",
    "/ogc/collections/mine-boundaries",
    "/ogc/collections/mine-boundaries/items?limit=5",
    "/ogc/collections/boreholes/items?bbox=79,17,82,20&limit=5",
    "/ogc/collections/working-pits/items/1",
    "/ogc/stac/collections/change-detection",
    "/ogc/stac/collections/change-detection/items?limit=3",
    "/ogc/stac/search?datetime=2020-01-01/2030-12-31",
]

# Endpoints whose answer we can actually assert something about, rather than
# merely "it returned JSON". A 200 that returns an empty list because a join
# silently matched nothing is the failure mode this catches.
EXPECT = {
    "/health": lambda d: d.get("mines", 0) > 0,
    "/ref/states": lambda d: len(d) == 3,
    "/ref/minerals": lambda d: len(d) == 10,
    "/mines": lambda d: len(d) > 0,
    "/spatial/analysis/pit-beyond": lambda d: len(d) > 0,
    "/spatial/analysis/overlap": lambda d: len(d) > 0,
    "/analytics/pit-expansion": lambda d: len(d) > 0,
    "/analytics/pit-volumetry": lambda d: len(d) > 0,
    "/exploration/prospectivity": lambda d: len(d) > 0,
    "/ogc/collections": lambda d: len(d.get("collections", [])) == 10,
    "/ogc/conformance": lambda d: len(d.get("conformsTo", [])) >= 3,
}


def routes_from_preview():
    src = (ROOT / "data" / "preview_server.py").read_text(encoding="utf-8")
    return sorted(set(re.findall(r'f"\{B\}(/[^"]*)": A\.', src)))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()
    base = args.base.rstrip("/") + "/api/v1"

    targets = [r + ARGS.get(r, "") for r in routes_from_preview()] + EXTRA
    print(f"  {len(targets)} endpoints against {base}\n")

    ok = 0
    failures = []
    for t in targets:
        url = base + t
        try:
            with urllib.request.urlopen(url, timeout=args.timeout) as r:
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            failures.append((t, f"HTTP {e.code} {e.reason}"))
            continue
        except Exception as e:                             # noqa: BLE001
            failures.append((t, f"{type(e).__name__}: {str(e)[:110]}"))
            continue

        bare = t.split("?")[0]
        check = EXPECT.get(bare)
        if check:
            try:
                if not check(body):
                    failures.append((t, "returned 200 but the content is "
                                        "empty or the wrong shape"))
                    continue
            except Exception as e:                         # noqa: BLE001
                failures.append((t, f"assertion raised {type(e).__name__}: {e}"))
                continue
        ok += 1

    print(f"  {ok} ok, {len(failures)} failed")
    for t, why in failures:
        print(f"    FAIL {t}\n         {why}")
    if failures:
        print("\nFAILED")
        return 1
    print(f"\nPASSED - {ok} endpoints answered, "
          f"{len(EXPECT)} of them content-checked.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
