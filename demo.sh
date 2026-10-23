#!/usr/bin/env bash
# MineWatch — bring the demonstration up, check it, and say so.
#
#   ./demo.sh start     bring everything up and configure it  (first run: ~6 min)
#   ./demo.sh status    what is running, and is it answering
#   ./demo.sh stop      stop everything, keep the data
#   ./demo.sh reset     stop and DELETE the database, then start clean
#   ./demo.sh logs api  tail one service's logs
#
# WHY THIS EXISTS. `docker compose up` is not enough on its own, and the two
# steps it misses are both invisible until somebody is watching:
#
#   * GeoServer has no layers until ./geoserver/init-geoserver.sh publishes
#     them, and the portal's nginx will not even START unless the GeoServer
#     container is running -- it resolves the hostname at boot.
#   * Kong starts with an EMPTY configuration. data/configure_gateway.py
#     pushes it after Keycloak has imported the realm, because the realm's
#     signing key does not exist before that. Kong holds that configuration
#     in memory only, so it is lost on every restart of that container and
#     the portal then answers 404 for everything.
#
# This script does both, in order, waits for the things that need waiting
# for, and checks the result rather than assuming it.
set -uo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/coalfield-platform" || exit 1

PORTAL="http://localhost:5173"
KEYCLOAK="http://localhost:8081"
BOLD=$'\033[1m'; GREEN=$'\033[32m'; RED=$'\033[31m'; DIM=$'\033[2m'; OFF=$'\033[0m'

say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✓%s %s\n' "$GREEN" "$OFF" "$*"; }
bad()  { printf '  %s✗%s %s\n' "$RED" "$OFF" "$*"; }
step() { printf '\n%s%s%s\n' "$BOLD" "$*" "$OFF"; }
dim()  { printf '    %s%s%s\n' "$DIM" "$*" "$OFF"; }

need_docker() {
    if ! docker info >/dev/null 2>&1; then
        bad "Docker is not running."
        dim "Start Docker Desktop (or: colima start) and run this again."
        exit 1
    fi
}

# WHICH PORTS MAY MOVE, AND WHICH MAY NOT.
#
# The portal (5173), Keycloak (8081) and the gateway (8002) are PINNED by the
# redirect URIs in keycloak/realm-minewatch.json: sign-in sends the browser
# to Keycloak and back, and Keycloak refuses a redirect it has not been told
# about. If one of those is taken, something else has to move.
#
# The rest are published only for direct access -- psql, the GeoServer admin
# page, the API's own /docs -- and nothing in the demonstration goes through
# them. A developer machine commonly has PostgreSQL on 5432 already, so this
# finds a free port and writes it to .env rather than asking anybody to stop
# their own database.
#
# RESERVED is what a replacement port may never be. The first version of this
# searched upward from 8080 and picked 8081 -- Keycloak's -- because Keycloak
# was not running yet, which would have broken sign-in in front of whoever
# was watching.
RESERVED="5173 8081 8002 8003 8090 8443 8543 8880"

port_holder() {  # port -> "ours", or a description, or non-zero if free
    local pid name
    pid=$(lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null | head -1)
    [ -n "$pid" ] || return 1
    # OUR OWN containers holding their own ports is fine. Matching any
    # container is not: another docker project on this machine publishes 8080
    # too, and reporting that as "already ours" sent the stack into a compose
    # failure that reads like a Docker bug.
    #
    # Captured and matched, not piped into grep -q. This one is in fact safe --
    # seven containers of port mappings fit the 64 KB pipe buffer, so docker ps
    # finishes writing and exits before grep can break the pipe under it -- but
    # "safe because the output is smaller than a pipe buffer" is an argument I
    # would rather not have to make again, having just got it wrong where the
    # output was 200 KB. See wms_ok.
    local published
    published=$(docker ps --filter 'name=coalwatch-' --format '{{.Ports}}' 2>/dev/null)
    case "$published" in
        *":$1->"*) echo ours; return 0 ;;
    esac
    name=$(ps -p "$pid" -o comm= 2>/dev/null | head -1 | sed 's|.*/||' | cut -c1-20)
    echo "${name:-another process} (pid $pid)"
}

is_reserved() { case " $RESERVED " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

free_port_from() {  # first free, unreserved port at or after $1
    local p=$1
    while [ "$p" -lt 65000 ]; do
        if ! is_reserved "$p" &&
           ! lsof -nP -iTCP:"$p" -sTCP:LISTEN -t >/dev/null 2>&1; then
            echo "$p"; return
        fi
        p=$((p + 1))
    done
}

check_ports() {
    step "Checking the ports this needs"
    local blocked=0 holder port what var base new chosen moved=""

    # Fixed: these cannot move, so a clash is fatal.
    while read -r port what; do
        [ -n "$port" ] || continue
        if holder=$(port_holder "$port"); then
            if [ "$holder" = ours ]; then ok "$port ($what) — already ours"
            else bad "$port ($what) is taken by $holder"; blocked=1; fi
        else
            ok "$port ($what) is free"
        fi
    done <<'FIXED'
5173 the portal
8081 sign-in (Keycloak)
8002 the gateway
FIXED

    # Movable: a clash picks another port and records it.
    while read -r var base what; do
        [ -n "$var" ] || continue
        # A choice already recorded is kept, so restarting does not shuffle
        # the ports. Without this the second run saw its OWN container on the
        # replacement port, moved again, and psql was somewhere new every time.
        chosen=$(grep "^$var=" .env 2>/dev/null | tail -1 | cut -d= -f2)
        if [ -n "$chosen" ] && [ "$chosen" != "$base" ]; then
            if holder=$(port_holder "$chosen") && [ "$holder" != ours ]; then
                new=$(free_port_from $((chosen + 1)))
                set_env "$var" "$new"
                ok "$base ($what) — $chosen now taken by $holder, using $new"
            else
                ok "$base ($what) — using $chosen, as recorded in .env"
            fi
            moved=yes
            continue
        fi
        if holder=$(port_holder "$base"); then
            if [ "$holder" = ours ]; then ok "$base ($what) — already ours"; continue; fi
            new=$(free_port_from $((base + 1)))
            set_env "$var" "$new"
            ok "$base ($what) is taken by $holder — using $new instead"
            moved=yes
        else
            ok "$base ($what) is free"
        fi
    done <<'MOVABLE'
POSTGRES_PORT 5432 PostgreSQL
GEOSERVER_PORT 8080 GeoServer
API_PORT 8000 the API
JAVA_API_PORT 8090 the Java service
KONG_ADMIN_PORT 8003 the gateway admin
MOVABLE

    [ -n "$moved" ] && dim "recorded in coalfield-platform/.env — nothing in the demo uses these"

    if [ "$blocked" = 1 ]; then
        say ""
        bad "A port the SIGN-IN depends on is taken, and it cannot be moved."
        dim "keycloak/realm-minewatch.json pins the redirect to these ports."
        dim "Find what is holding it:  lsof -nP -iTCP:5173 -sTCP:LISTEN"
        dim "If it is another docker project:  docker ps   then  docker stop <name>"
        exit 1
    fi
}

set_env() {  # key value -- written so the choice survives a restart
    touch .env
    if grep -q "^$1=" .env 2>/dev/null; then
        sed -i.bak "s|^$1=.*|$1=$2|" .env && rm -f .env.bak
    else
        printf '%s=%s\n' "$1" "$2" >> .env
    fi
}

wait_for() {  # label  seconds  command...
    local label=$1 limit=$2; shift 2
    local waited=0
    printf '    waiting for %s ' "$label"
    while [ "$waited" -lt "$limit" ]; do
        if "$@" >/dev/null 2>&1; then printf ' ready\n'; return 0; fi
        printf '.'
        sleep 5; waited=$((waited + 5))
    done
    printf ' TIMED OUT after %ss\n' "$limit"
    return 1
}

db_seeded() {
    # ASK THE DATABASE, do not read its logs. The first version of this
    # counted "ready to accept connections" lines and waited for two, on the
    # theory that one is logged while initialising and one when genuinely
    # open. That is a proxy for the real condition and it was wrong on this
    # image: the database was fully seeded with 140 mines while the log had
    # said it once. Counting the rows that have to be there tests the thing
    # itself, and cannot be wrong about it.
    local n
    n=$(docker exec coalwatch-postgis psql -U "${POSTGRES_USER:-coal}" \
            -d "${POSTGRES_DB:-coalwatch}" -h /var/run/postgresql \
            -tAc 'SELECT count(*) FROM mine_master.mine' 2>/dev/null)
    [ -n "$n" ] && [ "$n" -gt 0 ] 2>/dev/null
}

http_ok() { curl -fs -o /dev/null "$1" 2>/dev/null; }

# Where GeoServer ended up. check_ports may have moved it off 8080 and recorded
# the choice in .env; publishing and checking must agree about that, so they
# both ask here rather than each re-deriving it.
gs_base() {
    local p
    p=$(grep '^GEOSERVER_PORT=' .env 2>/dev/null | tail -1 | cut -d= -f2)
    echo "http://localhost:${p:-8080}/geoserver"
}

# Not "is GeoServer up". An empty workspace answers GetCapabilities with a
# perfectly valid document that lists no layers at all, and the map then comes
# up blank with every container healthy -- which is exactly how a blank map
# once got past this script and under the banner saying Ready. So look for a
# layer we actually publish.
#
# Note there is no pipe into grep here, and that is not a style preference.
# `curl ... | grep -q` under `set -o pipefail` reports FAILURE when it
# succeeds: grep -q exits the moment it matches, curl loses the pipe it was
# still writing 200 KB into and dies of SIGPIPE with status 23, and pipefail
# takes the rightmost non-zero status. The first version of this function did
# exactly that and announced a blank map over a perfectly good one. It passed
# when I tried it by hand, because my interactive shell is zsh and the race
# falls the other way there. Read the document into a variable and match on it.
wms_ok() {
    local caps
    caps=$(curl -fs "$(gs_base)/minewatch/wms?service=WMS&version=1.3.0&request=GetCapabilities" \
           2>/dev/null) || return 1
    case "$caps" in *"<Name>mine_boundary</Name>"*) return 0 ;; esac
    return 1
}

start() {
    need_docker
    check_ports

    step "Starting the containers"
    dim "first run builds images and seeds the database — about 6 minutes"
    docker compose up -d --build || { bad "compose failed"; exit 1; }

    step "Waiting for the database to finish seeding"
    wait_for "PostGIS" 420 db_seeded || {
        bad "the database did not finish seeding"
        dim "look at it with:  ./demo.sh logs postgis"
        exit 1; }
    ok "database seeded"

    step "Waiting for Keycloak"
    wait_for "Keycloak" 180 http_ok \
        "$KEYCLOAK/realms/minewatch/.well-known/openid-configuration" || {
        bad "Keycloak did not come up"; dim "./demo.sh logs keycloak"; exit 1; }
    ok "Keycloak is serving the minewatch realm"

    step "Publishing the map layers to GeoServer"
    # AT THE PORT WE ACTUALLY CHOSE. init-geoserver.sh defaults to
    # localhost:8080, and this script moves GeoServer when something already
    # holds that port -- so on a machine with a conflict the publication
    # waited two minutes for a GeoServer that was healthy on another port and
    # then reported the map would be blank. The container is reachable from
    # here on whatever we recorded.
    if GS="$(gs_base)" \
       ./geoserver/init-geoserver.sh >/tmp/minewatch-geoserver.log 2>&1; then
        ok "layers published"
    else
        bad "GeoServer publication failed — the map's WMS layers will be blank"
        dim "full output in /tmp/minewatch-geoserver.log"
    fi

    step "Configuring the gateway"
    dim "Kong holds this in memory, so it is redone on every start"
    if python3 data/configure_gateway.py >/tmp/minewatch-gateway.log 2>&1; then
        ok "gateway configured against the realm's current signing key"
    else
        bad "gateway configuration FAILED — the portal will answer 404"
        dim "full output in /tmp/minewatch-gateway.log"
        tail -5 /tmp/minewatch-gateway.log | sed 's/^/    /'
        exit 1
    fi

    status
}

status() {
    step "Is it answering?"
    local bad_count=0
    http_ok "$PORTAL/"                 && ok "portal        $PORTAL" \
                                       || { bad "portal is not answering"; bad_count=1; }
    http_ok "$PORTAL/api/v1/health"    && ok "API through the gateway" \
                                       || { bad "the API is not reachable through the portal — gateway not configured?"; bad_count=1; }
    http_ok "$KEYCLOAK/realms/minewatch/.well-known/openid-configuration" \
                                       && ok "sign-in         $KEYCLOAK" \
                                       || { bad "Keycloak is not answering"; bad_count=1; }
    wms_ok                             && ok "map layers      $(gs_base)" \
                                       || { bad "the map's WMS layers are missing — the map will come up blank"; bad_count=1; }

    say ""
    docker compose ps --format '  {{.Name}}\t{{.Status}}' 2>/dev/null

    if [ "$bad_count" = 0 ]; then
        cat <<BANNER

${BOLD}Ready. Open ${PORTAL}${OFF}

  Sign in with one of these. They see different things, which is the point:

    executive      / exec     every district, and the sensitive layers
    area.officer   / area     one district, sensitive layers allowed
    field.officer  / field    one district, no sensitive layers

  Worth showing, in this order:
    1. Sign in as executive  — the map, the layer list, a mine's panel
    2. Compliance analysis   — "Pit beyond sanctioned boundary"
    3. Map layers ▤ button   — the attribute table behind a layer
    4. File tab              — upload a document, then clear it in Approvals
    5. File > Export         — download a GeoPackage, open it in QGIS
    6. Sign out, sign in as field.officer — the same screens, fewer mines

  ${DIM}All data is synthetic. Nothing here is a statutory record.${OFF}
BANNER
    else
        say ""
        bad "Not ready. Try:  ./demo.sh start"
    fi
    # start() ends in status(), so this is also how a failed start reports
    # itself to whoever ran it -- a shell, or CI.
    return "$bad_count"
}

stop() {
    need_docker
    step "Stopping (the database is kept)"
    docker compose stop
    ok "stopped — ./demo.sh start brings it back"
}

reset() {
    need_docker
    step "Deleting the database and starting clean"
    say "  This removes every document, return and case filed in the demo."
    printf '  Type RESET to confirm: '
    read -r answer
    [ "$answer" = "RESET" ] || { say "  cancelled"; exit 0; }
    docker compose down -v
    start
}

case "${1:-start}" in
    start)  start ;;
    status) need_docker; status ;;
    stop)   stop ;;
    reset)  reset ;;
    logs)   docker compose logs -f --tail 80 "${2:-}" ;;
    *)      say "usage: ./demo.sh [start|status|stop|reset|logs <service>]" ;;
esac
