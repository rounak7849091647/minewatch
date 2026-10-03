#!/usr/bin/env python3
"""
Teach the gateway the realm's signing key, and load the configuration.

    python data/configure_gateway.py \
        --keycloak http://localhost:8081 --kong-admin http://localhost:8003

Keycloak generates the realm's RSA key when it imports the realm, so the key
cannot be committed: it changes every time the realm is reimported or rotated.
This reads the current public key, fills it into kong/kong.yml, and pushes the
finished declarative configuration to Kong's admin API.

Run it after Keycloak is up and whenever the realm key is rotated. In the
Docker stack it is one step, next to ./geoserver/init-geoserver.sh, which does
the same kind of job for GeoServer.

Standard library only.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys as _sys; _sys.path.insert(0, str(ROOT / "data"))
import tlsopt                                              # noqa: E402

# Set once in main(); every urlopen below honours it, so a deployment
# behind TLS with a private CA is reachable with --ca-bundle.
SSL_CONTEXT = None
TEMPLATE = ROOT / "kong" / "kong.yml"


def get_json(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout, context=SSL_CONTEXT) as r:
        return json.loads(r.read())


def pem(public_key_b64):
    """Keycloak returns a bare base64 SubjectPublicKeyInfo; Kong wants PEM."""
    body = "\n".join(public_key_b64[i:i + 64] for i in range(0, len(public_key_b64), 64))
    return f"-----BEGIN PUBLIC KEY-----\n{body}\n-----END PUBLIC KEY-----"


def admin_get(args, path):
    """A list from Kong's admin API. Paged responses are small enough here."""
    with urllib.request.urlopen(args.kong_admin.rstrip("/") + path,
                                timeout=args.timeout,
                                context=SSL_CONTEXT) as r:
        return json.loads(r.read()).get("data", [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keycloak", default="http://localhost:8081")
    ap.add_argument("--realm", default="minewatch")
    ap.add_argument("--kong-admin", default="http://localhost:8003")
    ap.add_argument("--timeout", type=int, default=30)
    tlsopt.add_arguments(ap)
    args = ap.parse_args()
    global SSL_CONTEXT
    SSL_CONTEXT = tlsopt.context(args)

    issuer = f"{args.keycloak.rstrip('/')}/realms/{args.realm}"
    print(f"realm   {issuer}")

    realm = get_json(issuer, args.timeout)
    key = realm.get("public_key")
    if not key:
        print("FAILED - the realm did not return a public key")
        return 1
    print(f"key     RSA, {len(key)} base64 characters")

    text = TEMPLATE.read_text(encoding="utf-8")
    if "__ISSUER__" not in text or "__PUBLIC_KEY__" not in text:
        print("FAILED - kong/kong.yml no longer has the placeholders this fills")
        return 1

    # The block scalar under `rsa_public_key: |` must be indented further than
    # its key. Ten spaces puts it inside the mapping under the list item.
    block = "\n".join("          " + line for line in pem(key).splitlines())
    config = text.replace("__ISSUER__", issuer).replace("__PUBLIC_KEY__", block)

    body = json.dumps({"config": config}).encode()
    req = urllib.request.Request(
        f"{args.kong_admin.rstrip('/')}/config?check_hash=1",
        data=body, method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=args.timeout, context=SSL_CONTEXT) as r:
            loaded = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 304:
            # Kong answers 304 when the configuration it already holds hashes
            # to the same thing. That is success -- the gateway is in the
            # state this script exists to put it in -- and reporting FAILED
            # for it told an operator who re-ran the script after a restart
            # that their gateway was broken when it was correct. The
            # assertions below still run, against /routes, so a 304 is
            # verified rather than assumed.
            print("unchanged  Kong already holds this configuration (HTTP 304)")
            loaded = {}
        else:
            print(f"FAILED - Kong refused the configuration: HTTP {e.code}")
            print(e.read().decode(errors="replace")[:800])
            return 1

    # Counted from the gateway's own /services and /consumers, not from the
    # echo /config returns. The echo is what Kong was SENT; these are what it
    # now holds, which is the question -- and on a 304 there is no echo at
    # all, because the configuration was already in place.
    try:
        services = len(admin_get(args, "/services"))
        consumers = len(admin_get(args, "/consumers"))
    except Exception as e:                                  # noqa: BLE001
        print(f"FAILED - could not read the gateway's own state: {e}")
        return 1

    # WHICH ROUTE IS GUARDED, asked of the gateway rather than read out of the
    # echo it returns from /config. That echo does not nest routes inside
    # services the way the file does -- the entries come back as bare
    # identifiers -- and reading it as if it did cost a CI run. /routes and
    # /plugins are the gateway's own answer about its own state, which is what
    # this needs to know anyway.
    guarded, route_names = [], []
    try:
        routes = {r["id"]: r.get("name") for r in admin_get(args, "/routes")}
        route_names = sorted(n for n in routes.values() if n)
        for pl in admin_get(args, "/plugins"):
            if pl.get("name") != "jwt":
                continue
            rid = (pl.get("route") or {}).get("id")
            guarded.append(routes.get(rid, "the whole service") if rid
                           else "the whole service")
    except Exception as e:                                  # noqa: BLE001
        print(f"FAILED - could not read the gateway's own routes/plugins: {e}")
        return 1

    print(f"loaded  {services} service(s), {consumers} consumer(s), "
          f"{len(route_names)} route(s): {', '.join(route_names)}")
    print(f"        jwt on: {', '.join(guarded) or 'no route'}")

    # A push that loaded nothing is not a success. One consumer: the issuer,
    # holding the realm's public key. There is deliberately no anonymous one.
    if services < 1 or consumers < 1:
        print("FAILED - the gateway came back with less than the file describes")
        return 1
    # The data route has to be the guarded one. If the jwt plugin ends up on
    # the health route instead, the portal's own probe is refused and every
    # data route is open -- the failure exactly inverted, and both halves look
    # like a configuration that loaded fine.
    if "api-v1" not in guarded:
        print("FAILED - the jwt plugin is not on the data route "
              f"(it is on: {guarded or 'no route'})")
        return 1
    if "api-health" in guarded:
        print("FAILED - the jwt plugin is on the health route, which the "
              "portal's nginx and the container healthcheck call with no token")
        return 1
    print("PASSED - the gateway is configured with the realm's current key.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
