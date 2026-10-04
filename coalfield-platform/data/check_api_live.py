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
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))

import tlsopt                                              # noqa: E402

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

    # Routes that exist only on the PostGIS backend, so routes_from_preview()
    # cannot find them: it reads data/preview_server.py, and the preview has
    # no enforcement schema to serve. That gap is why four enforcement routes
    # answered 500 against a real database through two releases while every
    # check in the ladder stayed green -- the only test of the feature,
    # data/check_cases.py, exercises the file-backed store. Anything the
    # preview cannot reach has to be listed here by hand.
    "/enforcement/cases", "/enforcement/transitions", "/enforcement/audit",
    "/enforcement/audit/verify", "/enforcement/review-queue",
    "/storage/status", "/detector/calibration",
]

# Endpoints whose answer we can actually assert something about, rather than
# merely "it returned JSON". A 200 that returns an empty list because a join
# silently matched nothing is the failure mode this catches.
def _n(d):
    """Rows in a response, whether it is a bare list or a wrapped collection."""
    if isinstance(d, list):
        return len(d)
    if isinstance(d, dict):
        for k in ("features", "items", "collections"):
            if isinstance(d.get(k), list):
                return len(d[k])
    return -1


def _mines(d):
    """Distinct mines named by a result set."""
    rows = d if isinstance(d, list) else d.get("items", [])
    return len({r.get("mine_id") for r in rows if isinstance(r, dict)})


# The planted violations, asserted at their exact documented counts.
#
# These are not arbitrary fixtures. The generator is deterministic on a fixed
# seed precisely so that the mine flagged in the dry run is the mine flagged in
# the room, and README.md publishes each count as part of that contract. Two
# independent paths now have to agree on every one of them: validate_seed.py
# proves the geometry genuinely intersects, and this proves the API actually
# reports it. A change that breaks either shows up as a number, here, rather
# than as a blank table in front of an evaluator.
#
# If a count below changes, that is the check doing its job. Regenerating the
# data with a different seed or editing the generator is a decision a person
# makes deliberately -- and the counts in README.md have to move with it.
PLANTED = {
    "/spatial/analysis/overlap": 5,             # boundary conflict pairs
    "/spatial/analysis/overlap.geojson": 5,
    "/spatial/analysis/pit-beyond": 6,          # pits worked past the boundary
    "/spatial/analysis/pit-beyond.geojson": 6,
    "/spatial/analysis/dump-outside": 6,        # OB dumps outside the lease
    "/spatial/analysis/dump-outside.geojson": 6,
    "/spatial/analysis/subsidence-exposure": 4,  # habitation inside a zone
    "/analytics/stripping-anomalies": 7,        # stripping-ratio collapses
}

# Reference data whose size is a property of the dataset, not a coincidence.
FIXED = {
    "/ref/states": 3,
    "/ref/minerals": 10,
    "/ref/districts": 22,
    "/ref/roles": 5,
}

# Everything else that must simply not come back empty. A 200 carrying an empty
# list is the failure this whole file exists to catch, and until now it was
# caught on 11 endpoints out of 81 -- so a join that silently stopped matching
# would have been reported as a pass on the other 70.
NON_EMPTY = [
    "/mines", "/mines/suggest", "/worklist",
    "/ref/areas", "/ref/companies", "/ref/grades",
    "/analytics/pit-expansion", "/analytics/pit-volumetry",
    "/analytics/risk-watchlist", "/analytics/production-anomalies",
    "/analytics/volumetrics", "/analytics/expiring",
    "/analytics/clearance-expiry", "/analytics/despatch-reconciliation",
    "/analytics/change-alerts",
    "/documents/discrepancies",
    "/exploration/prospectivity",
    "/exploration/blocks.geojson", "/exploration/boreholes.geojson",
    "/spatial/mines.geojson", "/spatial/pits.geojson",
    "/spatial/dumps.geojson", "/spatial/subsidence.geojson",
    "/spatial/seams.geojson", "/spatial/imported.geojson",
    "/spatial/change.geojson", "/spatial/change-outside.geojson",
    "/spatial/real-change.geojson", "/spatial/real-sites.geojson",
    # Non-empty rather than an exact count: field photographs are added to
    # the synthetic set over time, so the number is supposed to grow.
    "/streetview/panoramas.geojson",
    "/spatial/analysis/forest-violation",
    "/spatial/analysis/forest-violation.geojson",
    "/spatial/analysis/proximity",
    "/spatial/reference/forest.geojson",
    "/spatial/boundary-versions/1.geojson",
    "/ogc/collections/mine-boundaries/items",
    "/ogc/collections/boreholes/items",
    "/ogc/stac/collections",
    "/ogc/stac/collections/change-detection/items",
    "/ogc/stac/search",
]

EXPECT = {
    "/health": lambda d: d.get("mines", 0) > 0,
    "/ogc/collections": lambda d: len(d.get("collections", [])) == 10,
    "/ogc/conformance": lambda d: len(d.get("conformsTo", [])) >= 3,
    # 40 analyses spread across the 8 mines the generator plants slippage on.
    "/analytics/grade-slippage": lambda d: _n(d) > 0 and _mines(d) == 8,
}
EXPECT.update({
    k: (lambda n: lambda d: _n(d) == n)(n) for k, n in PLANTED.items()
})
EXPECT.update({
    k: (lambda n: lambda d: _n(d) == n)(n) for k, n in FIXED.items()
})
EXPECT.update({k: (lambda d: _n(d) > 0) for k in NON_EMPTY})



# How many mines the SEED carries, so a scoped deployment can be told apart
# from a broken one. Counted from the seed file rather than assumed: "99 of
# 140" is a scope, "99 of 99" is not, and a hardcoded 140 would go stale.
def _seed_mine_count():
    try:
        sql = (ROOT / "db" / "02_seed.sql").read_text(encoding="utf-8")
        return sql.count("INSERT INTO mine_master.mine (")
    except OSError:
        return 0


def _scope_of(base):
    """/health's states_in_scope, or None on a backend that does not report it."""
    try:
        with open_url(base + "/health", 30) as r:
            h = json.loads(r.read())
    except Exception:                                      # noqa: BLE001
        return None
    s = (h or {}).get("states_in_scope") or {}
    if not s.get("states"):
        return None
    seed_mines = _seed_mine_count()
    return {"states": s["states"], "mines": s.get("mines") or 0,
            "seed_mines": seed_mines,
            "narrowed": bool(seed_mines and (s.get("mines") or 0) < seed_mines)}


def routes_from_preview():
    src = (ROOT / "data" / "preview_server.py").read_text(encoding="utf-8")
    return sorted(set(re.findall(r'f"\{B\}(/[^"]*)": A\.', src)))


# Set once in main(). Every urlopen below goes through open_url, so the token
# is attached in one place rather than at each of the five call sites -- four
# of which are the panorama checks, and one of those is a traversal attempt
# that has to carry the same identity as the request it is imitating.
TOKEN = ""



def open_url(url, timeout):
    req = urllib.request.Request(url)
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    if SSL_CONTEXT is not None:
        return urllib.request.urlopen(req, timeout=timeout,
                                      context=SSL_CONTEXT)
    return urllib.request.urlopen(req, timeout=timeout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--timeout", type=int, default=180)
    tlsopt.add_arguments(ap)
    ap.add_argument("--token", default="",
                    help="bearer token, for a base that goes through the gateway")
    args = ap.parse_args()
    global TOKEN, SSL_CONTEXT
    TOKEN = args.token
    SSL_CONTEXT = tlsopt.context(args)
    base = args.base.rstrip("/") + "/api/v1"

    # A deployment can be scoped to fewer states than the seed carries
    # (MINEWATCH_STATES; see preview_server.scope_seed). The planted counts
    # below were written against all three, so against a scoped deployment
    # they are upper bounds, not equalities -- a planted case in a state that
    # was deliberately left out is absent for a good reason.
    #
    # The check does NOT become vacuous: an endpoint must still return more
    # than zero rows, which is the failure this file exists to catch. Only the
    # exact number is relaxed, and only when /health says the scope is
    # narrower than the seed.
    scope = _scope_of(base)
    if scope and scope["narrowed"]:
        print(f"  scoped deployment: {', '.join(scope['states'])} "
              f"({scope['mines']} of {scope['seed_mines']} mines) - planted "
              f"counts are treated as upper bounds\n")
        for k, n in PLANTED.items():
            EXPECT[k] = (lambda n: lambda d: 0 < _n(d) <= n)(n)
        FIXED["/ref/states"] = len(scope["states"])
        for k, n in FIXED.items():
            EXPECT[k] = (lambda n: lambda d: 0 < _n(d) <= n)(n)

    targets = [r + ARGS.get(r, "") for r in routes_from_preview()] + EXTRA
    print(f"  {len(targets)} endpoints against {base}\n")

    ok = 0
    failures = []
    timings = []
    for t in targets:
        url = base + t
        started = time.monotonic()
        try:
            with open_url(url, timeout=args.timeout) as r:
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            timings.append((time.monotonic() - started, t))
            failures.append((t, f"HTTP {e.code} {e.reason}"))
            continue
        except Exception as e:                             # noqa: BLE001
            timings.append((time.monotonic() - started, t))
            failures.append((t, f"{type(e).__name__}: {str(e)[:110]}"))
            continue
        timings.append((time.monotonic() - started, t))

        bare = t.split("?")[0]
        check = EXPECT.get(bare)
        if check:
            try:
                if not check(body):
                    got = _n(body)
                    want = PLANTED.get(bare, FIXED.get(bare))
                    if want is not None:
                        why = (f"returned {got} rows, expected {want} - "
                               f"the planted case is not reaching the API")
                    elif got == 0:
                        why = ("returned 200 with an empty list - a join "
                               "matched nothing")
                    else:
                        why = f"returned 200 but the content is wrong (n={got})"
                    failures.append((t, why))
                    continue
            except Exception as e:                         # noqa: BLE001
                failures.append((t, f"assertion raised {type(e).__name__}: {e}"))
                continue
        ok += 1

    # ---- the panorama pictures themselves -------------------------------
    # Every route above is JSON. The image route is not, so the loop cannot
    # reach it -- and a catalogue that lists six panoramas the server then
    # fails to hand over is a viewer that opens onto a black box. Fetch one
    # for real, and prove a name that climbs out of the folder is refused.
    try:
        with open_url(base + "/streetview/panoramas.geojson",
                      timeout=args.timeout) as r:
            feats = json.loads(r.read()).get("features", [])
        if not feats:
            raise ValueError("catalogue is empty, so no picture could be fetched")
        url = base + "/streetview/image/" + feats[0]["properties"]["file"]
        with open_url(url, timeout=args.timeout) as r:
            ctype = r.headers.get("Content-Type", "")
            head = r.read(3)
        if not ctype.startswith("image/") or head[:2] != b"\xff\xd8":
            raise ValueError(f"served {ctype!r}, starting {head!r} - not a JPEG")
        try:
            open_url(base + "/streetview/image/..%2F..%2Fdb%2F02_seed.sql",
                     timeout=args.timeout)
            raise ValueError("a path climbing out of data/panoramas was served")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise ValueError(f"traversal attempt answered {e.code}, expected 404")
        ok += 1
    except Exception as e:                                 # noqa: BLE001
        failures.append(("/streetview/image/{name}", f"{type(e).__name__}: {e}"))

    # The slowest endpoints, reported every run. A district sweep once took
    # long enough to hit nginx's 60-second upstream timeout on the full stack
    # while passing here against the API directly, with no number anywhere
    # showing it was close. This does not fail the check; it makes the margin
    # visible before a proxy turns it into a 504.
    print("  slowest:")
    for secs, t in sorted(timings, reverse=True)[:5]:
        print(f"    {secs:7.2f} s  {t}")
    print()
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
