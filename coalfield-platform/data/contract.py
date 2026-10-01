#!/usr/bin/env python3
"""
The frozen API contract: export it, and check a backend against it.

    python data/contract.py export --base http://127.0.0.1:8000   # write contract/openapi.json
    python data/contract.py check                                  # routes and parameters, no server
    python data/contract.py check --base http://127.0.0.1:8000     # ...and every response's shape

WHY. The platform plan rebuilds this API in Spring Boot, endpoint by endpoint,
and lets the gateway hand a route over only when the new service matches. That
needs a contract precise enough to build against. FastAPI's own OpenAPI
document is not one: it lists all 83 routes and their parameters, but not one
operation declares what it returns -- every 200 is `"schema": {}`, because the
handlers return plain dicts. A team building to that document would be guessing
every response.

WHAT GETS FROZEN.
  * routes, methods and parameters, straight from FastAPI;
  * the shape of every JSON response -- keys, types, nesting -- observed from
    a running backend and written into the same document as JSON Schema.

WHAT "OBSERVED" MEANS, AND ITS LIMITS. Shapes are inferred from real responses
over the demo dataset, and each one is marked `x-shape-source: observed`. A
key present in every sampled row is required; one seen only sometimes is
optional. Null is accepted anywhere, because a field that happens never to be
null in 140 invented mines can certainly be null in real data, and a contract
that failed on it would be enforcing a coincidence. Integers and decimals are
one "number" type for the same reason. What it does enforce is structure:
the keys a client reads, their types, and how they nest -- which is what a
second implementation actually gets wrong.

The document is committed, so a diff shows exactly when the contract moved.
Changing it is deliberate: re-export, review the diff, commit.
"""

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import tlsopt                                              # noqa: E402
CONTRACT = ROOT / "contract" / "openapi.json"
sys.path.insert(0, str(HERE))
import check_api_live as live  # noqa: E402  (its sample arguments and ids)

# JSON routes that answer with something other than a document shape, or
# that take a free parameter the samples below do not exercise.
NOT_SHAPED = {"/api/v1/streetview/image/{name}"}


# ---------------------------------------------------------------- shapes
def _type(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    return "object"


def infer(values):
    """One JSON Schema describing every sample in `values`."""
    types = {_type(v) for v in values} - {"null"}
    schema = {}
    if not types:
        return {}                      # only nulls seen: say nothing
    if len(types) > 1:
        schema["type"] = sorted(types)
        return schema                  # mixed scalars: record the set, no deeper
    t = types.pop()
    schema["type"] = t
    if t == "object":
        objs = [v for v in values if isinstance(v, dict)]
        keys = sorted({k for o in objs for k in o})
        props = {}
        for k in keys:
            if k == "coordinates":
                # GeoJSON coordinates nest to a depth set by the geometry type:
                # a Point is [x, y], a Polygon [[[x, y], ...]], a MultiPolygon
                # one level more. One inferred shape across mixed geometries is
                # wrong for all but one of them, so the contract states only
                # that it is an array. The first export got this wrong and
                # failed the unchanged API on its own imported boundaries.
                props[k] = {"type": "array"}
            else:
                props[k] = infer([o[k] for o in objs if k in o])
        schema["properties"] = props
        # Required means present in every row -- every row, not a sample. An
        # earlier version inferred from the first 500 items, which can call a
        # key required that row 501 does not have.
        req = [k for k in keys if all(k in o for o in objs)]
        if req:
            schema["required"] = req
    elif t == "array":
        items = [i for v in values if isinstance(v, list) for i in v]
        schema["items"] = infer(items) if items else {}
    return schema


def conforms(value, schema, path="$"):
    """Problems with `value` against an observed schema. Null always passes."""
    if value is None or not schema:
        return []
    want = schema.get("type")
    got = _type(value)
    if want is not None:
        allowed = want if isinstance(want, list) else [want]
        if got not in allowed:
            return [f"{path}: expected {'/'.join(allowed)}, got {got}"]
    out = []
    if got == "object":
        for k in schema.get("required", []):
            if k not in value:
                out.append(f"{path}: missing key '{k}'")
        props = schema.get("properties", {})
        for k, v in value.items():
            if k in props:
                out.extend(conforms(v, props[k], f"{path}.{k}"))
    elif got == "array" and schema.get("items"):
        for i, item in enumerate(value[:200]):
            out.extend(conforms(item, schema["items"], f"{path}[{i}]"))
    return out


# ---------------------------------------------------------------- routes
def fastapi_spec():
    sys.path.insert(0, str(ROOT / "api"))
    import main  # noqa: E402
    return main.app.openapi()


def signature(spec):
    """Route -> method -> sorted parameter tuples. The static part of the contract."""
    out = {}
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            params = sorted(
                (p["name"], p["in"], bool(p.get("required")),
                 json.dumps(p.get("schema", {}).get("type")))
                for p in op.get("parameters", []))
            out.setdefault(path, {})[method] = params
    return out


def template_for(url_path, templates):
    """
    Match a concrete sample path to its OpenAPI template.

    An exact route wins over a parameterised one, so /mines/suggest is never
    read as /mines/{mine_id}; among parameterised matches, the one with the
    fewest parameters is the most specific.
    """
    if url_path in templates:
        return url_path
    hits = []
    for t in templates:
        rx = "^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(t)) + "$"
        if re.match(rx, url_path):
            hits.append((t.count("{"), t))
    return min(hits)[1] if hits else None


def samples(base=None, timeout=180):
    """
    Concrete URLs, relative to /api/v1: the ones the live checker already
    knows work, plus two whose ids have to come from the data itself -- a
    show-cause notice needs a ground that actually has a finding, and a STAC
    item needs an id that exists. Taking both from the running backend keeps
    them right when the seed is regenerated.
    """
    out = [r + live.ARGS.get(r, "") for r in live.routes_from_preview()] + live.EXTRA
    if base:
        try:
            mine = fetch(base, "/spatial/analysis/pit-beyond", timeout)[0]["mine_id"]
            out.append(f"/notices/pit_beyond/{mine}")
        except Exception:                                  # noqa: BLE001
            pass
        try:
            item = fetch(base, "/ogc/stac/collections/change-detection/items?limit=1",
                         timeout)["features"][0]["id"]
            out.append(f"/ogc/stac/collections/change-detection/items/{item}")
        except Exception:                                  # noqa: BLE001
            pass
    return out


TOKEN = None



def fetch(base, rel, timeout):
    """
    One request, carrying the bearer token when there is one.

    WHY THE TOKEN MATTERS HERE. Without it this tool could only ever check a
    deployment with authentication switched off, which is no deployment worth
    checking. Run against the real stack every route returned 401 and the
    contract was reported as broken -- a scary result that meant only that
    nobody had signed in. The token is a bearer credential: it is passed on
    the command line for CI, never logged, and never written into
    contract/openapi.json.
    """
    req = urllib.request.Request(base.rstrip("/") + "/api/v1" + rel)
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    opened = (urllib.request.urlopen(req, timeout=timeout,
                                     context=SSL_CONTEXT)
              if SSL_CONTEXT is not None
              else urllib.request.urlopen(req, timeout=timeout))
    with opened as r:
        ctype = r.headers.get("Content-Type", "")
        body = r.read()
    if "json" not in ctype:
        return None
    return json.loads(body)


# ---------------------------------------------------------------- commands
def export(args):
    spec = fastapi_spec()
    templates = list(spec["paths"])
    observed = {}
    unmatched = []
    for rel in samples(args.base, args.timeout):
        full = "/api/v1" + rel.split("?")[0]
        t = template_for(full, templates)
        if not t or t in NOT_SHAPED:
            unmatched.append(rel)
            continue
        body = fetch(args.base, rel, args.timeout)
        if body is not None:
            observed.setdefault(t, []).append(body)

    shaped = 0
    for t, bodies in observed.items():
        op = spec["paths"][t].get("get")
        if not op:
            continue
        content = op.setdefault("responses", {}).setdefault("200", {}) \
                    .setdefault("content", {}).setdefault("application/json", {})
        content["schema"] = infer(bodies)
        content["x-shape-source"] = "observed"
        shaped += 1

    spec["info"]["x-contract"] = {
        "frozen-from": "api/main.py (FastAPI) with response shapes observed from a running backend",
        "shape-rules": "keys in every sample are required; null accepted anywhere; integer and decimal are one number type",
        "regenerate": "python data/contract.py export --base <url>",
    }
    CONTRACT.parent.mkdir(exist_ok=True)
    CONTRACT.write_text(json.dumps(spec, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    total = sum(len(v) for v in spec["paths"].values())
    print(f"wrote {CONTRACT.relative_to(ROOT)}")
    print(f"  operations          {total}")
    print(f"  with a response shape {shaped}")
    unshaped = sorted(t for t in spec["paths"] if t not in observed)
    print(f"  without one         {len(unshaped)}")
    for t in unshaped:
        print(f"      {t}")
    return 0


def check(args):
    failures = []
    if not CONTRACT.exists():
        print("no frozen contract - run: python data/contract.py export --base <url>")
        return 1
    frozen = json.loads(CONTRACT.read_text(encoding="utf-8"))
    now = fastapi_spec()

    fs, ns = signature(frozen), signature(now)
    added = sorted(set(ns) - set(fs))
    removed = sorted(set(fs) - set(ns))
    changed = sorted(p for p in set(fs) & set(ns) if fs[p] != ns[p])
    ok = len(fs) > 40 and not (added or removed or changed)
    print(f"  {'ok  ' if ok else 'FAIL'} routes and parameters match the frozen contract ({len(ns)} routes)")
    for label, items in (("added", added), ("removed", removed), ("changed", changed)):
        for p in items:
            print(f"         {label}: {p}")
    if not ok:
        failures.append("routes")

    if args.base:
        templates = list(frozen["paths"])
        checked, problems = 0, {}
        unauthorised = []
        for rel in samples(args.base, args.timeout):
            full = "/api/v1" + rel.split("?")[0]
            t = template_for(full, templates)
            if not t or t in NOT_SHAPED:
                continue
            schema = (frozen["paths"][t].get("get", {}).get("responses", {})
                      .get("200", {}).get("content", {}).get("application/json", {})
                      .get("schema"))
            if not schema:
                continue
            try:
                body = fetch(args.base, rel, args.timeout)
            except urllib.error.HTTPError as e:
                # A 401 is not drift. This check takes minutes against a real
                # stack and a Keycloak access token lasts five, so a long run
                # expires partway through and every remaining route answers
                # 401 -- which was reported as "82 drifted", sending the
                # reader looking for a contract change that never happened.
                if e.code in (401, 403):
                    unauthorised.append(rel)
                else:
                    problems[rel] = [f"request failed: {e}"]
                continue
            except Exception as e:                         # noqa: BLE001
                problems[rel] = [f"request failed: {e}"]
                continue
            if body is None:
                continue
            checked += 1
            p = conforms(body, schema)
            if p:
                # One line per distinct problem, with list indices folded, so
                # "missing key 'id'" on 400 cells is one line and a second
                # missing key further down is not hidden behind the first
                # four repeats. The first CI run truncated exactly that way.
                problems[rel] = sorted({re.sub(r"\[\d+\]", "[]", x) for x in p})
        if unauthorised:
            print(f"  FAIL {len(unauthorised)} route(s) answered 401/403 - the "
                  f"token is missing, invalid, or expired mid-run")
            print(f"         a Keycloak access token lasts 5 minutes and this "
                  f"check takes longer; fetch one immediately before running "
                  f"it, or raise the realm's token lifespan")
            print(f"         first: {', '.join(unauthorised[:4])}")
            return 1

        # Checking nothing is not a pass. The guard the rest of the ladder has.
        ok = checked > 40 and not problems
        print(f"  {'ok  ' if ok else 'FAIL'} responses match the frozen shapes ({checked} checked, {len(problems)} drifted)")
        if checked <= 40:
            print(f"         only {checked} responses had a shape to check against")
        for rel, p in sorted(problems.items()):
            print(f"         {rel}")
            for line in p:
                print(f"             {line}")
        if not ok:
            failures.append("shapes")

    print()
    if failures:
        print("FAILED - the API no longer matches the frozen contract.")
        print("If the change is intended: re-export, review the diff, commit.")
        return 1
    print("PASSED - the API matches the frozen contract.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("export", "check"):
        s = sub.add_parser(name)
        s.add_argument("--base", required=(name == "export"))
        s.add_argument("--timeout", type=int, default=180)
        tlsopt.add_arguments(s)
        s.add_argument("--token", help="bearer token for a secured "
                                       "deployment; without one every route "
                                       "answers 401 and the contract reads "
                                       "as broken")
    args = ap.parse_args()
    global TOKEN, SSL_CONTEXT
    TOKEN = args.token
    SSL_CONTEXT = tlsopt.context(args)
    return export(args) if args.cmd == "export" else check(args)


if __name__ == "__main__":
    sys.exit(main())
