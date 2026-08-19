#!/usr/bin/env bash
# Register the PostGIS store and publish OGC layers in GeoServer.
#
# GeoServer has no declarative bootstrap, so this drives its REST API. Run it
# once after `docker compose up`, when GeoServer is responding.
#
#   ./geoserver/init-geoserver.sh
#
# Verify afterwards:
#   WMS capabilities  http://localhost:8080/geoserver/dmg/wms?service=WMS&version=1.3.0&request=GetCapabilities
#   WFS capabilities  http://localhost:8080/geoserver/dmg/wfs?service=WFS&version=2.0.0&request=GetCapabilities
#
# The bid leans on OGC compliance (§3.1, §4.1, §9.2). Having real
# WMS/WFS capabilities documents to open in front of the Committee is worth
# more than describing them on a slide.

set -euo pipefail

GS="${GS:-http://localhost:8080/geoserver}"
AUTH="${AUTH:-admin:geoserver}"
WS="dmg"
STORE="dmg_postgis"

echo "waiting for GeoServer at ${GS} ..."
for i in $(seq 1 60); do
  if curl -sf -u "$AUTH" "${GS}/rest/about/version.json" >/dev/null 2>&1; then
    echo "  up"
    break
  fi
  [ "$i" -eq 60 ] && { echo "  GeoServer did not come up in time"; exit 1; }
  sleep 5
done

req() {  # method path body
  curl -sS -u "$AUTH" -X "$1" "${GS}$2" \
       -H "Content-Type: application/json" \
       ${3:+-d "$3"} \
       -w " [%{http_code}]\n" || true
}

echo "creating workspace ${WS} ..."
req POST "/rest/workspaces" "{\"workspace\":{\"name\":\"${WS}\"}}"

echo "creating PostGIS datastore ${STORE} (schema: spatial) ..."
req POST "/rest/workspaces/${WS}/datastores" '{
  "dataStore": {
    "name": "'"${STORE}"'",
    "connectionParameters": {
      "entry": [
        {"@key":"host",     "$":"postgis"},
        {"@key":"port",     "$":"5432"},
        {"@key":"database", "$":"dmg_gis"},
        {"@key":"schema",   "$":"spatial"},
        {"@key":"user",     "$":"dmg"},
        {"@key":"passwd",   "$":"dmg"},
        {"@key":"dbtype",   "$":"postgis"},
        {"@key":"Expose primary keys", "$":"true"}
      ]
    }
  }
}'

publish() {  # table title
  echo "publishing layer $1 ..."
  req POST "/rest/workspaces/${WS}/datastores/${STORE}/featuretypes" '{
    "featureType": {
      "name": "'"$1"'",
      "nativeName": "'"$1"'",
      "title": "'"$2"'",
      "srs": "EPSG:4326",
      "enabled": true
    }
  }'
}

publish "lease_boundary"   "Mining Lease Boundaries"
publish "reference_layer"  "Regulatory Reference Layers"
publish "dgps_survey"      "DGPS Survey Points"

echo
echo "done. OGC endpoints:"
echo "  WMS  ${GS}/${WS}/wms?service=WMS&version=1.3.0&request=GetCapabilities"
echo "  WFS  ${GS}/${WS}/wfs?service=WFS&version=2.0.0&request=GetCapabilities"
