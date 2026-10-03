#!/usr/bin/env python3
"""
The demonstration accounts' passwords, set from the environment after import.

    python data/configure_realm.py                  # set from DEMO_*_PASSWORD
    python data/configure_realm.py --disable-demo   # switch them off entirely
    python data/configure_realm.py --verify-changed # assert the defaults fail

WHY THIS EXISTS, AND WHAT IT ADMITS. keycloak/realm-minewatch.json carries
three literal passwords -- field, area, exec -- and
data/check_secrets.py has listed DEMO_FIELD_OFFICER_PASSWORD and its two
siblings as secrets since it was written, with NOTHING READING THEM. A
deployment could set all three, watch the check pass, and still have a realm
where `exec` logs in as an Executive. A secret that the gate demands and the
stack ignores is worse than one nobody declared, because it buys a false
answer.

WHY THE LITERALS STAY IN THE FILE. `docker compose up` with no .env is the
path START-HERE.md promises, and a realm whose accounts cannot log in until
somebody runs a second script is not that path. The file keeps working
defaults; this changes them, and `--verify-changed` proves afterwards that
the defaults no longer work -- which is a stronger statement than any search
of the file's contents, because it is made against the running realm.

FOR A REAL DEPLOYMENT, `--disable-demo` is the right call rather than new
passwords: the three accounts exist to demonstrate jurisdiction scoping, and a
department's officers come from their own directory. DECISIONS.md D3 records
that production identity is federated and these accounts do not survive it.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tlsopt                                               # noqa: E402

# username -> the variable that sets it, and the prototype value it replaces.
DEMO_USERS = {
    "field.officer": ("DEMO_FIELD_OFFICER_PASSWORD", "field"),
    "area.officer":  ("DEMO_AREA_OFFICER_PASSWORD", "area"),
    "executive":     ("DEMO_EXECUTIVE_PASSWORD", "exec"),
}

FAILURES = []


def say(ok, name, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        FAILURES.append(name)


def _req(url, *, data=None, token=None, method=None, ctx=None, timeout=30):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if isinstance(data, dict):
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        body = r.read()
        return r.status, (json.loads(body) if body else None)


def admin_token(base, user, password, ctx, timeout):
    body = urllib.parse.urlencode({
        "client_id": "admin-cli", "username": user,
        "password": password, "grant_type": "password"}).encode()
    _s, payload = _req(f"{base}/realms/master/protocol/openid-connect/token",
                       data=body, ctx=ctx, timeout=timeout)
    return payload["access_token"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keycloak", default="http://localhost:8081")
    ap.add_argument("--realm", default="minewatch")
    ap.add_argument("--admin", default=os.environ.get("KEYCLOAK_ADMIN", "admin"))
    ap.add_argument("--admin-password",
                    default=os.environ.get("KEYCLOAK_ADMIN_PASSWORD", "admin"))
    ap.add_argument("--disable-demo", action="store_true",
                    help="switch the demonstration accounts off instead of "
                         "giving them new passwords")
    ap.add_argument("--verify-changed", action="store_true",
                    help="afterwards, assert the prototype passwords no "
                         "longer work")
    ap.add_argument("--timeout", type=int, default=30)
    tlsopt.add_arguments(ap)
    args = ap.parse_args()
    ctx = tlsopt.ssl_context(args) if hasattr(tlsopt, "ssl_context") else None

    base = args.keycloak.rstrip("/")
    print(f"realm   {base}/realms/{args.realm}\n")

    try:
        token = admin_token(base, args.admin, args.admin_password, ctx,
                            args.timeout)
    except urllib.error.HTTPError as e:
        print(f"FAILED - could not sign in to Keycloak as {args.admin!r}: "
              f"HTTP {e.code}. KEYCLOAK_ADMIN_PASSWORD must match the running "
              f"container.")
        return 1
    except Exception as e:                                  # noqa: BLE001
        print(f"FAILED - Keycloak is not reachable at {base}: {e}")
        return 1

    _s, users = _req(f"{base}/admin/realms/{args.realm}/users?max=200",
                     token=token, ctx=ctx, timeout=args.timeout)
    by_name = {u["username"]: u for u in users}

    changed, left = 0, []
    for username, (var, prototype) in sorted(DEMO_USERS.items()):
        u = by_name.get(username)
        if u is None:
            say(False, f"{username} exists in the realm",
                "the realm import did not create it")
            continue
        if args.disable_demo:
            _req(f"{base}/admin/realms/{args.realm}/users/{u['id']}",
                 data={**u, "enabled": False}, token=token, method="PUT",
                 ctx=ctx, timeout=args.timeout)
            say(True, f"{username} disabled")
            changed += 1
            continue
        new = os.environ.get(var)
        if not new:
            left.append(f"{username}: {var} is not set, so it is still "
                        f"{prototype!r}")
            continue
        if new == prototype:
            left.append(f"{username}: {var} is set to the prototype value")
            continue
        _req(f"{base}/admin/realms/{args.realm}/users/{u['id']}/reset-password",
             data={"type": "password", "value": new, "temporary": False},
             token=token, method="PUT", ctx=ctx, timeout=args.timeout)
        say(True, f"{username} password set from {var}")
        changed += 1

    for line in left:
        print(f"  --   {line}")

    if args.verify_changed:
        print()
        for username, (_var, prototype) in sorted(DEMO_USERS.items()):
            body = urllib.parse.urlencode({
                "client_id": "minewatch-portal", "username": username,
                "password": prototype, "grant_type": "password"}).encode()
            try:
                _req(f"{base}/realms/{args.realm}/protocol/openid-connect/token",
                     data=body, ctx=ctx, timeout=args.timeout)
                say(False, f"the prototype password for {username} is refused",
                    f"{prototype!r} still signs in. This realm is not safe to "
                    f"expose.")
            except urllib.error.HTTPError as e:
                say(e.code in (400, 401),
                    f"the prototype password for {username} is refused",
                    f"expected 400/401, got HTTP {e.code}")

    print()
    if FAILURES:
        print(f"FAILED - {len(FAILURES)}: {', '.join(FAILURES)}")
        return 1
    if left and not args.disable_demo:
        print(f"UNCHANGED - {changed} account(s) changed, {len(left)} left at "
              f"their prototype password. That is the expected state for a "
              f"laptop; for anything reachable from elsewhere, set the "
              f"DEMO_*_PASSWORD variables or pass --disable-demo.")
        return 0
    print(f"PASSED - {changed} demonstration account(s) "
          f"{'disabled' if args.disable_demo else 'given new passwords'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
