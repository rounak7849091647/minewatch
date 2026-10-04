"""
Static checks on the PostGIS API, for a machine with no PostGIS on it.

WHY THIS EXISTS. `api/main.py` is the only path to the real database and it
has never been executed here -- there is no Postgres, no Docker, no psycopg.
Everything the project has actually verified ran through the preview server,
which is a Shapely re-implementation of the same contract. That leaves the
production API as a large body of unexecuted code, and unexecuted code is
where the divergence hides: the OGC endpoints and the pit analytics existed on
the demo path for a while and not on this one at all.

This cannot prove the SQL runs. It proves three things that are cheap to check
and expensive to get wrong:

  1. Every route the preview server serves has a counterpart in the API, and
     the other way round. A missing route is exactly how the two builds drifted
     apart before.
  2. Every schema-qualified table and every column named in the API's SQL
     actually exists in db/01_schema.sql. Typos and stale column names -- the
     `gcv_min` that broke the static export for weeks -- die here.
  3. The shared modules really are shared: the catalogue, the scorer and the
     volume arithmetic are imported by both backends rather than reimplemented.

Run it in CI. It exits non-zero on any failure.
"""

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
API = ROOT / "api" / "main.py"
PREVIEW = ROOT / "data" / "preview_server.py"
SCHEMA = ROOT / "db" / "01_schema.sql"
# The enforcement tables arrived with the write side and live in their own
# file, applied after 04_security.sql. Reading only 01 would report every
# one of them as a table the API invents.
# Every schema file applied after 01, by glob rather than by name. Naming
# them individually is how governance.notification came to be reported as a
# table that does not exist the day db/08_notifications.sql added it -- the
# same failure mode the preview route extractor had, one file along.
SCHEMA_EXTRA = tuple(sorted((ROOT / "db").glob("0[2-9]_*.sql")))

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        if detail:
            for line in str(detail).splitlines():
                print(f"         {line}")
        failures.append(name)


# --------------------------------------------------------------------------
# Schema model
# --------------------------------------------------------------------------
def schema_objects(sql: str):
    tables: dict[str, set[str]] = {}
    # `IF NOT EXISTS` is optional and was not matched, so a table
    # declared with it read as a table that does not exist.
    for m in re.finditer(
            r"CREATE TABLE (?:IF NOT EXISTS )?(\w+\.\w+)\s*\((.*?)\n\);",
            sql, re.S):
        cols = set()
        for line in m.group(2).splitlines():
            line = line.strip()
            if not line or line.startswith(("--", "CHECK", "UNIQUE", "PRIMARY",
                                            "FOREIGN", "CONSTRAINT")):
                continue
            c = re.match(r"(\w+)\s+\w", line)
            if c:
                cols.add(c.group(1))
        tables[m.group(1)] = cols

    # Views need their columns too. Leaving them unmodelled is how the notice
    # generator came to filter `WHERE ratio > 1.3` against a view whose column
    # is actually `ratio_surveyed_to_accounted` -- the query was valid SQL
    # against a table that existed, so every check passed and the ground simply
    # never produced a notice. Column aliases are what a view exposes, so the
    # `AS name` at the end of each select item is what gets collected.
    views: dict[str, set[str]] = {}
    view_re = "CREATE OR REPLACE VIEW " + r"(\w+\.\w+)" + " AS(.*?);"
    for m in re.finditer(view_re, sql, re.S):
        body = m.group(2)
        # `AS name` is what a view actually exposes; a bare column carried
        # through unaliased is picked up by the second pattern.
        # Every identifier the body mentions, not only the AS aliases.
        # Aliases alone missed unaliased passthroughs like `b.mine_id`,
        # and the check then reported 38 columns as absent that were
        # plainly there. Over-collecting is the right side to err on: a
        # name genuinely absent from the whole body -- `ratio`, where the
        # view exposes `ratio_surveyed_to_accounted` -- is still caught,
        # and nothing legitimate is flagged.
        cols = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", body))
        views[m.group(1)] = cols
    return tables, views


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def api_routes(src: str) -> set[str]:
    """
    "METHOD /path" rather than just the path. Writes arrived on both backends
    at once and a set of bare paths would call a GET on one and a POST on the
    other a match -- which is precisely the drift this file exists to catch.
    """
    out = set()
    for m in re.finditer(r'@app\.(get|post)\("([^"]+)"', src):
        out.add(f"{m.group(1).upper()} {normalise(m.group(2))}")
    return out


def _unregex(pat: str) -> str:
    """
    Any capturing group is a path parameter. Deliberately generic: the earlier
    per-pattern list stopped matching the moment a route used a character
    class it did not know, and a pattern that stops matching makes every check
    below vacuous.
    """
    return re.sub(r"\([^)]*\)", "{id}", pat).replace("\\.", ".")


def preview_routes(src: str) -> set[str]:
    out = set()
    # GET: the dispatch table, then the regex-matched ones in route().
    # Any dotted dispatch target, not a list of the ones that existed when
    # this was written: naming them individually is how /storage/status came
    # to be invisible here the day it was added.
    for m in re.finditer(r'f"\{B\}(/[^"]*)": [A-Za-z_][\w.]*\.', src):
        out.add(f"GET {normalise('/api/v1' + m.group(1))}")

    body = src.split("def do_POST", 1)
    get_src, post_src = body[0], (body[1] if len(body) > 1 else "")

    for m in re.finditer(r'rf"\{B\}(/[^"]+)", p\)', get_src):
        out.add(f"GET {normalise('/api/v1' + _unregex(m.group(1)))}")

    # POST: an equality test or a regex, inside do_POST only.
    for m in re.finditer(r'p == f"\{B\}(/[^"]*)"', post_src):
        out.add(f"POST {normalise('/api/v1' + m.group(1))}")
    for m in re.finditer(r'rf"\{B\}(/[^"]+)", p\)', post_src):
        out.add(f"POST {normalise('/api/v1' + _unregex(m.group(1)))}")
    return out


def normalise(path: str) -> str:
    """Collapse parameter names so {mine_id} and {id} compare equal."""
    path = re.sub(r"\{[^}]+\}", "{id}", path)
    return path.rstrip("/") or "/"


def main() -> int:
    api_src = API.read_text(encoding="utf-8")
    prev_src = PREVIEW.read_text(encoding="utf-8")
    schema_sql = "\n".join([SCHEMA.read_text(encoding="utf-8")]
                          + [p.read_text(encoding="utf-8")
                             for p in SCHEMA_EXTRA if p.exists()])
    tables, views = schema_objects(schema_sql)

    print("MineWatch — static checks on the PostGIS API\n")
    print(f"  schema: {len(tables)} tables, {len(views)} views\n")

    # ---- 0. the inputs actually parsed -----------------------------------
    #
    # Every check below is a set difference, and a set difference against an
    # empty set is empty -- which reads as "no problems found". So if a pattern
    # here stops matching, this file becomes an expensive way to print PASSED.
    # That is not hypothetical: validate_seed.py was checking nothing at all
    # for spatial.ore_seam because the table had been renamed under it, and it
    # reported ok. These guards make an empty extraction a failure, so the next
    # refactor that outruns a pattern says so instead of going quiet.
    check(f"schema parsed ({len(tables)} tables, {len(views)} views)",
          len(tables) > 20 and len(views) > 5,
          "the CREATE TABLE / CREATE VIEW patterns matched almost nothing - "
          "01_schema.sql changed shape and every check below is now vacuous")

    # ---- 1. route parity -------------------------------------------------
    a, p = api_routes(api_src), preview_routes(prev_src)
    check(f"routes were extracted ({len(a)} API / {len(p)} preview)",
          len(a) > 40 and len(p) > 40,
          "the @app.get / preview route patterns matched almost nothing, so "
          "'route parity' below compares two empty sets and cannot fail")
    only_preview = sorted(p - a)
    only_api = sorted(a - p)
    check(f"route parity ({len(a)} API / {len(p)} preview)",
          not only_preview and not only_api,
          ("only on the preview server: " + ", ".join(only_preview) + "\n"
           if only_preview else "")
          + ("only on the PostGIS API: " + ", ".join(only_api)
             if only_api else ""))

    # ---- 2. every table referenced exists --------------------------------
    known = set(tables) | set(views)
    # `(?!\s*\()` keeps set-returning functions out of the table list. A
    # SELECT ... FROM enforcement.verify_audit_chain() reads exactly like a
    # table reference, and reporting it as a table that does not exist would
    # be a permanent false failure with no fix but deleting the check.
    # The `\b` is load-bearing. Without it the engine satisfies the lookahead
    # by giving back a character, so `enforcement.case` matches as
    # `enforcement.cas` and is reported as a table that does not exist.
    refs = set(re.findall(r"(?:FROM|JOIN|INTO|UPDATE)\s+(\w+\.\w+)\b(?!\s*\()",
                          api_src))
    unknown = sorted(r for r in refs if r not in known)
    check(f"table references were found ({len(refs)} distinct)",
          len(refs) > 20,
          "the FROM/JOIN/INTO pattern matched almost nothing in api/main.py, "
          "so the existence check below has nothing to verify")
    check(f"tables referenced by the API exist ({len(refs)} distinct)",
          not unknown, "unknown: " + ", ".join(unknown))

    # ---- 3. catalogue columns exist --------------------------------------
    sys.path.insert(0, str(ROOT / "api"))
    import ogc  # noqa: E402

    bad_cols = []
    for c in ogc.COLLECTIONS:
        t = c["table"]
        if t not in tables:
            bad_cols.append(f"{c['id']}: table {t} not in schema")
            continue
        for col in c["props"] + [c["id_col"]]:
            if col not in tables[t]:
                bad_cols.append(f"{c['id']}: {t} has no column {col}")
        if c["sql_where"]:
            for tok in re.findall(r"\b([a-z_]+)\b", c["sql_where"]):
                if tok not in tables[t] and tok not in ("and", "or", "not",
                                                        "true", "false"):
                    bad_cols.append(f"{c['id']}: filter names {tok}, "
                                    f"not a column of {t}")
    check(f"OGC catalogue columns exist ({len(ogc.COLLECTIONS)} collections)",
          not bad_cols, "\n".join(bad_cols))

    # ---- 3b. the notice grounds filter on columns that exist -------------
    #
    # Scoped deliberately to _finding_for(). A general scan of every WHERE
    # clause in the file was tried first and could not be made quiet: SQL
    # functions, view names and truncated words all read as column
    # references to a regex, and a check that fails on a clean tree gets
    # switched off by the first person it inconveniences, after which it
    # protects nothing.
    #
    # This is where the bug class actually lives. Each ground selects from
    # one view and filters it, and `ratio` against a view exposing
    # `ratio_surveyed_to_accounted` was valid SQL over an existing view
    # that silently matched nothing -- so no notice could ever be drafted
    # on that ground, and every other check passed.
    ff = re.search(r'def _finding_for\(.*?(?=\n@app|\ndef )', api_src, re.S)
    view_col_bad = []
    if ff:
        body = re.sub(chr(34) + r'\s*\n\s*' + chr(34), ' ', ff.group(0))
        for m in re.finditer(r"FROM\s+(\w+\.\w+)\s+WHERE\s+([^\"]+)", body):
            vname, clause = m.group(1), m.group(2)
            if vname not in views or not views[vname]:
                continue
            for tok in re.findall(r"([A-Za-z_][A-Za-z0-9_]{2,})\s*(?=[<>=])",
                                  clause):
                if tok not in views[vname]:
                    view_col_bad.append(
                        vname + " has no column " + tok)
    # Renaming _finding_for() would leave `ff` None, skip the loop entirely and
    # still print ok -- switching off the one check the comment above calls the
    # place the bug class actually lives.
    check("the notice-grounds check found _finding_for()",
          ff is not None,
          "api/main.py no longer defines _finding_for(), so the grounds check "
          "examined nothing - repoint the pattern at its new name")
    check("notice grounds filter on columns that exist",
          not view_col_bad, chr(10).join(sorted(set(view_col_bad))))

    # ---- 4. shared modules are actually shared ---------------------------
    for mod, why in (("ogc", "the OGC/STAC catalogue"),
                     ("prospectivity", "the prospectivity scorer"),
                     ("volumetry", "the pit volume arithmetic"),
                     ("streetview", "the 360 panorama catalogue")):
        in_api = re.search(rf"^import {mod}\b", api_src, re.M) is not None
        in_prev = re.search(rf"^import {mod}\b", prev_src, re.M) is not None
        check(f"{why} is imported by both backends", in_api and in_prev,
              f"api/main.py: {in_api}   data/preview_server.py: {in_prev}")

    # ---- 4b. one grade band per value, the same one on both backends -----
    #
    # Adjacent notified bands share an edge. A lookup that does not say which
    # band owns the edge answers by accident -- BETWEEN matched both, a sorted
    # list answered "lower", an unsorted one "upper" -- and real PostGIS
    # flagged an honestly declared mine for royalty short-levy because of it.
    # The rule is api/grades.py: the band the value does not exceed.
    import grades  # noqa: E402
    edge = [{"code": "SG-4.2+", "quality_min": 4.2, "quality_max": 4.5},
            {"code": "SG-4.0", "quality_min": 4.0, "quality_max": 4.2}]
    rule_ok = (
        grades.band_for(4.2, edge)["code"] == "SG-4.0"
        and grades.band_for(4.2, list(reversed(edge)))["code"] == "SG-4.0"
        and grades.band_for(4.3, edge)["code"] == "SG-4.2+"
        and grades.band_for(3.9, edge) is None
    )
    check("grade band rule: an edge value is in the band it does not exceed",
          rule_ok, "api/grades.band_for gave a different answer at or near an edge")

    # The SQL has to say the same thing: every band lookup ordered so the
    # lowest quality_max wins. Checked in the API and the schema's views.
    unordered = []
    for label, text in (("api/main.py", api_src), ("db/01_schema.sql", schema_sql)):
        for m in re.finditer(r"BETWEEN\s+\w*\.?quality_min\s+AND\s+\w*\.?quality_max", text):
            tail = text[m.end():m.end() + 400]
            if not re.search(r"ORDER\s+BY\s+\w*\.?quality_max\s+ASC", tail):
                line = text.count("\n", 0, m.start()) + 1
                unordered.append(f"{label}:{line}")
    band_lookups = len(re.findall(r"BETWEEN\s+\w*\.?quality_min", api_src + schema_sql))
    check(f"SQL grade band lookups choose one band ({band_lookups} found)",
          band_lookups > 0 and not unordered,
          ("no band lookups found - the pattern no longer matches the SQL"
           if band_lookups == 0 else
           "BETWEEN on a grade band without ORDER BY quality_max ASC: "
           + ", ".join(unordered)))

    # ---- 4c. every table GeoServer publishes exists ----------------------
    #
    # The init script's datastore points at the spatial schema, and GeoServer
    # reads a feature type naming a table that is not there as a request to
    # create one -- it refuses with "no attributes were specified". The script
    # still named spatial.coal_seam, renamed to ore_seam in the multi-mineral
    # migration, and the only thing that noticed was a ten-minute Docker job.
    gs_src = (ROOT / "geoserver" / "init-geoserver.sh").read_text(encoding="utf-8")
    gs_schema = re.search(r'"@key\\":\\"schema\\",\s*\\"\$\\":\\"(\w+)', gs_src)
    gs_schema = gs_schema.group(1) if gs_schema else "spatial"
    layers = re.findall(r'^publish\s+"(\w+)"', gs_src, re.M)
    missing_layers = [t for t in layers
                      if f"{gs_schema}.{t}" not in tables and f"{gs_schema}.{t}" not in views]
    check(f"every layer GeoServer publishes is a table in {gs_schema} ({len(layers)} layers)",
          len(layers) > 3 and not missing_layers,
          ("no publish lines found - the pattern no longer matches init-geoserver.sh"
           if len(layers) <= 3 else
           "not in db/01_schema.sql: " + ", ".join(f"{gs_schema}.{t}" for t in missing_layers)))

    # ---- 5. no second implementation of the volume ----------------------
    # The whole point of importing volumetry is that neither backend does the
    # arithmetic itself. A stray ST_Volume or a hand-rolled prism here would
    # reintroduce exactly the drift the module exists to prevent.
    check("the API does not reimplement the volume in SQL",
          "ST_Volume" not in api_src and "ST_3DArea" not in api_src)

    # ---- 6. parameterised SQL -------------------------------------------
    # Column names in the OGC item query come from the catalogue; values must
    # never be formatted into the statement.
    risky = re.findall(r'f"""[^"]*?(?:WHERE|AND)[^"]*?=\s*\{(?!c\[)[^}]+\}',
                       api_src, re.S)
    check("no request value is interpolated into SQL", not risky,
          "\n".join(risky[:3]))

    print()
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print("PASSED - the two backends offer the same surface, and every "
          "identifier the API names exists.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
