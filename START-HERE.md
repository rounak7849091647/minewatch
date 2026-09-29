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
```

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
| `coalfield-platform/api/` | FastAPI service, 83 read-only endpoints over PostGIS |
| `coalfield-platform/web/` | React 18 + OpenLayers 9 portal |
| `coalfield-platform/db/` | Schema, seed, change detection, and the security policies |
| `coalfield-platform/data/` | Seed generator, preview server, data pipelines, and every check |
| `coalfield-platform/keycloak/`, `kong/` | Identity realm and API gateway configuration |
| `coalfield-platform/contract/` | The frozen API contract (OpenAPI 3.0) |
| `coalfield-platform/geoserver/` | Layer publication script |
| `gis/` | Earlier prototype and planning documents from the original handover |
| `.github/workflows/ci.yml` | The checks that run on every change |
| `DECISIONS.md` | Decisions taken and why |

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
