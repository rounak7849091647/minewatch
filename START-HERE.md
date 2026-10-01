# MineWatch — what this folder is, and how to run it

A working Web-GIS platform for monitoring mineral extraction across Telangana,
Odisha and Andhra Pradesh: lease boundaries against surveyed pits, overburden
dumps, subsidence over habitation, forest violations, royalty and grade
slippage, satellite change detection, and 360° site photography.

**All data is synthetic.** The coordinates are real places; every mine,
operator, boundary, tonne and rupee is fabricated.

## Two ways to run it

### 1. Python only, no Docker (fastest — about a minute)

```bash
pip install "shapely>=2,<3"
cd coalfield-platform
python data/preview_server.py --port 8000
```

Open <http://localhost:8000>. One Python process serves both the portal and the
API, computing every spatial answer live with Shapely. There is no login: the
server reports `"auth": "disabled"` and the portal opens straight into the map.

The portal is already built into `coalfield-platform/web/dist`. To rebuild it
after changing the front end: `cd coalfield-platform/web && npm ci && npm run build`.

### 2. The full stack, in Docker (the real thing)

```bash
cd coalfield-platform
docker compose up -d --build
./geoserver/init-geoserver.sh      # publishes the OGC layers; not optional
python data/configure_gateway.py \
    --keycloak http://localhost:8081 \
    --kong-admin http://localhost:8003    # also not optional
```

### Over TLS

Nothing above terminates TLS — the portal, the gateway, GeoServer and
Keycloak all speak plain HTTP, and the OIDC flow carries an access token over
it. On a laptop that is survivable; anywhere else it means the token, every
query and every lease boundary are readable by anything on the path.

```bash
./deploy/make-dev-cert.sh
docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d
./geoserver/init-geoserver.sh
python data/configure_gateway.py --keycloak https://localhost:8543 \
    --kong-admin http://localhost:8003 --ca-bundle deploy/tls/fullchain.pem
python data/check_tls.py --base https://localhost:8443
```

| Surface | URL |
|---|---|
| Portal | <https://localhost:8443> |
| Keycloak | <https://localhost:8543> |

`deploy/make-dev-cert.sh` writes a **self-signed** certificate. Browsers will
warn, and should. For a deployment, do not run it: put a real chain and key at
`deploy/tls/fullchain.pem` and `deploy/tls/privkey.pem` and change nothing
else. Both paths are gitignored — a private key in git history is permanent.

Every tool that reaches a running deployment takes `--ca-bundle` (verify
against your CA) or `--insecure` (the development certificate only). Neither
is the default.

**Two things TLS here does not cover**, stated rather than implied: traffic
*between* containers is still plain HTTP inside the compose network, and
Postgres accepts unencrypted connections. On one host that network is a
loopback bridge; across hosts it is not.

**Both post-start steps are required.** Kong runs with `KONG_DATABASE=off`
and no declarative config file, so until `configure_gateway.py` loads the
routes and the realm's signing key it proxies nothing and every call through
the gateway is a 404. GeoServer publishes no layers until its script runs.
Neither is run by `docker compose up`, and both must be run again after a
`docker compose down -v`.

| Surface | URL |
|---|---|
| Portal | <http://localhost:5173> |
| API docs | <http://localhost:8000/docs> |
| GeoServer | <http://localhost:8080/geoserver> (`admin` / `geoserver`) |
| Keycloak | <http://localhost:8081> (`admin` / `admin`) |
| Gateway (Kong) | <http://localhost:8002> |
| PostGIS | `localhost:5432` — `coal` / `coal` / `coalwatch` |

This one asks you to sign in. Three demo officers show what server-side
jurisdiction means — the same URL returns different data to each:

| Username | Password | Sees |
|---|---|---|
| `field.officer` | `field` | district 3 only, no subsidence or eco-sensitive layers |
| `area.officer` | `area` | district 3, including sensitive layers |
| `executive` | `exec` | every district, every layer |

Every credential in this folder is a prototype value. **Change all of them
before this is reachable from anything but localhost.**

## What is in here

| Path | What it holds |
|---|---|
| `coalfield-platform/README.md` | The full technical documentation — start here for detail |
| `coalfield-platform/api/` | FastAPI service, 89 endpoints over PostGIS (83 read-only, plus the enforcement case writes) |
| `coalfield-platform/web/` | React 18 + OpenLayers 9 portal |
| `coalfield-platform/db/` | Schema, seed, change detection, and the security policies |
| `coalfield-platform/data/` | Seed generator, preview server, data pipelines, and every check |
| `coalfield-platform/keycloak/`, `kong/` | Identity realm and API gateway configuration |
| `coalfield-platform/contract/` | The frozen API contract (OpenAPI 3.0) |
| `coalfield-platform/geoserver/` | Layer publication script |
| `gis/` | Earlier prototype and planning documents from the original handover |
| `.github/workflows/ci.yml` | The checks that run on every change |
| `DECISIONS.md` | Decisions taken and why |

## Running it on real ground

The 140 seeded mines are invented. These three commands are the path a real
Directorate's data takes through the platform, and none of them touch the
demonstration seed:

```bash
# 1. Load the sanctioned boundaries. Refuses anything it cannot vouch for.
python data/ingest_leases.py --features leases.geojson \
    --source "Telangana DGM" --authoritative \
    --map lease_id=LEASE_NO,lessee=LESSEE_NM,mineral=MINERAL,area_ha=AREA_HA,status=STATUS,granted_on=GRANT_DT,expires_on=EXPIRY_DT

# 2. Real Sentinel-2, split on the sanctioned boundary.
python data/detect_leases.py --register data/lease_register.json

# 3. The loop: new imagery -> re-examine -> queue for an officer.
python data/monitor.py --register data/lease_register.json --every 6h
```

A Directorate export arrives as **KML**, not GeoJSON — PARIVESH's own SOP is
written around Google Earth Pro — so `--features` takes `.kml` and `.kmz` too.
Use `--placemark` with it: a forest-clearance KML holds the lease boundary
*and* the overburden dump, crusher pad and topsoil stack, and importing it
whole invents six overlapping leases per mine.

To run the detector over real ground without any register at all:

```bash
python data/aoi_plan.py --state Telangana --state Odisha   # from real mapped workings
python data/detect_real.py --aoi-file data/aoi_plan.json --years 3
python data/detect_real_sites.py --change data/real_change.json
```

**`--authoritative` is the whole hinge.** Without it the register is treated as
outlines standing in for boundaries, and nothing downstream will say a lease
was breached — it reports change beyond the mapped outline instead. That is not
a formality: an OSM tracing presented as a lease line is fabricated authority,
and `data/check_lease_detection.py` fails if the code ever blurs the two.

`data/monitor.py` stops one step short of accusing anyone. It writes a review
queue; an officer opens a case from an entry in it. Cases are writable
(`POST /api/v1/enforcement/cases`), their evidence is frozen at open, and every
change is hash-chained — `GET /api/v1/enforcement/audit/verify` walks the chain
and reports the first row that does not verify.

In the portal that is the **Queue** tab — what the watcher found and nobody
has looked at, with **Open case** on each entry — and the **Cases** tab for
what was done about it. A queue that was never built and a queue that is empty
render differently on purpose: the first means nothing has looked, the second
means nothing crossed the threshold.

The **Real data** tab now carries the detector's measured discriminating
power beside the findings it qualifies (`GET /api/v1/detector/calibration`),
because an officer deciding whether to act on a detection is entitled to know
the method separates mining from everything else by about a factor of two.

**Open case** also appears on any worklist row.
The preview server has no sign-in, so the name recorded against each action is
a claim rather than an identity; the portal marks those *(claimed)* instead of
hiding it.

## Checking that it works

These run without a database, Docker or a network, and each one fails loudly
when what it guards is broken:

```bash
cd coalfield-platform
python data/validate_seed.py        # geometry, and every planted violation is real
python data/check_api_parity.py     # both backends offer the same API
python data/check_api_runtime.py    # every handler runs, every statement parses
python data/check_dockerfile.py     # the image carries what the API imports
python data/check_identity.py       # the API refuses the right requests
python data/check_gateway.py --static-only   # the Keycloak realm is valid
python data/contract.py check       # routes and parameters match the frozen contract
python data/check_lease_ingest.py   # the lease importer refuses what it must
python data/check_lease_detection.py # the boundary split, against a hand-computed answer
python data/check_cases.py          # the workflow holds; the audit chain catches tampering
python data/check_case_parity.py    # both backends enforce the same case rules
python data/check_calibration.py    # the separation arithmetic, against a known answer
python data/check_objectstore.py    # object keys cannot escape; OCR cannot invent text
```

## Document binaries

The platform holds document metadata and page text. To serve the actual PDFs,
point it at a store — the vendor stays your decision, because the same module
speaks both:

```bash
export MINEWATCH_OBJECT_STORE=file:///var/lib/minewatch/objects
export MINEWATCH_OBJECT_STORE=s3://bucket?endpoint=https://minio.internal
```

`GET /api/v1/storage/status` reports whether a store is configured and whether
any OCR engine is installed. **No OCR engine ships with this.** With none
installed, scanned pages stay `ocr_required` and their text stays NULL rather
than becoming an empty string — a search that silently returns nothing is
indistinguishable from a mine with no documents, and `api/extraction.py` reads
royalty figures out of that text.

One more needs the network, because it measures the detector against real
imagery rather than checking code:

```bash
python data/calibrate.py            # why the threshold is what it is
```

With the preview server running, these check it end to end:

```bash
python data/check_api_live.py --base http://127.0.0.1:8000
python data/contract.py check --base http://127.0.0.1:8000
```

The rest — PostGIS row-level security, GeoServer publication, the Docker build,
Keycloak and the gateway — needs containers, and runs in GitHub Actions
(`.github/workflows/ci.yml`) across four jobs.

## Two things left out of this bundle

1. **Two large drone orthophotos** (`karenkapura_rajasthan_cog.tif`, 221 MB and
   `ramechap_survey_cog.tif`, 50 MB). One is included —
   `data/imagery/sadanand_cog.tif`, a 10.4 cm drone survey of a quarry in Andhra
   Pradesh — so the high-resolution imagery layer works out of the box. See
   `data/imagery/README.md` for where the others come from; all three are
   CC-BY 4.0 from OpenAerialMap.
2. **`node_modules`, `__pycache__` and build working files.** Restore the first
   with `npm ci` inside `coalfield-platform/web`.
