"""
No prototype credential reaches a deployment that calls itself production.

    python data/check_secrets.py                # the repo is wired correctly
    python data/check_secrets.py --production   # and nothing is still default

WHAT THIS REPLACES. Every credential in this stack used to be a literal:
coal/coal in docker-compose.yml, `PASSWORD 'app'` in db/04_security.sql,
admin/geoserver, admin/admin, and three officer passwords in the Keycloak
realm. START-HERE.md said in bold that they were prototype values and to
change them all. That is documentation, and a deployment inherits whatever
nobody changed — the gap between "we wrote it down" and "it cannot happen".

TWO MODES, BECAUSE BOTH FAILURES ARE REAL.

Without `--production` it checks the WIRING: that every secret is read from
the environment rather than hardcoded, that `.env.example` documents each one,
and that `.env` is gitignored. This runs in CI on every change and catches a
new literal the day it is added.

With `--production` it additionally checks the VALUES in the current
environment, and fails on any that is still the prototype. That is the gate a
deploy runs, not CI — CI has no production secrets and should not.

WHY THE DEFAULTS STILL WORK. `docker compose up` with no .env is the path
START-HERE.md promises for a laptop, and breaking it to make a point would
cost more than it buys. The defaults remain; what has changed is that they
are now visible in one file and a production deploy cannot carry them.
"""

import argparse
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO = ROOT.parent

# Secret, prototype value, where it belongs.
SECRETS = {
    "POSTGRES_PASSWORD": ("coal", "database owner"),
    "MINEWATCH_APP_PASSWORD": ("app", "the role the API connects as"),
    "GEOSERVER_ADMIN_PASSWORD": ("geoserver", "GeoServer administrator"),
    "KEYCLOAK_ADMIN_PASSWORD": ("admin", "Keycloak bootstrap administrator"),
    "DEMO_FIELD_OFFICER_PASSWORD": ("field", "demonstration officer"),
    "DEMO_AREA_OFFICER_PASSWORD": ("area", "demonstration officer"),
    "DEMO_EXECUTIVE_PASSWORD": ("exec", "demonstration officer"),
}

# A password this short is not a password, whatever it was replaced with.
MIN_LENGTH = 12

FAILURES = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        if detail:
            for line in str(detail).splitlines():
                print(f"         {line}")
        FAILURES.append(name)


def wiring():
    print("MineWatch - are the credentials wired to the environment?\n")

    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    env_example = ROOT / ".env.example"

    check(".env.example exists", env_example.exists(),
          "one file listing every credential is what a deployment edits")
    documented = set()
    if env_example.exists():
        documented = set(re.findall(r"^([A-Z][A-Z0-9_]+)=",
                                    env_example.read_text(encoding="utf-8"),
                                    re.M))

    missing_doc = [k for k in SECRETS if k not in documented]
    check(f"every secret is in .env.example ({len(SECRETS)})", not missing_doc,
          f"not documented: {', '.join(missing_doc)}")

    # A literal in compose is a literal in git. Every one of these must be
    # ${VAR:-default}, never a bare value.
    hardcoded = []
    for m in re.finditer(r"^\s{6}([A-Z][A-Z0-9_]*(?:PASSWORD|USER|SECRET)):"
                         r"\s*(.+)$", compose, re.M):
        key, value = m.group(1), m.group(2).strip()
        if not value.startswith("${"):
            hardcoded.append(f"{key}: {value}")
    check("no credential is a literal in docker-compose.yml", not hardcoded,
          "\n".join(hardcoded))

    dsn = re.search(r"DATABASE_URL:\s*(.+)", compose)
    check("the database URL carries no literal password",
          dsn is not None and "${" in dsn.group(1)
          and ":app@" not in dsn.group(1),
          dsn.group(1) if dsn else "DATABASE_URL not found")

    security = (ROOT / "db" / "04_security.sql").read_text(encoding="utf-8")
    # Statements only. The comment in that file explains what it replaced and
    # quotes the old literal, and a substring search cannot tell an
    # explanation from a credential -- the same false positive the object
    # store check hit on its own docstring.
    statements = "\n".join(re.sub(r"--.*$", "", l)
                           for l in security.splitlines())
    check("the app role's password is not in the schema",
          "PASSWORD 'app'" not in statements
          and "LOGIN PASSWORD" not in statements,
          "db/04_security.sql still creates the role with a literal; "
          "db/00_app_role.sh exists to do it from the environment")
    check("the schema refuses to grant to a role that does not exist",
          "RAISE EXCEPTION" in security and "00_app_role.sh" in security)

    role_sh = ROOT / "db" / "00_app_role.sh"
    check("db/00_app_role.sh exists and is executable",
          role_sh.exists() and os.access(role_sh, os.X_OK),
          "initdb.d runs it before 04_security.sql; without the execute bit "
          "Postgres sources it instead, and `set -euo pipefail` is not the "
          "only thing that behaves differently")

    # EVERY DECLARED SECRET MUST BE READ BY SOMETHING. The three
    # DEMO_*_PASSWORD variables sat in SECRETS above from the day this file
    # was written with nothing reading them: a deployment could set all three,
    # watch --production pass, and still have a realm where `exec` signs in as
    # an Executive. A secret the gate demands and the stack ignores is worse
    # than one nobody declared, because it buys a false answer.
    readers = "\n".join(
        p.read_text(encoding="utf-8")
        for p in [ROOT / "docker-compose.yml", ROOT / ".env.example"]
        + sorted((ROOT / "db").glob("*.sh"))
        + sorted((ROOT / "data").glob("configure_*.py"))
        if p.exists())
    unread = [k for k in SECRETS
              if len(re.findall(rf"\b{re.escape(k)}\b", readers)) < 2]
    check(f"every declared secret is read by something ({len(SECRETS)})",
          not unread,
          "declared in this file and used nowhere that can act on it: "
          + ", ".join(unread)
          + "\n(a secret only .env.example mentions is documentation, not wiring)")

    realm = ROOT / "keycloak" / "realm-minewatch.json"
    check("the realm's demonstration passwords are the documented prototypes",
          all(f'"value": "{v}"' in realm.read_text(encoding="utf-8")
              for k, (v, _w) in SECRETS.items() if k.startswith("DEMO_")),
          "a password in the realm file that is NOT the documented prototype "
          "is a real credential in git; a production realm is provisioned "
          "separately and these three accounts do not survive it")
    check("data/configure_realm.py can change them on a running realm",
          (ROOT / "data" / "configure_realm.py").exists(),
          "the realm file keeps working defaults so `docker compose up` still "
          "works on a laptop; something has to be able to change them")

    gitignore = (REPO / ".gitignore").read_text(encoding="utf-8")
    check(".env is gitignored",
          any(l.strip() in (".env", "*.env") for l in gitignore.splitlines()),
          "the file holding real credentials must never be committable")
    check(".env.example is NOT ignored",
          "!*.env.example" in gitignore or ".env.example" not in gitignore,
          "the documentation half has to stay in the repository")


def values():
    print("\nMineWatch - production values\n")
    still_default, too_short = [], []
    for key, (prototype, what) in sorted(SECRETS.items()):
        got = os.environ.get(key)
        if got is None or got == prototype:
            still_default.append(f"{key} ({what}) is still {prototype!r}")
        elif len(got) < MIN_LENGTH:
            too_short.append(f"{key} is {len(got)} characters, under "
                             f"{MIN_LENGTH}")
    check(f"no secret is still its prototype value ({len(SECRETS)} checked)",
          not still_default, "\n".join(still_default))
    check(f"every secret is at least {MIN_LENGTH} characters", not too_short,
          "\n".join(too_short))

    store = os.environ.get("MINEWATCH_OBJECT_STORE", "")
    check("the object store is configured", bool(store),
          "documents would be unservable; see DECISIONS.md D8")

    issuer = os.environ.get("OIDC_ISSUER", "")
    check("identity is enabled", bool(issuer),
          "without OIDC_ISSUER the API reports auth: disabled and serves "
          "every district to everyone")
    check("the issuer is not localhost",
          not issuer or "localhost" not in issuer and "127.0.0.1" not in issuer,
          f"OIDC_ISSUER={issuer!r} is not reachable from a browser anywhere "
          f"but this machine")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--production", action="store_true",
                    help="also check the VALUES in this environment. A deploy "
                         "gate, not a CI one: CI has no production secrets.")
    args = ap.parse_args(argv)

    wiring()
    if args.production:
        values()

    print()
    if FAILURES:
        print(f"FAILED - {len(FAILURES)} problem(s)")
        if not args.production:
            print("         (wiring only; run --production at deploy to "
                  "check the values)")
        return 1
    print("PASSED - credentials come from the environment"
          + (" and none is still a prototype value" if args.production else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
