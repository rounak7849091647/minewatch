#!/usr/bin/env python3
"""
Does login issue the right claims, and does the gateway verify them?

    python data/check_gateway.py --keycloak http://localhost:8081 --gateway http://localhost:8002

Runs in CI's stack job, after Keycloak and Kong are up and
data/configure_gateway.py has pushed the gateway configuration.

    python data/check_gateway.py --static-only

checks the realm file alone and needs nothing running. That half is in the
fast static job, because Keycloak refuses to start on a realm file it cannot
parse and the failure only surfaces four minutes into a Docker build.

WHAT IT PROVES

  * Each demo officer can log in, and their token carries the jurisdiction
    claims db/04_security.sql reads: mw_scope, mw_districts, mw_sensitive.
    A Field Officer's token says district 3 and no clearance for sensitive
    layers; an Executive's says every district, with clearance.
  * The gateway has the jwt plugin loaded, a real token reaches the API
    through it, and a forged one does not -- which is what proves verification
    is running. Kong names the consumer on the request it forwards, not on the
    response, so that is not something this check can observe from outside.
  * A forged token is refused, 401, and so is one whose claims were edited --
    editing mw_scope to 'all' breaks the signature, which is the attack the
    database policies are defended against.
  * An unauthenticated request is refused, 401. An earlier version allowed
    these through an `anonymous` consumer; Kong applies that fallback on
    authentication FAILURE too, so the forged token above was served 200 and
    the two assertions below were quietly unenforceable at the same time.

Standard library only.
"""

import argparse
import base64
import json
import sys
import urllib.error
import urllib.parse
import pathlib as _pathlib, sys as _sys
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parent))
import tlsopt

# Set once in main(); every urlopen below honours it, so a deployment
# behind TLS with a private CA is reachable with --ca-bundle.
SSL_CONTEXT = None
import urllib.request
from pathlib import Path

failures = []
checks = 0

# username, password, expected mw_scope, expected mw_districts, sensitive, role
OFFICERS = [
    ("field.officer", "field", "district", "3", "false", "field_officer"),
    ("area.officer", "area", "district", "3", "true", "area_officer"),
    ("executive", "exec", "all", "", "true", "executive"),
]


def check(name, ok, detail=""):
    global checks
    checks += 1
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        failures.append(name)


REALM_FILE = Path(__file__).resolve().parent.parent / "keycloak" / "realm-minewatch.json"

# Keycloak parses this file into its own RealmRepresentation and refuses to
# start on any field it does not recognise. A `_comment` key holding the notes
# now in keycloak/README.md cost a whole stack run: the container failed at
# import, and the eight steps after it were skipped. These are the fields the
# realm actually uses -- anything else is a typo, or needs adding here on
# purpose.
REALM_KEYS = {"realm", "enabled", "sslRequired", "registrationAllowed",
              "loginWithEmailAllowed", "accessTokenLifespan",
              "ssoSessionIdleTimeout", "roles", "clients", "users"}
CLIENT_KEYS = {"clientId", "name", "enabled", "publicClient", "standardFlowEnabled",
               "directAccessGrantsEnabled", "serviceAccountsEnabled", "redirectUris",
               "webOrigins", "attributes", "protocolMappers"}
USER_KEYS = {"username", "enabled", "emailVerified", "firstName", "lastName",
             "email", "attributes", "credentials", "realmRoles"}
ROLES = {"field_officer", "area_officer", "executive", "dept_admin", "auditor"}
CLAIMS = {"mw_scope", "mw_districts", "mw_sensitive"}


def check_realm_file():
    """Validate the realm file's shape. Needs nothing running."""
    realm = json.loads(REALM_FILE.read_text(encoding="utf-8"))

    unknown = set(realm) - REALM_KEYS
    check("the realm file has no field Keycloak would refuse to start on",
          not unknown, f"unknown top-level fields: {sorted(unknown)}")

    bad = {k for c in realm.get("clients", []) for k in set(c) - CLIENT_KEYS}
    check("client definitions carry only client fields", not bad, f"unknown: {sorted(bad)}")

    bad = {k for u in realm.get("users", []) for k in set(u) - USER_KEYS}
    check("user definitions carry only user fields", not bad, f"unknown: {sorted(bad)}")

    roles = {r["name"] for r in realm.get("roles", {}).get("realm", [])}
    check(f"the five officer roles are defined ({len(roles)} found)",
          roles == ROLES, f"found {sorted(roles)}, expected {sorted(ROLES)}")

    mapped = {m.get("config", {}).get("claim.name")
              for c in realm.get("clients", []) for m in c.get("protocolMappers", [])}
    check("the portal client maps the three jurisdiction claims",
          CLAIMS <= mapped, f"claims mapped: {sorted(x for x in mapped if x)}")

    # Every officer the live half logs in as has to exist here, with the
    # password and attributes that half asserts on -- otherwise the live
    # failure is about this file and says so four minutes later.
    defined = {u.get("username"): u for u in realm.get("users", [])}
    for user, password, scope, districts, sensitive, role in OFFICERS:
        u = defined.get(user)
        if u is None:
            check(f"{user} is defined in the realm", False, f"users: {sorted(defined)}")
            continue
        attrs = u.get("attributes", {})
        check(f"{user} carries the attributes, role and password this check logs in with",
              attrs.get("mw_scope", [None])[0] == scope
              and (attrs.get("mw_districts", [""])[0] or "") == districts
              and attrs.get("mw_sensitive", [None])[0] == sensitive
              and role in u.get("realmRoles", [])
              and any(c.get("value") == password for c in u.get("credentials", [])),
              f"attributes={attrs} roles={u.get('realmRoles')}")


def token_for(keycloak, realm, username, password, timeout):
    url = f"{keycloak.rstrip('/')}/realms/{realm}/protocol/openid-connect/token"
    body = urllib.parse.urlencode({
        "client_id": "minewatch-portal",
        "grant_type": "password",
        "username": username,
        "password": password,
    }).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=timeout, context=SSL_CONTEXT) as r:
        return json.loads(r.read())["access_token"]


def claims(token):
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def call(gateway, path, token=None, timeout=30):
    """Returns (status, headers, body-or-error-text)."""
    req = urllib.request.Request(gateway.rstrip("/") + path)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as r:
            return r.status, dict(r.headers), r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode(errors="replace")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keycloak", default="http://localhost:8081")
    ap.add_argument("--realm", default="minewatch")
    ap.add_argument("--gateway", default="http://localhost:8002")
    ap.add_argument("--kong-admin", default="http://localhost:8003")
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--static-only", action="store_true",
                    help="check the realm file only; needs nothing running")
    tlsopt.add_arguments(ap)
    args = ap.parse_args()
    global SSL_CONTEXT
    SSL_CONTEXT = tlsopt.context(args)

    print("MineWatch - does login issue the right claims, and does the gateway verify them?\n")

    check_realm_file()
    if args.static_only:
        print()
        if failures:
            print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
            return 1
        print(f"PASSED - {checks} checks on the realm file. The rest of this "
              f"check needs a running Keycloak and gateway.")
        return 0

    tokens = {}
    for user, password, scope, districts, sensitive, role in OFFICERS:
        try:
            tok = token_for(args.keycloak, args.realm, user, password, args.timeout)
        except Exception as e:                              # noqa: BLE001
            check(f"{user} can log in", False, f"{type(e).__name__}: {e}")
            continue
        tokens[user] = tok
        c = claims(tok)
        roles = (c.get("realm_access") or {}).get("roles") or []
        check(f"{user} logs in and carries role {role}", role in roles,
              f"roles in token: {roles}")
        check(f"{user} carries jurisdiction claims "
              f"(mw_scope={c.get('mw_scope')!r}, mw_districts={c.get('mw_districts')!r}, "
              f"mw_sensitive={c.get('mw_sensitive')!r})",
              c.get("mw_scope") == scope
              and (c.get("mw_districts") or "") == districts
              and c.get("mw_sensitive") == sensitive,
              f"expected scope={scope!r} districts={districts!r} sensitive={sensitive!r}; "
              "these are what a service copies into SET LOCAL for the database policies")

    if not tokens:
        print("\nFAILED - no officer could log in; nothing else could be checked")
        return 1

    good = tokens.get("executive") or next(iter(tokens.values()))

    # ---- the gateway is actually configured to verify --------------------
    # Kong names the consumer on the request it sends upstream, not on the
    # response, so a client cannot see it. The evidence available here is the
    # loaded configuration plus the behaviour below: a forged token refused is
    # what proves verification is running, not a header we cannot observe.
    try:
        with urllib.request.urlopen(f"{args.kong_admin.rstrip('/')}/plugins",
                                    timeout=args.timeout,
                                    context=SSL_CONTEXT) as r:
            plugins = [p["name"] for p in json.loads(r.read()).get("data", [])]
    except Exception as e:                                  # noqa: BLE001
        plugins = []
        print(f"         (could not read the gateway's plugins: {e})")
    check("the gateway has the jwt plugin loaded on the API route",
          "jwt" in plugins, f"plugins loaded: {plugins}")

    # ---- a real token reaches the API through the gateway ---------------
    # A DATA route, deliberately. /health is open at the gateway by design --
    # it is a liveness probe -- so asserting any of this against it would be
    # asserting against the one path with no plugin on it.
    DATA = "/api/v1/mines?limit=1"
    status, _headers, body = call(args.gateway, DATA, good, args.timeout)
    check("a valid token reaches the API through the gateway",
          status == 200 and body.strip().startswith("["),
          f"HTTP {status}: {body[:200]}")

    # ---- a forged token is refused --------------------------------------
    head, payload, sig = good.split(".")
    forged = f"{head}.{payload}.{'A' * len(sig)}"
    status, _h, body = call(args.gateway, DATA, forged, args.timeout)
    check("a forged signature is refused at the gateway, 401",
          status == 401, f"HTTP {status}: {body[:200]}")

    tampered = claims(good)
    tampered["mw_scope"] = "all"
    tampered["mw_districts"] = ""
    raw = base64.urlsafe_b64encode(json.dumps(tampered).encode()).decode().rstrip("=")
    status, _h, body = call(args.gateway, DATA, f"{head}.{raw}.{sig}", args.timeout)
    check("a token with edited claims is refused, 401",
          status == 401,
          f"HTTP {status} — editing mw_scope to 'all' must break the signature")

    # ---- no token, no entry ---------------------------------------------
    # This and the two above stand or fall together: an `anonymous` fallback
    # on the jwt plugin would turn all three into 200, because Kong applies it
    # when verification fails as well as when no credential is sent.
    status, _headers, _body = call(args.gateway, DATA, None, args.timeout)
    check("an unauthenticated request for data is refused at the gateway, 401",
          status == 401,
          f"HTTP {status}. If this is 200, either the jwt plugin has an "
          "`anonymous` consumer -- which also serves forged tokens -- or it "
          "is not on this route at all.")

    # ---- health is open on purpose, and shows nothing -------------------
    # The portal's nginx, the container healthcheck and the CI job all call
    # this before there is a token. It is exempt at the gateway AND in the
    # API, so the two halves of this assertion are what keep that exemption
    # from being a way in: it answers, and it answers with no rows.
    status, _h, body = call(args.gateway, "/api/v1/health", None, args.timeout)
    served = status == 200
    try:
        rows = json.loads(body).get("mines") if served else None
    except ValueError:
        rows = None
    check("health is open at the gateway, and carries no rows without a token",
          served and rows == 0,
          f"HTTP {status}, mines={rows}. 200 with a count means the API is "
          "serving the register to an unauthenticated probe.")

    # ---- the whole chain, end to end -------------------------------------
    # This is the assertion the rest of phase 1 exists for. Same URL, same
    # gateway, same API, same database -- two officers, two different answers,
    # and nothing in between doing any filtering. The claims travel from
    # Keycloak through Kong into the API, which sets them on the connection,
    # and db/04_security.sql's policies decide what comes back.
    def rows(user, path):
        status, _h, body = call(args.gateway, path, tokens.get(user), args.timeout)
        if status != 200:
            return None, f"HTTP {status}: {body[:160]}"
        try:
            return json.loads(body), ""
        except ValueError:
            return None, f"not JSON: {body[:160]}"

    exec_mines, why = rows("executive", "/api/v1/mines?limit=1000")
    field_mines, why2 = rows("field.officer", "/api/v1/mines?limit=1000")
    if exec_mines is None or field_mines is None:
        check("both officers can list mines through the gateway", False, why or why2)
    else:
        check(f"an Executive sees the whole register ({len(exec_mines)} mines)",
              len(exec_mines) > 0, "the policies allowed nothing to an all-scope token")
        check(f"a Field Officer sees fewer ({len(field_mines)} of {len(exec_mines)})",
              0 < len(field_mines) < len(exec_mines),
              "same URL, same gateway, same database. If these are equal, the "
              "API is connecting as the table owner and every policy is inert; "
              "if it is 0, the claims are not reaching the connection at all")
        districts = {m.get("district") for m in field_mines}
        check(f"and only from their own district ({', '.join(sorted(d for d in districts if d))})",
              len(districts) == 1,
              f"a district-scoped token returned {len(districts)} districts")

    # Clearance, not jurisdiction: both officers hold district 3, and only one
    # of them may see where the ground is subsiding under people's houses.
    field_sub, _ = rows("field.officer", "/api/v1/spatial/subsidence.geojson")
    area_sub, _ = rows("area.officer", "/api/v1/spatial/subsidence.geojson")
    if field_sub is not None and area_sub is not None:
        check(f"subsidence is withheld without clearance "
              f"(field {len(field_sub.get('features', []))}, "
              f"area {len(area_sub.get('features', []))})",
              len(field_sub.get("features", [])) == 0
              and len(area_sub.get("features", [])) > 0,
              "both officers are scoped to the same district; the only "
              "difference is mw_sensitive")
    else:
        check("both officers can request the subsidence layer", False,
              "one of them did not get JSON back")

    print()
    if checks < 24:
        print(f"FAILED - only {checks} checks ran")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. Login issues the jurisdiction claims the "
          f"database policies read, and the gateway verifies them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
