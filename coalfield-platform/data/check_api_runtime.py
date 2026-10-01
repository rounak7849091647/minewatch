"""
Execute every PostGIS API handler, without a PostgreSQL server.

WHY. `api/main.py` is 2,300 lines that had never run. The machine this was
built on has no Postgres and no Docker, so the only things standing between
that code and its first real request were static checks: route parity and
identifier existence. Neither of those executes a line.

WHAT THIS DOES. It replaces the two database primitives -- `fetch` and
`fetch_one` -- with stubs that record the SQL and hand back plausibly shaped
rows, then drives every route through FastAPI's TestClient. That runs the
actual handler bodies: the f-strings really interpolate, the response
dictionaries really assemble, the shared modules really get called. A
NameError, a bad format spec, a wrong key, a handler that returns something
FastAPI cannot serialise -- all of those die here instead of on the first
request after `docker compose up`.

It also solves a problem the pure-text SQL checker could not. Statements in
this file are f-strings with clause-sized holes in them (`{where}`,
`{_HARD_UNION}`), and guessing what belongs in the hole produced four false
failures. Capturing the SQL as the handler actually builds it needs no
guessing: what gets parsed is exactly what would have been sent.

WHAT IT STILL CANNOT DO. The stubs do not execute SQL, so nothing here proves
a join is correct, a column has the type the code assumes, or a query is fast.
That needs a real server, and .github/workflows/ci.yml starts one.
"""

import importlib
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

CAPTURED: list[tuple[str, tuple]] = []


class Row(dict):
    """
    A row that answers any column.

    Handlers index rows by name constantly. A plain empty dict would KeyError
    on the first access and the handler would never finish, which defeats the
    purpose -- the goal is to run the body to the end. Zero is the most useful
    default: it survives arithmetic, float(), comparisons and truthiness the
    way a count or a measurement would.
    """

    def __bool__(self):
        # A row was found. An empty dict is falsy, so every handler guarded by
        # `if not row: raise HTTPException(404)` answered 404 here and never
        # ran its body -- and 404 counts as a clean run, so nothing said so.
        # The sweep had never executed past its first query under this check.
        return True

    def __missing__(self, key):
        # _geojson() reads the aggregate as row["fc"]. A zero there meant any
        # handler that touched the collection it got back -- adding a verdict
        # to each block, a block_id to available ground -- died on
        # `int.get`, so this checker could not reach post-processing of a
        # layer at all. A one-feature collection whose properties are
        # themselves a Row runs those bodies to the end, like everything else.
        if key == "fc":
            return {"type": "FeatureCollection",
                    "features": [{"type": "Feature", "geometry": None,
                                  "properties": Row()}]}
        # Counts answer 1 rather than 0. The sweep now skips any cell whose
        # borehole count is zero before assessing it, so a stub that answered
        # every count with 0 made every cell "undrilled" and this checker
        # silently stopped running the assessment half of the loop.
        if key.startswith("n_"):
            return 1
        return 0


def _install_stubs(main):
    def fetch(sql, params=()):
        CAPTURED.append((sql, params))
        # One row rather than none: loops execute, and `fetch(...)[0]` does
        # not blow up on an empty list.
        return [Row()]

    def fetch_one(sql, params=()):
        CAPTURED.append((sql, params))
        return Row()

    main.fetch = fetch
    main.fetch_one = fetch_one


def _sample_args(path: str) -> str:
    """Fill path parameters with something plausible."""
    return (path
            .replace("{mine_id}", "1")
            .replace("{block_id}", "1")
            .replace("{doc_id}", "1")
            .replace("{layer_type}", "forest")
            .replace("{collection_id}", "boreholes")
            .replace("{feature_id}", "1")
            .replace("{item_id}", "change-1"))


def main() -> int:
    try:
        from fastapi.testclient import TestClient
    except ImportError:
        print("fastapi/httpx not installed - pip install fastapi httpx")
        return 1

    import main as api                                    # noqa: E402
    importlib.reload(api)
    _install_stubs(api)

    client = TestClient(api.app, raise_server_exceptions=False)

    routes = []
    for r in api.app.routes:
        methods = getattr(r, "methods", set())
        if "GET" in methods and getattr(r, "path", "").startswith("/api/"):
            routes.append(r.path)
    routes = sorted(set(routes))

    print(f"  driving {len(routes)} routes through the real handlers\n")

    # Discovering nothing is a failure, not a clean run. If the route filter
    # stops matching -- the /api/ prefix moves, or the app object changes shape
    # -- this loop iterates zero times, reports no failures and prints PASSED,
    # having executed none of the handlers it exists to execute. Same defect
    # class as validate_seed.py certifying a table that had been renamed out
    # from under it.
    failures = []
    if len(routes) < 40:
        failures.append(("<route discovery>",
                         f"only {len(routes)} GET routes found under /api/ - "
                         "the filter has stopped matching, so the handlers "
                         "below were never driven"))
    for path in routes:
        url = _sample_args(path)
        # STAC collections only exist under one id; use it where it matters.
        if "/stac/collections/" in url:
            url = url.replace("/boreholes", "/change-detection")
        try:
            resp = client.get(url)
        except Exception as e:                             # noqa: BLE001
            failures.append((path, f"{type(e).__name__}: {e}"))
            continue
        # 404 is a legitimate answer from a stubbed database; a 500 is not.
        if resp.status_code >= 500:
            body = resp.text[:300].replace("\n", " ")
            failures.append((path, f"HTTP {resp.status_code}: {body}"))

    ok = len(routes) - len(failures)
    print(f"  handlers executed cleanly : {ok}/{len(routes)}")
    print(f"  SQL statements captured   : {len(CAPTURED)}")

    # Capturing no SQL means the fetch/fetch_one stubs are no longer being
    # installed over the real ones, so the statements were never intercepted
    # and "0 invalid" is not a clean bill of health -- it is the check having
    # inspected nothing at all.
    if len(CAPTURED) < 50:
        failures.append(("<SQL capture>",
                         f"only {len(CAPTURED)} statements captured - the "
                         "fetch/fetch_one stubs are not intercepting queries, "
                         "so no SQL was actually checked"))

    # ---- parse the SQL the handlers actually built --------------------
    parse_fail = []
    try:
        import sqlglot
        from sqlglot.errors import ParseError
        seen = set()
        for sql, _params in CAPTURED:
            norm = sql.replace("%s", "NULL").strip().rstrip(";")
            if norm in seen:
                continue
            seen.add(norm)
            try:
                out = sqlglot.parse(norm, dialect="postgres")
                if not out or out[0] is None:
                    raise ParseError("parsed to nothing")
            except ParseError as e:
                parse_fail.append(
                    (norm.splitlines()[0][:70], str(e).splitlines()[0][:140]))
        print(f"  distinct SQL parsed       : {len(seen)}, "
              f"{len(parse_fail)} invalid")
    except ImportError:
        print("  sqlglot not installed - SQL grammar not checked")

    # ------------------------------------------------------------------
    # Every % in a statement must be a placeholder psycopg can finish reading.
    #
    # psycopg scans for %-placeholders whenever it is handed a parameter
    # sequence, and that scan does not skip SQL comments or string literals.
    # A stray % therefore raises "incomplete placeholder: '%'" at execute
    # time, from a line that looks like prose:
    #
    #     -- because "30% beyond the boundary" is the scale-free statement
    #
    # That one comment returned HTTP 500 from /analytics/risk-watchlist and
    # nothing local saw it, because the stubs here never reach psycopg. This
    # check reads the SQL the handlers actually built, which is the same text
    # psycopg would have scanned.
    #
    # api/main.py now passes None when there are no parameters, so a bare %
    # is only fatal in a statement that HAS parameters -- but it stays a trap
    # for whoever adds the first one, so every occurrence is reported.
    # ------------------------------------------------------------------
    import re as _re
    stray = []
    for sql, params in CAPTURED:
        # Strip the legitimate placeholders, then anything left is a literal.
        rest = _re.sub(r"%(s|\()", "", sql)
        rest = rest.replace("%%", "")
        for m in _re.finditer(r"%", rest):
            line = rest[:m.start()].count("\n") + 1
            snippet = rest.splitlines()[line - 1].strip()[:70]
            stray.append((bool(params), snippet))
            break
    if stray:
        fatal = [s for takes_params, s in stray if takes_params]
        print(f"\n  literal % in SQL          : {len(stray)} statement(s)"
              f", {len(fatal)} of them parameterised")
        for s in stray[:5]:
            failures.append(("literal % in a SQL statement", s[1]))
    else:
        print("\n  literal % in SQL          : none")

    # ------------------------------------------------------------------
    # Does the API import the way a DEPLOYMENT imports it?
    #
    # This file lives in data/, and Python puts a script's own directory at
    # sys.path[0] automatically. So every run of this checker has had data/ on
    # the path for free -- which is how `import watch` in api/main.py resolved
    # here and raised ModuleNotFoundError under uvicorn, where only api/ is on
    # the path. The whole API failed to start and every check still passed.
    #
    # A subprocess is the only honest way to ask: this process cannot unsee a
    # module it has already imported, and cannot remove data/ from a path it
    # is running out of.
    # ------------------------------------------------------------------
    import os
    import subprocess
    probe = (
        "import sys, os\n"
        "sys.path.insert(0, os.path.abspath('api'))\n"
        "import main\n"
        "print(len(main.app.routes))\n"
    )
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)          # inherit nothing
    r = subprocess.run([sys.executable, "-c", probe], cwd=str(ROOT), env=env,
                       capture_output=True, text=True)
    if r.returncode == 0:
        print(f"\n  imports as deployed       : ok, "
              f"{r.stdout.strip()} routes (only api/ on the path)")
    else:
        last = [l for l in r.stderr.strip().splitlines() if l.strip()]
        failures.append(("api/main.py imported with only api/ on sys.path",
                         last[-1] if last else "no output"))

    if failures or parse_fail:
        print()
        for path, why in failures:
            print(f"  FAIL {path}\n       {why}")
        for first, why in parse_fail:
            print(f"  BAD SQL {first}\n          {why}")
        print("\nFAILED")
        return 1

    print("\nPASSED - every handler runs and every statement it builds is "
          "valid PostgreSQL.")
    print("  (No SQL was executed. Joins, types and plans need a server - "
          "see .github/workflows/ci.yml)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
