#!/usr/bin/env python3
"""
Does the API refuse the right requests, and read claims the right way?

    python data/check_identity.py

Runs in CI's static job. Needs no database, no Keycloak and no network: the
token verification is stubbed, because what is being checked here is the
DECISION TABLE around it, which is where this kind of code goes wrong --

    no token, data route      -> 401         (not "empty result")
    no token, health          -> 200, no claims
    bad token, any route      -> 401         (not a fall-through to anonymous)
    good token                -> claims, verbatim from the token

The gateway makes the same decisions, and CI proves those against a real Kong
in the stack job. These are the API's own, because the gateway will not be the
only way in for long, and a service that refuses nothing on its own is one
misrouted request from serving the register.

Standard library plus fastapi's test client.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))

import identity                                            # noqa: E402
from fastapi import FastAPI                                # noqa: E402
from fastapi.testclient import TestClient                  # noqa: E402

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


def build(enabled, verifier=None):
    """An app with the middleware, and verification stubbed."""
    identity.ENABLED = enabled
    identity.claims_from_token = verifier or (lambda t: {
        "scope": "district", "districts": "3", "sensitive": "false", "user": "x"})
    app = FastAPI()
    identity.install(app)

    @app.get("/api/v1/health")
    def health():
        return {"status": "ok", "claims": identity.session_claims()}

    @app.get("/api/v1/mines")
    def mines():
        return {"claims": identity.session_claims()}

    return TestClient(app)


def main():
    print("MineWatch - does the API refuse the right requests?\n")

    # ---- development: no issuer configured ---------------------------
    c = build(enabled=False)
    r = c.get("/api/v1/mines")
    check("with no OIDC_ISSUER, the API serves with full scope",
          r.status_code == 200 and r.json()["claims"]["scope"] == "all",
          f"HTTP {r.status_code}: {r.text[:160]} -- this is the mode the "
          "preview and the PostGIS CI job run in")

    # ---- enforcing ---------------------------------------------------
    c = build(enabled=True)
    r = c.get("/api/v1/mines")
    check("a data route without a token is refused, 401",
          r.status_code == 401,
          f"HTTP {r.status_code}. Serving it with no claims would return an "
          "empty list, which reads as a data problem rather than a refusal")

    r = c.get("/api/v1/health")
    check("health without a token still answers, with no claims",
          r.status_code == 200 and r.json()["claims"]["scope"] == "none",
          f"HTTP {r.status_code}: {r.text[:160]} -- the container's own "
          "healthcheck calls this, and it must not be able to read rows")

    def reject(_token):
        raise ValueError("signature does not verify")

    c = build(enabled=True, verifier=reject)
    r = c.get("/api/v1/mines", headers={"Authorization": "Bearer forged"})
    check("a token that does not verify is refused, 401, not treated as absent",
          r.status_code == 401,
          f"HTTP {r.status_code}. Falling through to 'no claims' is exactly "
          "the bug the gateway had: a forged token served as anonymous")
    r = c.get("/api/v1/health", headers={"Authorization": "Bearer forged"})
    check("a bad token is refused even on an open path",
          r.status_code == 401, f"HTTP {r.status_code}")

    c = build(enabled=True)
    r = c.get("/api/v1/mines", headers={"Authorization": "Bearer good"})
    check("a verified token's claims reach the request",
          r.status_code == 200 and r.json()["claims"]["scope"] == "district",
          f"HTTP {r.status_code}: {r.text[:160]}")

    # ---- the claim mapping itself ------------------------------------
    # These three strings are copied into app.scope / app.district_ids /
    # app.sensitive and read by db/04_security.sql. The policies compare them
    # as text, so ' 3, 4 ' and 'True' are not the same values as '3,4' and
    # 'true' -- they silently match nothing.
    import importlib
    fresh = importlib.reload(sys.modules["identity"])       # undo the stubs
    fresh.verify = lambda t: t          # the "token" here is the claims dict
    m = fresh.claims_from_token
    got = m({"mw_scope": "district", "mw_districts": " 3, 4 ",
             "mw_sensitive": "True", "preferred_username": "area.officer"})
    check("district lists are normalised for the database "
          f"({got['districts']!r})",
          got["districts"] == "3,4",
          "app.district_ids is split on commas in SQL; spaces do not match")
    check(f"sensitive is lower-cased ({got['sensitive']!r})",
          got["sensitive"] == "true",
          "the policies compare against the literal 'true'")

    got = m({"mw_districts": "3"})
    check(f"a token with no scope claim gets 'none', not a default "
          f"({got['scope']!r})",
          got["scope"] == "none",
          "governance.current_scope() returns 'none' for unset, and every "
          "policy then allows nothing -- the safe direction")
    check("and no clearance for sensitive layers",
          got["sensitive"] == "false")

    print()
    if checks < 10:
        print(f"FAILED - only {checks} checks ran")
        return 1
    if failures:
        print(f"FAILED - {len(failures)} check(s): {', '.join(failures)}")
        return 1
    print(f"PASSED - {checks} checks. The API refuses what it should and "
          f"passes the claims through unchanged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
