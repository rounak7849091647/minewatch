"""
TLS is configured, and configured correctly.

    python data/check_tls.py                                # the wiring
    python data/check_tls.py --base https://localhost:8443  # and a live endpoint

WHY BOTH HALVES. A compose file that mounts a certificate proves nothing
about what the server negotiates, and a successful HTTPS request proves
nothing about whether plain HTTP still serves the same content beside it.
This checks the configuration without a running stack, and the negotiation
when given one.

WHAT IT REFUSES TO ACCEPT.

  * A redirect from HTTP that is 302. A permanent redirect is 301 or 308 —
    a browser will not cache a temporary one, so every first request of every
    session still leaves over plaintext.
  * TLS 1.0 or 1.1. Both are withdrawn (RFC 8996).
  * A missing HSTS header. Without it the first request to a bare hostname is
    plaintext regardless of what the redirect does afterwards.
  * HSTS carrying `preload` or `includeSubDomains` from this service. Both are
    effectively irreversible and commit a whole domain; a platform that is one
    tenant of a Department's domain does not get to make that choice. This is
    the one check here that fails on something being too strict.

A self-signed certificate is accepted with a warning: the development path
depends on it, and `--production` is what turns that into a failure.
"""

import argparse
import pathlib
import re
import socket
import ssl
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent

FAILURES = []
WARNINGS = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        for line in str(detail).splitlines():
            print(f"         {line}")
        FAILURES.append(name)


def warn(name, detail):
    print(f"  warn {name}")
    for line in str(detail).splitlines():
        print(f"         {line}")
    WARNINGS.append(name)


def wiring():
    print("MineWatch - is TLS configured?\n")

    tls_compose = ROOT / "docker-compose.tls.yml"
    nginx_tls = ROOT / "web" / "nginx-tls.conf"
    cert_script = ROOT / "deploy" / "make-dev-cert.sh"

    check("docker-compose.tls.yml exists", tls_compose.exists())
    check("web/nginx-tls.conf exists", nginx_tls.exists())
    check("deploy/make-dev-cert.sh exists and is executable",
          cert_script.exists() and cert_script.stat().st_mode & 0o111)
    if not nginx_tls.exists():
        return

    conf = nginx_tls.read_text(encoding="utf-8")

    check("nginx listens on 443 with TLS", "listen 443 ssl" in conf)
    check("a certificate and key are configured",
          "ssl_certificate " in conf and "ssl_certificate_key " in conf)

    protos = re.search(r"ssl_protocols\s+([^;]+);", conf)
    enabled = set((protos.group(1) if protos else "").split())
    check("TLS 1.3 and 1.2 only",
          enabled == {"TLSv1.3", "TLSv1.2"},
          f"configured: {sorted(enabled) or 'none'} — TLS 1.0 and 1.1 are "
          f"withdrawn (RFC 8996)")

    redirect = re.search(r"return\s+(\d{3})\s+https://", conf)
    code = int(redirect.group(1)) if redirect else 0
    check("HTTP redirects permanently to HTTPS", code in (301, 308),
          f"found {code or 'no redirect'}; a 302 is not cached, so every "
          f"first request of every session still leaves over plaintext")

    hsts = re.search(r"Strict-Transport-Security\s+\"([^\"]+)\"", conf)
    value = hsts.group(1) if hsts else ""
    age = re.search(r"max-age=(\d+)", value)
    check("HSTS is set for at least a year",
          bool(age) and int(age.group(1)) >= 31536000,
          f"found {value!r}")
    check("HSTS does not commit the whole domain",
          "preload" not in value and "includeSubDomains" not in value,
          f"{value!r} — both are effectively irreversible and are the "
          f"Department's edge to set, not this service's")

    for header, why in (
        ("X-Content-Type-Options", "MIME sniffing"),
        ("Referrer-Policy", "leaking URLs to third parties"),
        ("Content-Security-Policy", "framing"),
    ):
        check(f"{header} is set", header in conf, f"guards against {why}")

    check("the ACME challenge path stays on HTTP",
          "acme-challenge" in conf,
          "renewal needs it reachable unencrypted, and discovering that "
          "during a renewal — after the old certificate expired — is the "
          "worst time to find out")

    check("proxied upstreams are told the scheme",
          conf.count("X-Forwarded-Proto https") >= 2,
          "without it an upstream builds plain-HTTP URLs into its redirects")

    if tls_compose.exists():
        # Comments stripped before matching. The file explains WHY start-dev
        # is wrong under TLS, and a substring search cannot tell an
        # explanation from a setting -- the same false positive the object
        # store and secrets checks each hit on their own prose.
        tls = "\n".join(re.sub(r"#.*$", "", l)
                        for l in tls_compose.read_text(encoding="utf-8").splitlines())
        check("Keycloak serves its own TLS",
              "KC_HTTPS_CERTIFICATE_FILE" in tls)
        check("Keycloak is not in start-dev under TLS",
              "start-dev" not in tls,
              "start-dev serves plain HTTP and ignores most TLS settings")
        check("Keycloak knows its public URL",
              "KC_HOSTNAME" in tls,
              "it redirects the browser, so it needs the URL the browser "
              "uses rather than the one the container sees")
        check("the API's issuer is HTTPS",
              re.search(r"OIDC_ISSUER:.*https", tls) is not None,
              "the issuer in the token must match what the browser was sent "
              "to, or verification succeeds and the issuer check fails")

    gitignore = (ROOT.parent / ".gitignore").read_text(encoding="utf-8")
    check("private keys cannot be committed",
          any("deploy/tls" in l or l.strip() in ("*.pem", "*.key")
              for l in gitignore.splitlines()),
          "a private key in git history is permanent")


def database_wiring():
    """
    The Postgres half, read out of the overlay rather than from a connection.

    THE CERTIFICATE IS NOT THE POINT; the pg_hba file is. `ssl=on` by itself
    means the server SUPPORTS TLS and still answers anything that declines
    it, so a deployment can believe it is encrypted while a misconfigured
    client reads every lease boundary in clear text. What makes it true is
    hostssl lines and no host lines.
    """
    overlay = (ROOT / "docker-compose.tls.yml").read_text(encoding="utf-8")
    hba_path = ROOT / "deploy" / "pg_hba_tls.conf"

    check("deploy/pg_hba_tls.conf exists", hba_path.exists(),
          "without it the image's generated pg_hba.conf accepts plaintext")
    if hba_path.exists():
        lines = [l.strip() for l in hba_path.read_text(encoding="utf-8")
                 .splitlines() if l.strip() and not l.strip().startswith("#")]
        plaintext = [l for l in lines if l.split()[0] == "host"]
        check("pg_hba has no plaintext `host` line", not plaintext,
              "\n".join(plaintext) + "\n`host` accepts an unencrypted TCP "
              "connection, which is the whole thing this is meant to stop")
        check("pg_hba has hostssl lines",
              any(l.split()[0] == "hostssl" for l in lines),
              "nothing would be accepted at all")
        socket_only = [l for l in lines if l.split()[0] == "local"]
        check("the Unix socket is still usable",
              bool(socket_only),
              "the image's entrypoint, initdb and pg_isready all use it; "
              "without a local line the container cannot start")

    check("the overlay turns ssl on and pins a minimum version",
          "-c ssl=on" in overlay and "ssl_min_protocol_version=TLSv1.2" in overlay,
          "TLS 1.0 and 1.1 are withdrawn (RFC 8996)")
    check("the overlay points Postgres at that pg_hba file",
          "hba_file=" in overlay and "pg_hba_tls.conf" in overlay,
          "mounting the file is not the same as using it")
    check("the API's DSN asks for TLS",
          "sslmode=${PGSSLMODE:-require}" in overlay,
          "a DSN with no sslmode falls back to `prefer`, which silently "
          "accepts plaintext when the server offers it")
    check("the Java service's DSN asks for TLS too",
          "ssl=true" in overlay and "sslmode=${PGSSLMODE:-require}" in overlay,
          "the JDBC driver defaults to no TLS at all")
    check("the certificate covers the database host",
          "DNS.5 = postgis" in (ROOT / "deploy" / "make-dev-cert.sh")
          .read_text(encoding="utf-8"),
          "without `postgis` as a SAN, sslmode=verify-full can never succeed, "
          "so the connection could only ever encrypt and prove nothing about "
          "who answered")


def live_database(dsn):
    """
    Against a running database: is the connection actually encrypted, and is
    an unencrypted one actually refused?

    The second question is the one worth asking. A successful TLS connection
    proves TLS works; it says nothing about whether plaintext works beside it.
    """
    try:
        import psycopg
    except ImportError:
        check("psycopg is available to probe the database", False,
              "pip install 'psycopg[binary]'")
        return
    try:
        with psycopg.connect(dsn) as c:
            row = c.execute("SELECT ssl, version, cipher FROM pg_stat_ssl "
                            "WHERE pid = pg_backend_pid()").fetchone()
    except Exception as e:                                  # noqa: BLE001
        check("the database accepts a TLS connection", False,
              f"{type(e).__name__}: {str(e).splitlines()[0]}")
        return
    check(f"the connection is encrypted ({row[1]}, {row[2]})", bool(row[0]),
          "pg_stat_ssl reports this backend as unencrypted")
    check("and not over a withdrawn protocol version",
          row[1] not in ("TLSv1", "TLSv1.1"), row[1])

    base = dsn.split("?")[0]
    try:
        with psycopg.connect(base + "?sslmode=disable"):
            check("an unencrypted connection is refused", False,
                  "it was accepted. ssl=on without a TLS-only pg_hba means "
                  "the server supports TLS and still answers anything that "
                  "declines it.")
    except Exception as e:                                  # noqa: BLE001
        check("an unencrypted connection is refused",
              "pg_hba" in str(e) or "SSL" in str(e) or "ssl" in str(e),
              f"refused, but not by pg_hba: {type(e).__name__}: {e}")


def live(base):
    print(f"\nMineWatch - what {base} actually negotiates\n")
    host = re.sub(r"^https?://", "", base).split("/")[0]
    hostname, _, port = host.partition(":")
    port = int(port or 443)

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((hostname, port), timeout=15) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as tls:
                version = tls.version()
                cipher = tls.cipher()
                der = tls.getpeercert(binary_form=True)
                cert = tls.getpeercert()
    except Exception as e:                                     # noqa: BLE001
        check(f"a TLS handshake completes with {host}", False,
              f"{type(e).__name__}: {e}")
        return

    check(f"a TLS handshake completes with {host}", True)
    check(f"the negotiated protocol is TLS 1.2 or better ({version})",
          version in ("TLSv1.3", "TLSv1.2"), version)
    print(f"       cipher: {cipher[0] if cipher else 'unknown'}")

    # Self-signed is fine in development and not in production; --production
    # is what makes the distinction, so this only reports.
    strict = ssl.create_default_context()
    try:
        with socket.create_connection((hostname, port), timeout=15) as s2:
            with strict.wrap_socket(s2, server_hostname=hostname):
                check("the certificate chain verifies", True)
    except ssl.SSLCertVerificationError as e:
        warn("the certificate is not trusted",
             f"{e.verify_message or e} — expected for the development "
             f"certificate from deploy/make-dev-cert.sh; a deployment needs "
             f"one issued for its real hostname")
    except Exception as e:                                     # noqa: BLE001
        check("the certificate chain verifies", False, str(e))

    # The SAN extension, read from the DER. getpeercert() returns an empty
    # dict under CERT_NONE whatever the peer actually sent -- it reported "no
    # SAN" against a certificate carrying four -- and CERT_OPTIONAL verifies,
    # which defeats probing an untrusted endpoint at all. The extension's OID
    # is 2.5.29.17, encoded as 06 03 55 1D 11, and its presence is the thing
    # being checked.
    if cert and cert.get("subjectAltName"):
        print(f"       SAN: {', '.join(v for _k, v in cert['subjectAltName'])}")
    elif der:
        check("the certificate carries a SAN extension",
              b"\x06\x03\x55\x1d\x11" in der,
              "browsers reject a certificate without a matching SAN whatever "
              "the CN says — the commonest way a hand-rolled certificate "
              "fails to work at all")

    # HSTS and the security headers, as actually served.
    ctxn = ssl.create_default_context()
    ctxn.check_hostname = False
    ctxn.verify_mode = ssl.CERT_NONE
    try:
        req = urllib.request.Request(base.rstrip("/") + "/")
        with urllib.request.urlopen(req, timeout=20, context=ctxn) as r:
            headers = {k.lower(): v for k, v in r.headers.items()}
    except Exception as e:                                     # noqa: BLE001
        check("the portal answers over HTTPS", False, f"{type(e).__name__}: {e}")
        return
    check("the portal answers over HTTPS", True)

    hsts = headers.get("strict-transport-security", "")
    check("HSTS is served", bool(hsts), "header absent from the response")
    for h in ("x-content-type-options", "referrer-policy",
              "content-security-policy"):
        check(f"{h} is served", h in headers)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--base", help="a running HTTPS endpoint to probe, "
                                   "e.g. https://localhost:8443")
    ap.add_argument("--production", action="store_true",
                    help="an untrusted certificate becomes a failure")
    ap.add_argument("--dsn", help="a database DSN to probe, e.g. "
                                  "postgresql://u:p@localhost:5432/db")
    args = ap.parse_args(argv)

    wiring()
    database_wiring()
    if args.base:
        live(args.base)
    if args.dsn:
        live_database(args.dsn)

    print()
    if args.production and WARNINGS:
        print(f"FAILED - {len(WARNINGS)} warning(s), and --production does "
              f"not accept them")
        return 1
    if FAILURES:
        print(f"FAILED - {len(FAILURES)} problem(s)")
        return 1
    print("PASSED - TLS is configured"
          + (f", and {args.base} negotiates it" if args.base else "")
          + (", and the database refuses plaintext" if args.dsn else "")
          + (f" ({len(WARNINGS)} warning(s))" if WARNINGS else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
