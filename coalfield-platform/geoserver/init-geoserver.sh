#!/usr/bin/env bash
# Register the PostGIS store, publish OGC layers, and install styles.
#
# GeoServer has no declarative bootstrap, so this drives its REST API. Run once
# after `docker compose up`, when GeoServer is responding:
#
#   ./geoserver/init-geoserver.sh
#
# The portal's reference layers are served through GeoServer WMS, so this is
# NOT optional decoration — skip it and the map comes up without them.
#
# Every REST call is checked. The obvious way to write this helper is to end it
# in `|| true` so a curl failure doesn't kill the script under `set -e`; the
# cost is that a 500 on the datastore create then looks exactly like success,
# and you find out in front of an audience. Here anything outside the expected
# codes aborts.
#
# Run it as many times as you like: see ensure() for why that needs more than
# a list of acceptable status codes.

set -euo pipefail

GS="${GS:-http://localhost:8080/geoserver}"
# Built from the same variables docker-compose.yml passes GeoServer, so a
# changed admin password does not leave this script hanging on a retry
# loop against a credential nobody uses any more. AUTH still overrides
# both, for a deployment that keeps its GeoServer elsewhere.
GS_USER="${GEOSERVER_ADMIN_USER:-admin}"
GS_PASSWORD="${GEOSERVER_ADMIN_PASSWORD:-geoserver}"
AUTH="${AUTH:-$GS_USER:$GS_PASSWORD}"
WS="minewatch"
STORE="minewatch_postgis"

PGHOST="${PGHOST:-postgis}"
# The database GeoServer reads through. These fall back to the same compose
# defaults as everything else, so `docker compose up` then this script still
# works untouched on a laptop -- but a deployment that changed POSTGRES_*
# gets a datastore that can actually connect, instead of a 500 on the first
# layer and a workspace left half-built.
PGDB="${PGDB:-${POSTGRES_DB:-coalwatch}}"
PGUSER="${PGUSER:-${POSTGRES_USER:-coal}}"
PGPASS="${PGPASS:-${POSTGRES_PASSWORD:-coal}}"

fail() { echo "  ERROR: $*" >&2; exit 1; }

# req METHOD PATH [BODY] [CONTENT_TYPE] [ACCEPTABLE_CODES...]
req() {
  local method="$1" path="$2" body="${3:-}" ctype="${4:-application/json}"
  shift 4 || true
  local accept=("$@")
  [ ${#accept[@]} -eq 0 ] && accept=(200 201)

  local code
  if [ -n "$body" ]; then
    code=$(curl -sS -o /tmp/gs_out -w '%{http_code}' -u "$AUTH" -X "$method" \
                "${GS}${path}" -H "Content-Type: ${ctype}" -d "$body")
  else
    code=$(curl -sS -o /tmp/gs_out -w '%{http_code}' -u "$AUTH" -X "$method" \
                "${GS}${path}")
  fi

  for ok in "${accept[@]}"; do
    if [ "$code" = "$ok" ]; then
      echo "  [$code] $method $path"
      return 0
    fi
  done
  echo "  [$code] $method $path" >&2
  sed -n '1,10p' /tmp/gs_out >&2 || true
  fail "unexpected status $code (accepted: ${accept[*]})"
}

# ensure RESOURCE COLLECTION BODY [CONTENT_TYPE]
#
# Create it if it is absent, bring it into line if it is already there.
#
# GeoServer has no create-or-update verb, and its conflict codes are not the
# ones you would guess. A second POST of an existing workspace is 409, but of a
# datastore, featuretype or style it is a bare 500 with the reason only in the
# body -- so this script, which accepted 201 and 409 throughout, could not in
# fact be run twice, whatever the comment on the workspace used to claim. It
# died on the datastore, and the map came up with no reference layers at all.
#
# Widening the accepted codes to include 500 would have made the re-run quiet
# and also swallowed a store that cannot reach the database, which is the one
# failure this script exists to catch. So decide it by asking first: PUT what
# is there, POST what is not, and still refuse anything unexpected. The PUT
# matters on its own -- a datastore left over from a run against a different
# POSTGRES_DB is converged onto the database we are actually using, instead of
# being kept because something of that name happened to exist.
ensure() {
  local resource="$1" collection="$2" body="$3" ctype="${4:-application/json}"
  local code
  code=$(curl -sS -o /dev/null -w '%{http_code}' -u "$AUTH" "${GS}${resource}.json")
  case "$code" in
    200) req PUT  "$resource"   "$body" "$ctype" 200 201 ;;
    404) req POST "$collection" "$body" "$ctype" 201     ;;
    *)   fail "cannot tell whether ${resource} exists: GET returned $code" ;;
  esac
}

echo "waiting for GeoServer at ${GS} ..."
for i in $(seq 1 60); do
  if curl -sf -u "$AUTH" "${GS}/rest/about/version.json" >/dev/null 2>&1; then
    echo "  up"
    break
  fi
  [ "$i" -eq 60 ] && fail "GeoServer did not come up in time"
  sleep 5
done

echo "creating workspace ${WS} ..."
ensure "/rest/workspaces/${WS}" "/rest/workspaces" \
    "{\"workspace\":{\"name\":\"${WS}\"}}"

echo "creating PostGIS datastore ${STORE} ..."
ensure "/rest/workspaces/${WS}/datastores/${STORE}" \
       "/rest/workspaces/${WS}/datastores" "{
  \"dataStore\": {
    \"name\": \"${STORE}\",
    \"connectionParameters\": {
      \"entry\": [
        {\"@key\":\"host\",     \"\$\":\"${PGHOST}\"},
        {\"@key\":\"port\",     \"\$\":\"5432\"},
        {\"@key\":\"database\", \"\$\":\"${PGDB}\"},
        {\"@key\":\"schema\",   \"\$\":\"spatial\"},
        {\"@key\":\"user\",     \"\$\":\"${PGUSER}\"},
        {\"@key\":\"passwd\",   \"\$\":\"${PGPASS}\"},
        {\"@key\":\"dbtype\",   \"\$\":\"postgis\"},
        {\"@key\":\"Expose primary keys\", \"\$\":\"true\"}
      ]
    }
  }
}"

PUBLISHED=()

publish() {  # table title
  echo "publishing layer $1 ..."
  PUBLISHED+=("$1")
  ensure "/rest/workspaces/${WS}/datastores/${STORE}/featuretypes/$1" \
         "/rest/workspaces/${WS}/datastores/${STORE}/featuretypes" "{
    \"featureType\": {
      \"name\": \"$1\",
      \"nativeName\": \"$1\",
      \"title\": \"$2\",
      \"srs\": \"EPSG:4326\",
      \"enabled\": true
    }
  }"
}

publish "mine_boundary"    "Coal Mine Lease Boundaries"
publish "reference_layer"  "Regulatory Reference Layers"
publish "working_pit"      "Surveyed Working Pits"
publish "ob_dump"          "Overburden Dumps"
publish "subsidence_zone"  "Subsidence Zones"
# Was "coal_seam". The multi-mineral migration renamed the table to
# spatial.ore_seam and this line was never updated, so GeoServer was asked to
# publish a table that did not exist -- which it reads as a request to CREATE
# one, and refuses with "no attributes were specified". The first run of the
# full stack in CI stopped here. data/check_api_parity.py now checks every
# table this script publishes against db/01_schema.sql.
publish "ore_seam"         "Ore Seams"
publish "forest_diversion" "Forest Diversion Areas (FC Act)"
publish "dgps_survey"      "DGPS Survey Points"

# ---------------------------------------------------------------------------
# Styles. Without these WMS renders everything in default grey, which rather
# undercuts the point of serving the reference layers through OGC at all.
# ---------------------------------------------------------------------------

sld_poly() {  # name fill stroke opacity
  cat <<SLD
<?xml version="1.0" encoding="UTF-8"?>
<StyledLayerDescriptor version="1.0.0"
  xmlns="http://www.opengis.net/sld" xmlns:ogc="http://www.opengis.net/ogc">
  <NamedLayer><Name>$1</Name><UserStyle><Title>$1</Title><FeatureTypeStyle><Rule>
    <PolygonSymbolizer>
      <Fill>
        <CssParameter name="fill">$2</CssParameter>
        <CssParameter name="fill-opacity">$4</CssParameter>
      </Fill>
      <Stroke>
        <CssParameter name="stroke">$3</CssParameter>
        <CssParameter name="stroke-width">1.2</CssParameter>
      </Stroke>
    </PolygonSymbolizer>
  </Rule></FeatureTypeStyle></UserStyle></NamedLayer>
</StyledLayerDescriptor>
SLD
}

install_style() {  # name fill stroke opacity
  echo "installing style $1 ..."
  ensure "/rest/workspaces/${WS}/styles/$1" "/rest/workspaces/${WS}/styles" \
      "{\"style\":{\"name\":\"$1\",\"filename\":\"$1.sld\"}}"
  req PUT "/rest/workspaces/${WS}/styles/$1" "$(sld_poly "$1" "$2" "$3" "$4")" \
      "application/vnd.ogc.sld+xml" 200 201
}

install_style "cw_reference" "#15803d" "#14532d" "0.30"
install_style "cw_mine"      "#0f766e" "#134e4a" "0.35"
install_style "cw_dump"      "#a16207" "#78350f" "0.45"
install_style "cw_subsidence" "#be185d" "#831843" "0.35"

assign_style() {  # layer style
  req PUT "/rest/layers/${WS}:$1" \
      "{\"layer\":{\"defaultStyle\":{\"name\":\"${WS}:$2\"}}}" \
      "application/json" 200 201
}

assign_style "reference_layer" "cw_reference"
assign_style "mine_boundary"   "cw_mine"
assign_style "ob_dump"         "cw_dump"
assign_style "subsidence_zone" "cw_subsidence"

# ---------------------------------------------------------------------------
# Verify. Publishing without checking that the capabilities document actually
# lists the layers is how you discover a broken store at the worst moment.
# ---------------------------------------------------------------------------

echo "verifying WFS capabilities ..."
caps=$(curl -sf -u "$AUTH" \
  "${GS}/${WS}/wfs?service=WFS&version=2.0.0&request=GetCapabilities") \
  || fail "GetCapabilities did not return successfully"

# Every layer this script published, not a hand-picked four. A fixed subset
# certifies the layers it names and says nothing about the rest.
# Matched on a variable rather than piped into grep -q: with pipefail set, the
# early exit of grep -q on a match leaves the left-hand side of the pipe with a
# broken pipe, and the pipeline then reports the failure of a successful match.
# demo.sh had precisely this bug and claimed these layers were missing.
for layer in "${PUBLISHED[@]}"; do
  case "$caps" in
    *"${WS}:${layer}"*) echo "  ok  ${WS}:${layer}" ;;
    *) fail "layer ${layer} is missing from the WFS capabilities document" ;;
  esac
done

echo
echo "done. OGC endpoints:"
echo "  WMS  ${GS}/${WS}/wms?service=WMS&version=1.3.0&request=GetCapabilities"
echo "  WFS  ${GS}/${WS}/wfs?service=WFS&version=2.0.0&request=GetCapabilities"
