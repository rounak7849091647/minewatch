#!/bin/bash
# A certificate for running the stack over TLS on a laptop.
#
#   ./deploy/make-dev-cert.sh
#   docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d
#
# WHAT THIS IS FOR. Nothing in this stack terminated TLS: the portal, the
# gateway, GeoServer and Keycloak all spoke plain HTTP, and the OIDC flow
# carried an access token over it. On a laptop that is survivable; anywhere
# else it means the token, every query and every lease boundary are readable
# by anything on the path.
#
# WHAT THIS IS NOT. A self-signed certificate is not trust. Browsers will warn
# and should. It exists so the TLS path is exercised, configured and checked
# in development rather than first attempted on the day of deployment — the
# same reason the rest of this repository runs its checks locally.
#
# FOR A REAL DEPLOYMENT, do not run this. Obtain a certificate for the actual
# hostname (Let's Encrypt, or whatever the Department's CA issues), put the
# chain and key at the paths below, and leave everything else the same:
#
#     deploy/tls/fullchain.pem    certificate, then intermediates
#     deploy/tls/privkey.pem      private key, mode 600
#
# Both are gitignored. A private key in git history is permanent, and the one
# bid document that got in cost a filter-repo rewrite (DECISIONS.md D6).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$HERE/tls"
DAYS="${DAYS:-825}"          # the CA/Browser Forum maximum, so habits transfer
HOSTNAME_="${TLS_HOSTNAME:-localhost}"

mkdir -p "$OUT"

if [ -s "$OUT/fullchain.pem" ] && [ -s "$OUT/privkey.pem" ]; then
    echo "certificate already present at $OUT"
    openssl x509 -in "$OUT/fullchain.pem" -noout -subject -dates
    echo "delete both files to regenerate"
    exit 0
fi

command -v openssl >/dev/null || {
    echo "openssl is not on PATH" >&2; exit 1; }

# Subject Alternative Names, not just a CN. A certificate without a matching
# SAN is rejected outright by every current browser, whatever the CN says —
# the commonest way a hand-rolled development certificate fails to work at
# all and sends somebody hunting through nginx instead.
cat > "$OUT/openssl.cnf" <<CONF
[req]
distinguished_name = dn
x509_extensions    = v3
prompt             = no

[dn]
CN = ${HOSTNAME_}
O  = MineWatch (development certificate — not for deployment)

[v3]
subjectAltName   = @alt
basicConstraints = critical, CA:FALSE
keyUsage         = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth

[alt]
DNS.1 = ${HOSTNAME_}
DNS.2 = web
DNS.3 = keycloak
DNS.4 = kong
# Postgres too. A client using sslmode=verify-full checks the hostname against
# the SAN exactly as a browser does, so a certificate without `postgis` on it
# means the database can only ever be reached with verification turned down --
# which is TLS that encrypts and proves nothing about who answered.
DNS.5 = postgis
DNS.6 = api
DNS.7 = java-api
IP.1  = 127.0.0.1
IP.2  = ::1
CONF

openssl req -x509 -newkey rsa:2048 -sha256 -days "$DAYS" -nodes \
    -keyout "$OUT/privkey.pem" -out "$OUT/fullchain.pem" \
    -config "$OUT/openssl.cnf" 2>/dev/null

# Keycloak reads the key directly and refuses a world-readable one.
chmod 600 "$OUT/privkey.pem"
chmod 644 "$OUT/fullchain.pem"

echo "wrote $OUT/fullchain.pem and $OUT/privkey.pem"
openssl x509 -in "$OUT/fullchain.pem" -noout -subject -dates -ext subjectAltName
echo
echo "This is a DEVELOPMENT certificate. Browsers will warn, and should."
