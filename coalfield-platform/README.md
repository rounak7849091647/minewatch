# MineWatch — Mineral Monitoring & Decision Support Platform

A working Web-GIS platform for regulating and monitoring **mineral extraction**
across **Telangana, Odisha and Andhra Pradesh** — coal, iron ore, bauxite,
chromite, manganese, barytes, limestone, dolomite, quartz and laterite:
lease boundaries against surveyed pits, overburden dumps, subsidence over
habitation, forest diversion compliance, ad valorem royalty, and the two
detections that only coal makes possible — **stripping-ratio collapse** and
**grade slippage**.

Stack: **PostgreSQL 16 + PostGIS 3.4 · GeoServer 2.25 · FastAPI · React 18 +
OpenLayers 9.** Every component is open source under an OSI-approved licence.

> All data is **synthetic**. District centroids are real Telangana coordinates
> and the geology is plausible for the Godavari Valley Coalfield; every mine,
> operator, boundary, tonne, grade and rupee is fabricated. Grade prices are
> indicative and are **not** a notified price schedule. Operator names are
> invented and do not refer to real companies.

---

## Run it

```bash
docker compose up -d --build
```

Then, once GeoServer is responding (~60 s), publish the OGC layers:

```bash
./geoserver/init-geoserver.sh
```

This step is **not optional** — the portal's offline base map is served through
GeoServer WMS, so skipping it leaves the offline mode blank.

| Surface | URL |
|---|---|
| Portal | http://localhost:5173 |
| API docs (OpenAPI 3.0) | http://localhost:8000/docs |
| GeoServer admin | http://localhost:8080/geoserver (`admin` / `geoserver`) |
| WMS capabilities | http://localhost:8080/geoserver/minewatch/wms?service=WMS&version=1.3.0&request=GetCapabilities |
| WFS capabilities | http://localhost:8080/geoserver/minewatch/wfs?service=WFS&version=2.0.0&request=GetCapabilities |
| PostGIS | `localhost:5432` — `coal` / `coal` / `coalwatch` (the name docker-compose.yml and the GeoServer script use; CI's own service container calls it `minewatch`) |

### Signing in

The full stack requires a login. Keycloak issues the token, Kong verifies it at
the gateway, and PostgreSQL row-level security enforces what it says, so what an
officer sees is decided by the server and not by the browser.

| Username | Password | Sees |
|---|---|---|
| `field.officer` | `field` | district 3 only, no subsidence or eco-sensitive layers |
| `area.officer` | `area` | district 3, including sensitive layers |
| `executive` | `exec` | every district, every layer |

| Surface | URL |
|---|---|
| Keycloak | http://localhost:8081 (`admin` / `admin`) |
| Gateway (Kong proxy) | http://localhost:8002 |

The preview server has no identity at all: it reports `"auth": "disabled"` on
`/api/v1/health`, and the portal then loads straight into the map with full
scope instead of showing a sign-in screen nobody could pass.

Frontend development with hot reload:

```bash
cd web && npm install && npm run dev
```

Reset everything including the database:

```bash
docker compose down -v && docker compose up -d --build
```

**Change every credential before this is reachable from anything but
localhost.** `coal/coal` and `admin/geoserver` are prototype values and they
are in this repository.

---

## Regenerating the data

```bash
python data/generate_seed.py
python data/validate_seed.py
```

Stdlib only — no dependencies. The generator writes `db/02_seed.sql`, which
Postgres applies on first boot after `db/01_schema.sql`.

**The generator is deterministic** (seed `20260806`). This is not incidental:
you rehearse against specific mines with specific violations, and those must be
in the same place in the room as they were in the dry run. Do not remove the
fixed seed.

**Always run the validator after regenerating.** It reconstructs every polygon
from the SQL and checks that rings are closed and non-self-intersecting, and
that each planted violation is geometrically real — a self-intersecting ring
makes PostGIS raise `TopologyException` on `ST_Intersection`, which is the call
every conflict view here is built on. One bad polygon takes out conflict
detection, the risk watchlist and most of the dashboard simultaneously. It exits
non-zero on failure, so it drops straight into CI.

Current dataset:

| | |
|---|---|
| Mines | 96 across 8 districts and 10 areas |
| Documents / pages | 512 / 1,091 (616 searchable, 475 awaiting OCR) |
| Change detections | 39 (6 with new ground outside the boundary) |
| Boundaries | 108 (12 mines carry a superseded version) |
| Surveyed working pits | 47 |
| Coal seams | 279 |
| Overburden dumps | 123 |
| Subsidence zones | 27 |
| Reference layers | 57 (forest, eco-sensitive, water, habitation) |
| Forest diversion orders | 10 |
| Production periods | 2,088 monthly returns over 24 months |
| Despatch consignments | 3,600 |
| Third-party grade analyses | 1,608 |
| **Planted boundary conflicts** | **5 pairs** — verified to intersect |
| **Planted stripping-ratio collapses** | **7** |
| **Planted grade slippage** | **8 mines** |
| **Planted dumps outside lease** | **6** |
| **Planted pits beyond boundary** | **6** |
| **Habitation inside subsidence zone** | **4** |
| Prospect blocks (undeveloped ground) | 26 (4 partly on a granted lease) |
| Exploration boreholes | 396 |
| Seam intercepts | 906 |

The cheat sheet — which mines, which months, which factors — is written as
comments at the foot of `db/02_seed.sql` and printed by the generator.

---

## What makes this a coal platform, not a re-skin

Three things in coal are structurally different from other minerals, and each
one changes the data model rather than the labels.

### 1. Coal and overburden are one measurement

You cannot win coal from an opencast pit without moving the rock above it. The
ratio of overburden removed to coal produced — the **stripping ratio** — is a
physical property of the pit and it moves slowly. So the monthly return records
both, in one row, and when that ratio collapses the coal on the return is not
supported by the rock that was actually moved.

`operations.v_stripping_anomaly` reports it with the arithmetic attached: this
month's ratio, the mine's own median, the coal the reported overburden would
support at that median, and the difference. That last number is what goes in a
notice — and what the operator gets to contest. A single-quantity production
table cannot express any of this.

### 2. Royalty is ad valorem, so grade is a revenue field

Coal royalty is a percentage of the notified price of the **declared grade
band**, plus DMF and NMET as percentages of royalty, plus a flat per-tonne
cess. Declare a lower band than the coal actually assays and the royalty is
short-levied.

`revenue.v_grade_slippage` joins each third-party analysis to the band its GCV
actually falls in and reports the price gap per tonne. Pure arithmetic, no model
— which is what makes it survive an appeal. A flat rate-per-tonne royalty model
cannot represent the charge, let alone the leakage.

**A mine works several seams of different grade**, so `mine_master.mine_grade`
is a junction table with shares and one declared primary. Single-mineral-per-
lease models break the first time real data arrives.

### 3. The sanctioned boundary is not the disturbed footprint

Coal disturbs far more ground than it is sanctioned to occupy, in three ways
that are invisible to any non-spatial system:

- **`spatial.working_pit`** — the surveyed excavation. The difference between
  this and the sanctioned boundary is the most direct measure of unauthorised
  extraction the platform holds.
- **`spatial.ob_dump`** — external dumps routinely creep outside the lease. A
  return records tonnes, not footprints, so nothing else catches it.
- **`spatial.subsidence_zone`** — over underground workings. Intersected with
  habitation, this is a public-safety trigger, not a compliance footnote.

And **`spatial.forest_diversion`**: sanction to mine is not sanction to mine
forest. The two approvals come from different authorities under different
statutes. `v_forest_violation` computes the forest land inside the lease that
carries no Stage-II diversion order — the single most consequential spatial
question in Indian coal.

---

## Prospectivity — the other question

Everything above regulates mines that **exist**. The `exploration` schema
answers the opposite question: *is this ground worth mining, and are we allowed
to?*

The unit of truth is the **borehole**, not the block. A prospect block is an
interpretation drawn over boreholes; the boreholes are the measurement, and
every resource figure traces back to them and to how densely they were drilled.

**Two ways in:**

- **Rank all prospects** — every delineated block, scored and sorted.
- **Scan a location** — click any ground on the map, at any radius. This is the
  only part of the platform that works on ground with nothing on it.

**What the assessment computes:**

| | |
|---|---|
| Resource | net workable seam thickness × available area × 1.35 t/m³ × recovery |
| Confidence | Proved / Indicated / Inferred, from **mean nearest-neighbour borehole spacing** — measured from where holes actually are, never from the grid someone intended |
| Method | opencast ≤150 m, underground to 450 m, deep below that |
| Economics | stripping ratio in cum/t, against a 12 cum/t viability threshold |
| Availability | gross area minus granted leases, eco-sensitive zones, water bodies and habitation (+200 m standoff) |
| Forest | reported **separately** — it is conditional on a Stage-II diversion, not excluded |

**Verdicts:** Prime · Viable · Marginal · Constrained · Unprospective ·
Insufficient data.

Three things it deliberately refuses to do:

1. **It will not estimate a tonnage off fewer than three coal-bearing
   boreholes.** It returns "Insufficient data" and says to go drilling. Scan
   undrilled ground and that is exactly what you get.
2. **It never shows a bare score.** Every verdict carries the numbers it came
   from and a list of plain-English reasons, because a prospectivity verdict
   decides where public money and public land go.
3. **It labels gross value as gross.** No cost is netted off — not stripping,
   not capital, not land, not closure — and the panel says so where the number
   appears, because a big rupee figure with no cost side invites exactly the
   wrong conclusion.

The scoring lives in `api/prospectivity.py`: pure arithmetic, no database, no
geometry library. PostGIS gathers the facts in production and Shapely gathers
them in the preview harness, but both call the same `assess()`. Two
implementations of a scoring rule drift, and the drift shows up in front of
whoever is relying on the number.

> This is a **screening estimate for deciding where to drill next**, not a
> resource statement. Real reporting needs a competent person, QA/QC on the
> assays, and density measured on core rather than assumed.

---

## What it demonstrates

- **Multi-layer 2D map** — mine boundaries styled by status with underground
  workings dashed, surveyed pits, OB dumps, subsidence zones, forest,
  eco-sensitive zones, water bodies, habitation; per-layer toggle and opacity
- **Search with auto-suggest** — mine name, code or block, ranked on the best
  match across all three
- **Identify & consolidated mine view** — click any mine for master data,
  grades worked, coal-vs-overburden history, revenue, spatial record, seams,
  dumps, compliance, safety and documents in one panel
- **Compliance analysis** — pit beyond boundary · forest worked without
  diversion · OB dump outside lease · lease conflicts · protected-area
  encroachment · subsidence over habitation
- **Spatial tools** — buffer, boundary version history, seam overlay
- **Temporal swipe** — draggable comparison between imagery sources
- **Offline base map** — served by our own GeoServer WMS out of PostGIS, so
  the portal works with the network unplugged
- **Dashboards** — 10 KPIs, district/area/grade/type/status breakdowns,
  coal-against-overburden trend, despatch mix, risk watchlist, stripping
  collapse, grade slippage, production anomalies, expiry tracker; district rows
  drill into the map
- **RBAC** — Field Officer / Area Officer / Executive. Field and area roles are
  jurisdiction-locked; subsidence and eco-sensitive layers are restricted
- **Prospectivity** — prospect blocks coloured by verdict, exploration
  boreholes, click-to-scan on arbitrary ground, ranked prospect table
- **Reports** — three print-ready documents and four CSV extracts, generated
  client-side so they work in both builds
- **Legend** — keyed to what is actually on screen, listing only the layers
  currently drawn. Swatches are imported from the map's own palette rather
  than retyped, so it cannot state a colour the map does not draw
- **Measure** — click-to-measure distance and area on any ground, reported in
  hectares alongside metres. Computed on the ellipsoid with `ol/sphere`, not
  on the projected plane: Web Mercator inflates area by 1/cos²(lat), which at
  18.4 N is about 11%, and a ruler that disagreed with the detectors by 11%
  would be quoted at some point
- **360° street-level view** — pins where a 360 camera stood; click one and
  look around the pit in an in-browser viewer (Pannellum, MIT). No street-view
  service and no API key: the pictures are the platform's own, served by its
  own backend, so it works with the internet unplugged. A short arrow on each
  pin shows the camera's recorded heading and the viewer's compass uses the
  same bearing, or is switched off when the camera recorded none.
  Jurisdiction-locked roles only see pins for mines they can see. Field photos
  are added with `data/ingest_panoramas.py`, which reads position and heading
  from the camera's EXIF; the six demo pictures are drawn by
  `data/generate_panoramas.py`, stamped SYNTHETIC in every direction. See
  `data/panoramas/README.md`
- **Coordinate readout** on hover, scale bar

**Nothing returns a bare score.** Every flag carries the arithmetic that
produced it, because an officer has to justify acting on it and an operator is
entitled to contest it. The risk watchlist fuses seven signals with weights
that are visible and tunable rather than learned — a learned weighting would
score marginally better and be worth considerably less, because nobody could
explain a single flag in a hearing.

---

## Suggested demo sequence (~16 minutes)

1. **Open on the coalfield, Executive role.** 96 mines across 10 areas. Toggle
   forest and habitation to show the layer framework and opacity. *(1 min)*
2. **Search** a mine code or block name → auto-suggest → select → the map flies
   to the mine and the consolidated panel opens. Walk the panel: operator,
   grades worked with shares, coal-against-overburden history, revenue with
   outstanding, spatial record, dumps, compliance. **This is the single-source-
   of-truth claim made concrete.** *(3 min)*
3. **Pit beyond sanctioned boundary** → the surveyed excavation against what was
   approved, in hectares. Click through to a mine. *(2 min)*
4. **Forest worked without diversion** → forest inside the lease with no
   Stage-II order, area computed. Say plainly: two different statutes, two
   different authorities, and only a spatial system can compare them. *(2 min)*
5. **OB dump outside lease** → dumps that crept past the boundary. *(1 min)*
6. **Subsidence over habitation** → switch to Area Officer to show the layer is
   role-restricted, then show the exposure with population. *(1 min)*
7. **Boundary version history** on a versioned mine — superseded in red dashes,
   current in blue. Historical states permanently retrievable. *(1 min)*
8. **Dashboards tab** → KPIs, then click a district row → back to the map,
   filtered. That is the bidirectional GIS drill-down. *(2 min)*
9. **Stripping-ratio collapse table** → pick a flagged row and read it out:
   *"at this mine's own median ratio the overburden moved supports X tonnes; it
   reported Y."* Then: *the system recommends, officers decide.* *(2 min)*
10. **Grade slippage table** → declared band vs third-party assay, royalty short
    per tonne. Arithmetic, not inference. *(1 min)*

Switch the base map to **Offline** at some point and note that the portal is
still fully functional — it is being served by our own GeoServer, not a tile
service. Have the **WFS GetCapabilities** document in a browser tab; showing a
live capabilities document beats describing OGC compliance on a slide.

---

## Before showing it

- [ ] Run `docker compose up`, then `./geoserver/init-geoserver.sh`, and
      confirm all four surfaces respond. **This has not yet been run
      end-to-end** — see *Verified vs not verified* below.
- [ ] **Rehearse once with the network physically off**, on the Offline base
      map. That is what the offline mode is for and it is the only way to know
      it works.
- [ ] Change every credential.
- [ ] Confirm the venue's screen aspect ratio; the layout assumes ≥1280 px wide.
- [ ] Rehearse the answer to "is this real data?" — it is synthetic. Say so
      plainly and immediately, before anyone asks twice.

---

## Verified vs not verified

Be precise about this; do not assume the stack works.

**Verified statically:**
- Frontend builds clean — `vite build`, 375 modules, 763 kB
- All four Python files compile; `init-geoserver.sh` passes `bash -n`
- Seed SQL: balanced parentheses, valid UTF-8
- **Every seed `INSERT` matches a real table and real columns in the schema**
- **Every relation the API queries exists in the schema** (29 tables + 10 views)
- **Geometry: 1,188 polygons, 0 self-intersecting, all rings closed; 5/5 planted
  overlaps, 6/6 dumps outside, 6/6 pits beyond and 4/4 subsidence exposures
  confirmed geometrically real** (`python data/validate_seed.py`)

**Verified running, through the preview harness** (see below):
- All 41 API endpoints return 200 with the expected shapes
- The portal loads, searches, identifies, and opens the consolidated panel
- All six compliance analyses run and draw their geometry on the map
- Dashboards render every card; district drill-down filters the map
- Prospectivity: 26 blocks ranked, click-to-scan returns a full assessment, and
  scanning undrilled ground correctly refuses to estimate
- Reports: all three documents render; the compliance report was checked
  finding-by-finding against the underlying data (3 rendered, 3 supported, none
  dropped); all four CSVs export with a verified UTF-8 BOM and correct quoting
- **The serverless build runs with no backend at all** — all six compliance
  analyses, all 13 dashboard cards, and the browser-side scan, verified against
  the Python implementation to within 2%
- Spot-checked against Shapely directly: the pit-beyond geometry is exactly
  `pit.difference(boundary)` — inside the pit, not touching the boundary

**Verified against real PostGIS, in CI** (the `postgis` job, green on `main`
since 19 Aug 2026): the schema and seed load, every view resolves when
queried, and the API answers every endpoint against real data. Getting there
found four real defects — stale view columns, an import failure, SRID-0
geometry and a literal `%` in SQL — none reachable by a static check.

A fifth came from the stricter checks added in phase 0: real PostGIS reported
grade slippage on **9 mines, not the planted 8**. Adjacent grade bands share
an edge (Barytes SG-4.0 is 4.00–4.20, SG-4.2+ is 4.20–4.50), and
`revenue.v_grade_slippage` joined with `BETWEEN`, so two assays of exactly 4.2
at MGP/OC/0047 matched both bands and flagged a correctly declared mine for
roughly ₹126/t of royalty it did not owe. The preview server got it right only
because of how it sorted the bands, and its own prospectivity lookups used the
opposite edge. There is now one rule, in `api/grades.py`: **a value belongs to
the band it does not exceed**, the reading of "exceeding X but not exceeding
Y" in the coal notifications. Both backends use it, and `check_api_parity.py`
fails on any SQL band lookup that does not.

**Verified by running the whole stack** (30 Sep 2026, `docker compose up -d
--build`, all six containers healthy). These four were the long-standing
"not verified anywhere" list, and running them found four real defects:

- **The Docker images and `docker-compose.yml` as a whole.** All six services
  build and come up healthy: PostGIS loads schema, seed, change detection,
  security policies and enforcement; the API answers; Kong proxies; the portal
  serves.
- **GeoServer layer registration, styling and WMS rendering.** 8 layers
  published, 4 styles installed, all 8 confirmed in WFS capabilities, and
  GetMap returns real styled geometry.
- **The offline base map.** Renders in the portal from GeoServer, with no
  external tiles.
- **PostGIS response shapes.** `contract.py check --base --token` passes: 91
  routes, 84 response shapes, zero drift. `check_api_live.py` answers all 83
  endpoints both directly and through the gateway, and `check_security.py`
  passes its 26 checks against the real database.

**What running it actually found:**

| Defect | Why nothing caught it |
|---|---|
| Every `.sh` in the repo had **CRLF line endings** and no execute bit, so `./geoserver/init-geoserver.sh` — documented as "not optional" — died on `set -euo pipefail` with *invalid option name*. It had never run. | No check executes a shell script. |
| `spatial.v_pit_beyond_boundary` did not expose **`pct_beyond`**, so the PostGIS worklist rendered *"—% of it outside the line"* where the preview server showed 79.7%. The notice quotes that figure. | `check_api_parity.py` proves every column the API *names* exists; it cannot see a column the API *needs and never asks for*. |
| The preview server's worklist called `proximity({"intersecting": ...})` while the function reads **`only_encroaching`**, so the filter silently did nothing and **31 mines that merely sit near a protected area were listed as encroaching on one** — each with a *Draft notice* button. PostGIS filtered correctly and reported 38; the demo showed 69. | A silently-ignored keyword argument. Only running both backends against the same data exposes it. |
| Kong runs `KONG_DATABASE=off` with no declarative config, so after `docker compose up` it proxies **nothing** until `data/configure_gateway.py` runs. That step was not in the bring-up instructions. | The gateway check was only ever run `--static-only`, which validates the YAML rather than what Kong loaded. |

All four are fixed. The two worklist defects are the ones that mattered: both
put a wrong number in front of an officer, and neither was reachable without
standing the two backends up side by side.

---

## Running it without Docker

If Docker is not available, the portal still runs:

```bash
pip install shapely
cd web && npm install && npm run build && cd ..
python data/preview_server.py --port 8000
```

Then open http://localhost:8000.

`data/preview_server.py` reads `db/02_seed.sql` directly, recomputes what the
PostGIS views compute, serves the same API contract as `api/main.py`, and serves
the built frontend — one process, one port, no database.

**Be clear about what this proves.** It exercises the frontend, the API
contract, the dataset and every number the demo puts on screen. It proves
nothing about the schema, the views, or GeoServer. Shapely and PostGIS are both
wrappers over GEOS, so the geometry predicates are the same code underneath and
the figures should agree; areas here are computed by scaling degrees to metres
about the local latitude rather than through a projected CRS, so expect
agreement to the third decimal of a hectare, not the tenth.

The **Offline base map needs GeoServer** and will be blank under the preview
harness. Use Street or Satellite.

---

## Multi-state, multi-mineral

Three states, 22 real districts, 13 named mining fields, 140 mines, 10 minerals.
Every mineral sits only where it is genuinely worked — Odisha's Talcher and Ib
Valley coal, the Joda–Barbil iron belt, Panchpatmali bauxite and Sukinda
chromite; Andhra Pradesh's Mangampet barytes and the Kadapa–Kurnool cement
belt; Telangana's Godavari valley coal and Nalgonda limestone.

**The design point: grade is a general concept.** Coal has GCV bands driving
price; iron ore has Fe%, bauxite Al₂O₃%, chromite Cr₂O₃%, barytes specific
gravity. One `mineral_grade` table with a `quality_unit` serves all of them, so
**ad valorem royalty, grade slippage and stripping ratio generalise instead of
needing per-mineral special cases**.

Each mineral carries its own constants — density, recovery, minimum workable
thickness, and the stripping ratio at which opencast stops paying:

| Mineral | Density | Grade measured in | SR viable |
|---|---|---|---|
| Coal | 1.35 | GCV kcal/kg | 12.0 |
| Iron Ore | 2.90 | % Fe | 4.0 |
| Chromite | 3.20 | % Cr₂O₃ | 5.0 |
| Barytes | 4.20 | specific gravity | 3.5 |
| Limestone | 2.60 | % CaO | 1.8 |
| Laterite | 2.00 | % Fe | 1.5 |

That matters. A laterite prospect at a stripping ratio of 8.7 comes back
**Marginal**; scored against coal's 12.0 threshold it would have read "Prime".
And using coal's 1.35 density on an iron ore body is a **2× error** in every
tonnage and in the volumetric reconciliation.

Royalty follows the mineral too: ad valorem on the notified band price for coal
and the ores, a flat rate per tonne for limestone, dolomite, quartz and
laterite — plus DMF and NMET on royalty, and the per-tonne cess that is
coal-only.

---

## The interface

Measured before redesigning, because the problem turned out not to be styling:

| | Before | After |
|---|---|---|
| Controls in the sidebar | 50 | **22** |
| Scroll to the first *action* | 1,498 px | **306 px** |
| Sidebar height (632 px window) | 4.2 screens | **2.2** |
| Landing view | bare map of 140 polygons | **ranked worklist** |

You used to scroll past two screens of layer-opacity sliders to reach the first
button that did anything. The tools were grouped by implementation category —
compliance, prospectivity, spatial — which is how the code is organised, not
how the work is. And with 38 encroachments, 16 forest violations and 6 boundary
breaches in three separate lists, nothing answered the only question a user
actually arrives with: **what do I do first?**

**`api/worklist.py`** answers it. It consumes the existing detectors rather
than re-running their arithmetic and does the one thing none of them can do
alone — put findings in an order. 112 findings, 29 Critical, ranked by band,
then kind, then size within kind.

Bands, not a score. A regulator has to act on this and defend the action, and
"7.4" is not something anyone can act on or argue with. Every row states the
measurement and the threshold it crossed:

> **Critical** · PCP/OC/0112 · Pit beyond sanctioned boundary
> *101.8 ha — critical because it is at or above the 20 ha threshold for this finding*
> pit 127.75 ha, 79.7% of it outside the line
> **[ Open ] [ Draft notice ]**

The ordering across different kinds is a judgement, so it is written down in
the module rather than buried: working outside a boundary outranks proximity to
a protected area at the same hectarage, because one is an act and the other is
a position. Volumetric shortfall outranks both when large, being the only
finding that converts directly into money owed. **Imagery never reaches the top
band however large it is**, because a change of surface condition is not proof
that mining occurred — six rows carry that warning and say to verify on the
ground first.

Layers, base map and filters are reference controls you adjust occasionally,
so they fold away. Analyses are the job, so they lead.

---

## Bringing outside boundaries in

Everything above is arithmetic over 140 invented polygons. `data/ingest.py` is
the path real geometry arrives through — deliberately not an OSM importer. It
takes GeoJSON features and a field map, so a shapefile calling the operator
`LESSEE_NM` and OSM calling it `operator` both land in the same place without
either source dictating the schema. `fetch_osm.py` is one caller of it; a state
Directorate export will be another.

**What it refuses is the point.** A loader that quietly drops bad rows is worse
than no loader, because the gap is invisible — nobody can tell whether a
district has three mines or thirty that failed to parse. Every rejection
carries a reason and every reason is counted:

```
offered  291
accepted 269  (92.4%)  ·  20,114 ha
rejected  22
     21  smaller than 0.5 ha
      1  duplicate of an already-accepted boundary
```

Imported geometry faces the same rules `validate_seed.py` applies to the
synthetic set — closure, self-intersection, coordinate range, area bounds,
near-duplicate detection. Not a lower standard than the invented ground meets.

Two things learned by testing it rather than assuming:

- **Self-intersection is checked before area.** A bow-tie ring's signed areas
  partly cancel, so a crossing polygon spanning two kilometres measured as a
  fraction of a hectare and was rejected as "too small". A true rejection for
  the wrong reason — and the reason is what the report exists to give.
- **A tile that times out is a hole, not a smaller answer.** Overpass returns
  504 on large areas, so queries are tiled across mirrors. When a tile fails
  the report records it and sets `coverage_complete: false`, because otherwise
  269 boundaries reads as "all of Odisha" when two tiles never returned.

**These are not lease boundaries.** They are crowd-mapped outlines of visible
workings, carrying no legal status — a sanctioned extent may be larger or
smaller than what a mapper traced from imagery. They are stored separately from
`mine_master.mine`, drawn dashed in a different colour, and labelled OSM
wherever they appear. Using one as the boundary in an enforcement finding would
be indefensible.

What they are good for is the thing the platform lacked: real ground, in real
positions, to run against — and a proven path for authoritative data to arrive
through.

```bash
python data/fetch_osm.py --state Odisha
```

---

## From a finding to something servable

India's Mining Surveillance System raises hundreds of triggers and, on the
public record, [roughly half sit unactioned for
years](https://m.thewire.in/article/business/a-system-to-identify-illegal-mining-raises-hundreds-of-alerts-governments-sleep-on-half-of-them).
A parliamentary standing committee directed the Bureau to follow up in December
2024 and noted in August 2025 that nothing had been done.

That is not a detection failure. A trigger saying *"land use changed near this
lease"* gives an officer nothing to serve, and nothing to defend when the
operator's counsel asks how the figure was reached. The rational thing to do
with it is nothing.

`api/notices.py` closes that last mile. Any flagged row offers a **draft**,
which produces a show-cause document carrying:

- the **operator, mine, mineral and sanctioned extent** it is addressed to
- the **provision relied on**, quoted
- the **arithmetic**, exactly as the detector produced it — nothing recomputed
  for the document, because a notice that restates a figure in its own way
  invites an argument about which version is right
- what the operator is called upon to **show cause** against, and by when

Six grounds are mapped: working outside the boundary, overburden outside the
lease, forest worked without diversion, extraction beyond what returns account
for, surface change seen from imagery, and encroachment on a protected area.

**A deliberate decision about the law.** Statutory references are *data, not
code*. Sections of the MMDR Act 1957 are cited with confidence; rule numbers
under MCDR 2017 and MCR 2016 are amended frequently and this table was written
without a certified copy of the current rules, so subordinate legislation is
cited by **instrument and subject with the rule number left visibly blank** for
the issuing office to complete. A citation that is confidently wrong is worse
in an enforcement context than one that is visibly incomplete.

Two safeguards are structural rather than cosmetic. A ground with no finding
**refuses to draft** — `"no pit_beyond finding on record for this mine"` —
because a notice with no evidence behind it is the thing this is meant to
prevent. And imagery-only grounds carry `inspection_first`, so the direction
reads *"ground verification is to be carried out before this draft is issued"*
— a change of surface condition is not proof that mining occurred.

Every document says on its face that it is a draft from synthetic data, has no
legal effect, and that its citations need verifying.

---

## Radar: the four months optical cannot see

Measured over Talcher, June–September 2025:

| | Scenes |
|---|---|
| Sentinel-1 passes | **10** |
| Sentinel-2 under 10% cloud | **0** |

The optical detector is blind for the entire Indian monsoon. `fetch_sar.py`
uses Sentinel-1 **RTC** — Radiometrically Terrain Corrected gamma-nought from
Microsoft's Planetary Computer, geocoded to UTM at 10 m, signed anonymously.
Not raw GRD: Earth Search publishes that as `s3://` on a requester-pays bucket
and the rasters are in slant range with **no CRS at all**, so making two dates
comparable would mean orbit correction, calibration and geocoding — SNAP's
job, not something to approximate.

**Three corrections, each for a stated physical reason.** Over Talcher the
first working version reported 3,002 ha where optical found 388 ha in five
years:

| Step | Why | Talcher |
|---|---|---|
| naive pair | — | 3,002 ha |
| **match day-of-year** | the pair was end-of-monsoon against pre-monsoon; backscatter tracks soil moisture, so it measured wet fields drying | **936 ha** |
| **stack 4 passes/epoch, median** | speckle is random between passes and a transient wetting is not repeated; an excavation is in every pass | included above |
| **require VV and VH to agree** | VV responds to moisture, VH to vegetation structure — wet ground moves VV alone | **703 ha** |

A 77% reduction, none of it from tuning a threshold until the answer looked
right.

Two things radar will punish you for, both handled: scenes are matched on
**relative orbit and direction**, because incidence angle changes backscatter
independently of the ground; and **direction of change is not assumed**.
Clearing vegetation for a smooth pit floor *lowers* backscatter while working
it into rough benches *raises* it, so magnitude is thresholded and the two
directions reported separately. A detector inheriting the optical "look for a
drop" assumption would miss half the excavations.

```bash
python data/detect_real.py --sar
```

**Radar is more sensitive and less specific than optical**, and the portal says
so. It finds more hectares because it responds to roughness and wetness as well
as vegetation. Use it to know something happened under cloud; use optical to
know what.

---

## Satellite imagery: how deep it really goes

The map used to declare a fixed `nativeMaxZoom: 19` for both imagery sources.
Measured against the actual archive, that was wrong in both, and wrong in the
direction that hurts:

| Source | Declared | Measured over mining ground | What you saw at z19 |
|---|---|---|---|
| Esri World Imagery | z19 | **z18** | flat grey placeholder |
| Esri Clarity | z19 | **z17** | HTTP 404 — imagery vanished |

The placeholder is byte-identical at every site tested (Ramagundam, Talcher,
Joda, Mangampet): standard deviation 5.37 across 123 colours, against 28–41
and ~15,000 colours for a real photograph. So zooming in to inspect a boundary
replaced the photograph with a blank tile, which is the worst possible failure
for a tool whose whole purpose is looking at ground closely.

**Depth is not a constant.** Hyderabad and Bhubaneswar genuinely have z19 where
the coalfields have z18, so any single number is wrong somewhere. Esri
publishes a `tilemap` endpoint that answers the question directly, so the map
now asks:

- On every settled view, the deepest available level is probed for the current
  centre, cached per z14 tile so panning around one coalfield asks once.
- The tile URL function never requests past that level — it reuses the deepest
  **real** tile and lets the renderer scale it.
- The sidebar states which it is: *"real pixels to z18 here"* or *"past z18,
  the deepest imagery this ground has — enlarged, not sharper"*.

Verified in the browser: over the mining areas the deepest tile requested is
z18 and no placeholder can be fetched; the same probe returns z19 over
Hyderabad and Bhubaneswar.

One bug worth recording. The first version cached results in `new Map()` — but
this module does `import Map from 'ol/Map'`, so that built an **OpenLayers
map**, which has no `.has()`. Every probe threw, silently, and the code fell
back to the constant it was written to replace. The cache is a plain object
now.

---

## Running it on your network

```bash
python data/preview_server.py --host 0.0.0.0 --port 8000
```

The default is `127.0.0.1` — a demonstration server should not appear on a
network because somebody forgot a flag, so exposing it is the deliberate
choice rather than the default one.

On start it prints the address other devices have to type:

```
MineWatch  ->  http://localhost:8000
     on this network  ->  http://192.168.20.119:8000
```

That second line matters. Bound to `0.0.0.0` the server is reachable at every
address the machine has, and `0.0.0.0` is not one of them — printing it is how
people conclude the server is broken when it is only unreachable from where
they happen to be looking. The address is resolved by asking the routing table
which interface would carry traffic outward, so a machine with a VPN, a
container bridge and Wi-Fi reports the one a phone can actually use.

**Nothing else needs configuring.** The frontend calls `/api/v1` relatively, so
it works from any host without a rebuild, and the OGC and STAC link hrefs are
built per request from the `Host` header — a client that arrives on the LAN
address gets LAN addresses back in every link, not `localhost` ones it cannot
follow.

On Windows, the first run usually raises a Defender Firewall prompt; allow
Python on the profile your network is using. Check what already exists with:

```bash
netsh advfirewall firewall show rule name="Python" dir=in
```

**One thing to be clear about.** On `0.0.0.0` the portal is reachable by every
device on the network with **no authentication at all** — including the role
selector, which switches between Field Officer and Executive views. That is a
demonstration affordance, not access control. Fine on a trusted LAN for a demo;
not something to leave running.

---

## One backend

The frontend used to carry two API clients behind a build flag: the live
service, and a serverless one reading precomputed JSON because Cloudflare
Pages cannot run PostGIS. Keeping them in step was the most reliable source
of defects in this project. The same request took different code paths
depending on how it was built, each path was internally consistent, and the
two disagreed — the prospectivity scan existed twice, once in Python and once
in JavaScript, and they drifted on which mineral to score against.

That path is gone. `web/src/api.js` went from 301 lines to 121, the
browser-side scan and its ten Turf dependencies went with it, and the
frontend now has three dependencies: `ol`, `react`, `react-dom`.

What the live backend gives back, which the serverless one could not:

| | Serverless | Live |
|---|---|---|
| Buffer distance | 4 precomputed values | any value, computed per request |
| Sweep cell size | fixed at 2 km | 1 – 4 km |
| Prospectivity scan | reimplemented in the browser | one implementation, server-side |
| Paging | absent, every collection whole | real `limit` / `offset` |
| STAC search | filters ignored | filters applied |
| Offline basemap | impossible | available when GeoServer is present |

The last row is a capability the server now *declares*. `/api/v1/health`
returns a `capabilities` block and the UI builds its basemap options from it,
because the offline base needs a GeoServer and offering it without one gave a
blank map — the tile request fell through to the SPA fallback and returned
`index.html` with a 200, so OpenLayers parsed HTML as a PNG. `/geoserver/*`
now answers 502 with an explanation instead of pretending.

**Still on disk, no longer referenced:** `web/src/scanClient.js`,
`data/export_static.py`, `cloudflare/`. Nothing in the running application
imports them.

---

## Real Sentinel-2, on real ground

The change detector had always run its real pipeline over **synthetic
pixels** — genuine NDVI differencing, genuine seasonal normalisation,
generated imagery. That was a compromise forced by targeting Cloudflare Pages,
which cannot run a raster pipeline at all. On a live server there is no such
constraint, so it no longer runs on invented pixels.

`data/fetch_sentinel.py` reads the open Sentinel-2 L2A archive through Earth
Search (Element 84) — no key, no account, no cost. The assets are
Cloud-Optimised GeoTIFFs, so a mine-sized window is a range request rather
than a tile download: a few hundred kilobytes and a couple of seconds. Bands
are red (B04) and near-infrared (B08), both natively **10 m**.

`data/detect_real.py` runs the same detector over five named, real mining
areas:

| Area | Mineral | Window | New bare ground |
|---|---|---|---|
| Ramagundam / Godavari Valley | Coal | 2020-12 → 2026-01 | **1,682 ha** in 514 patches |
| Mangampet Barytes | Barytes | 2021-02 → 2025-12 | 986 ha in 210 patches |
| Joda–Barbil Iron Ore Belt | Iron Ore | 2020-11 → 2026-02 | 704 ha in 129 patches |
| Talcher Coalfield | Coal | 2021-02 → 2026-02 | 388 ha in 86 patches |
| Ib Valley Coalfield | Coal | 2021-02 → 2026-02 | 145 ha in 78 patches |

Every row carries its two scene IDs, so any number here can be checked against
the archive by someone who does not trust it.

**These are kept strictly separate from the 140 synthetic mines.** The seeded
leases are invented polygons at invented positions; running real imagery over
them would produce real observations of ground with no relationship to those
boundaries, and "change outside the lease" would be meaningless. Quietly
mixing the two would be the most misleading thing this project could do.

Two things the fetcher refuses to fake. It does not mosaic across MGRS tiles —
a seam between two resampled grids looks exactly like a change front — and it
picks the tile by **coverage of the area of interest, not by lowest cloud**. A
clear tile clipping one corner of an AOI once produced a confident 7.85 ha
figure computed over 2.4% of the ground; that is not a partial answer, it is a
wrong one. Coverage is now reported on every row.

```bash
pip install pystac-client rasterio pyproj
python data/detect_real.py --years 5
```

### Where real Telangana and Odisha boundaries come from

Researched 30 Sep 2026. Four routes exist and they are not equivalent:

| Route | What it gives | Access |
|---|---|---|
| **i3MS** (Odisha), `i3ms.odishaminerals.gov.in` | The authoritative register: lease extents, **GPS coordinates of boundary pillars**, mining plan and clearance orders | **Login only.** Lessees and officers have consoles; there is no public export. |
| **DMG Telangana**, `mines.telangana.gov.in` | The Telangana lease register | **Login only** for boundaries; lease *lists* are published. |
| **PARIVESH / forestsclearance.nic.in** | A real `Boundary of Mining Lease.kml` attached to every forest-diversion proposal, submitted by the lessee to MoEFCC | **Public, no auth.** Verified: a live KML downloads at 24 KB and parses to 7 polygons. Finding the right proposal is the work — file references are opaque ids. |
| **OpenStreetMap** via `data/fetch_osm.py` | 589 mapped workings across the two states, 45,000 ha | Public and bulk. **Not lease boundaries** — volunteer tracings of visible workings. |

**The authoritative registers are behind logins, and that is not a problem this
repository can code around.** A Directorate export is the intended input and
`data/ingest_leases.py` is the path it arrives through.

What changed is the format. Nothing in Indian mining administration emits
GeoJSON; it emits **KML** — PARIVESH's own SOP for proponents is written
around drawing the lease in Google Earth Pro. So `data/kml.py` reads KML and
KMZ, and the importer takes either:

```bash
python data/ingest_leases.py --features BoundaryOfMiningLease.kml \
    --placemark "Mining Lease" --source "Telangana DGM" --authoritative \
    --map lease_id=LEASE_NO,lessee=LESSEE_NM,...
```

`--placemark` is not optional in practice. A forest-clearance KML is a **land
use plan, not a lease**: the file verified above holds the lease boundary
*and* the overburden dump, the crusher pad, the topsoil stack, the mineral
stack and the safety zone. Importing it whole would invent six overlapping
leases per mine.

### Real ground, chosen from where mining actually is

`data/detect_real.py` used to carry five AOIs typed by hand, and the
calibration showed what that costs: Mangampet contained **no** mapped workings
and Ib Valley exactly one. Two of five windows were pointed at nothing.

`data/aoi_plan.py` derives the windows from the 589 mapped workings instead —
clustering them into tiles that fit inside a single MGRS scene, and dropping
tiles below a working-area floor:

```bash
python data/aoi_plan.py --state Telangana --state Odisha    # 89 tiles worth a scene
python data/detect_real.py --aoi-file data/aoi_plan.json --years 3
python data/detect_real_sites.py --change data/real_change.json
```

Run over the eight largest tiles, that produced **33 findings on 14 named
workings** — Ananta, Balaram, Lingaraj, Ramagundam II and III, Adriyala,
TISCO — with both scene identifiers published on every row, against the
previous 26 from two AOIs.

**One caveat, stated on every AOI.** The state extents are *rectangles*, not
administrative boundaries: the Odisha box reaches into Chhattisgarh, so
Kusmunda (Korba) and Gare Palma (Raigarh) appear under Odisha. Every AOI
carries `state_is_approximate: true`. Fixing it needs admin boundaries, which
this repository does not carry.

### How well it actually separates mining from everything else

`data/calibrate.py` answers the question an operator's counsel asks first:
*who chose that threshold, and why.* There is no labelled ground truth for
Indian mining leases, so it uses the only control that needs no labelling —
**the rest of the same scene**. Ground carrying a mapped mine outline and
ground carrying none go through identical dates, identical normalisation and
an identical threshold, so anything detected off the workings is what the
method produces where nothing is being dug.

Measured 29 Sep 2026, five AOIs, 2022/23 → 2025/26 dry-season pair:

| AOI | mapped workings | on-working | off-working | separation at −0.25 |
|---|---|---|---|---|
| Talcher | 7 | 3.02% | 1.24% | **2.4×** |
| Joda–Barbil | 21 | 2.52% | 1.49% | **1.7×** |
| Ramagundam | 2 | 2.59% | 13.44% | *control saturated* |
| Ib Valley | 1 | 0.00% | 0.74% | *nothing happening* |
| Mangampet | 0 | — | — | *no mapped workings* |

**Three of the five cannot be interpreted, and saying so is the point.**
Ramagundam sits in the irrigated Godavari valley, where 13% of non-working
ground trips the threshold — that is cropping, not excavation, and a control
that noisy is not a control. Ib Valley's single mapped polygon was dormant
across the window, which is a true observation and a useless calibration
point. Mangampet has no OSM outlines at all. Reporting their near-zero ratios
as "the detector does not work" would be a wrong conclusion drawn from a bad
control, so `calibrate.py` names them and sets them aside instead.

Across the two that can be trusted, separation peaks over −0.20 to −0.30 and
falls away either side. **−0.25 sits inside that band**, which is the basis for
the number.

It is also not a flattering result, and that is why it is worth having. **1.7×
to 2.4× is weak discrimination.** The synthetic validation in
`detect_change.py` recovers planted pits almost perfectly and says nothing
about this, because generated pixels contain no cropping, no harvest, no haul
roads and no monsoon. A detection here is a reason to look, never a finding on
its own — which is exactly why `data/monitor.py` writes a review queue rather
than opening cases, and why `detect_leases.py` will not phrase anything as a
breach without a sanctioned boundary behind it.

One bias runs one way and is worth stating: OSM outlines are not a complete
inventory, so genuinely worked ground that nobody mapped falls in the control.
The separations above are therefore a **floor**, not a best estimate.

```bash
python data/calibrate.py                 # the measurement (needs the network)
python data/calibrate.py --from data/calibration.json   # re-read it, no refetch
python data/check_calibration.py         # the arithmetic, against a known answer
```

---

## Checks

Six, in increasing order of cost and decreasing order of forgiveness. All
exit non-zero, and `.github/workflows/ci.yml` runs every one.

| | Proves | Needs |
|---|---|---|
| `check_dockerfile.py` | The API image carries every module and data file the API uses: replays the Dockerfile's `COPY` lines into a temp directory and imports the API from inside it | nothing |
| `contract.py check` | Routes and parameters match `contract/openapi.json`; with `--base`, every response matches its frozen shape | nothing; a server for shapes |
| `validate_seed.py` | Geometry closes and does not self-intersect, **and** every planted violation is genuinely in the data — a detector that finds nothing because the data is empty passes a naive test. An empty table is now a **failure**, not a pass | nothing |
| `check_api_parity.py` | Both backends serve the same routes in both directions; every table and column the SQL names exists in the schema; the shared modules really are shared | nothing |
| `check_api_runtime.py` | All **83 handlers execute** and the **97 SQL statements they build** parse as PostgreSQL | nothing |
| `check_api_live.py` | **83 endpoints answer against a real server**, **56 of them content-checked** so a 200 returning an empty list still fails, plus a real panorama fetched and a path-traversal attempt refused | a database |

**One blind spot found in the validator itself.** The table list named
`spatial.coal_seam`, which the multi-mineral migration had renamed to
`spatial.ore_seam`. The extractor found nothing under the old name and the run
printed `ok  spatial.coal_seam  0 polygons` — so **401 seam polygons went
unchecked for closure and self-intersection** while the suite reported success.
A validator that certifies ground it never looked at is worse than no
validator, because the green line is believed. Coverage went from 787 polygons
to 1,188 once the name was corrected, and an empty table now fails outright so
the next rename announces itself instead of going quiet.

**Every check in this ladder now proves it looked at something.** The failure
that motivated it is subtle and it had already happened twice: a check whose
extraction pattern stops matching does not fail, it finds nothing, and finding
nothing is indistinguishable from finding no problems. `validate_seed.py`
printed `ok  spatial.coal_seam  0 polygons` for a table that no longer existed.
`check_api_live.py` accepted a 200 carrying an empty list on 70 of its 81
endpoints.

So each stage now asserts its own inputs before trusting its own conclusions:

| Guard | What it prevents |
|---|---|
| seed tables must be non-empty | certifying geometry for a table renamed out from under the validator |
| schema must parse to >20 tables, >5 views | every downstream set-difference silently comparing against nothing |
| routes must be extracted on both sides | "route parity (0 API / 0 preview)" reading as agreement |
| table references must be found | the identifier-existence check having no identifiers to check |
| `_finding_for()` must be located | the notice-grounds check quietly examining zero clauses |
| route discovery must find >40 handlers | "driving 0 routes" reporting a clean run of nothing |
| SQL capture must intercept >50 statements | "0 invalid" when the stubs stopped intercepting at all |

Each guard was verified by breaking the thing it guards and confirming the
suite turns red -- a guard nobody has seen fail is itself unverified.

The reason for this ladder is that `api/main.py` was written on a machine with
no PostgreSQL and no Docker, so for a long time nothing had executed it. The
first three narrow the gap without a server. `check_api_runtime.py` replaces
`fetch` and `fetch_one` with stubs that record the SQL and return
plausibly-shaped rows, then drives every route through FastAPI's TestClient —
the handler bodies really run, the f-strings really interpolate, and the SQL
that gets parsed is exactly what would have been sent.

That last point matters. An earlier version of the SQL check worked on the
source text and had to guess what belonged in each `{…}` hole. `{where}` is a
whole clause and `{_HARD_UNION}` is a CTE body, so substituting an identifier
produced **four false failures**. Capturing the statement as the handler
actually builds it needs no guessing.

**None of the first three executes a query.** A join naming the wrong column, a
numeric arriving as a string, a query that works on one row and not on 140 —
those need a server. The `postgis` CI job starts `postgis/postgis:16-3.4`,
loads the schema and the 16,000-line seed, selects from **every view** (a view
can be created against columns that do not exist and only fail when queried),
serves `api/main.py` under uvicorn, and runs the live checker against it.

```bash
python data/validate_seed.py
python data/check_api_parity.py
python data/check_api_runtime.py
python data/check_api_live.py        # needs a running API
python data/check_dockerfile.py
python data/contract.py check [--base http://127.0.0.1:8000]
```

**The frozen contract.** `contract/openapi.json` is the specification the
platform's Spring Boot services are built against. FastAPI's own OpenAPI
document lists all 83 routes but declares a response type for **none** of
them — every handler returns a plain dict, so every 200 is `"schema": {}`.
`contract.py export` adds the shape of each JSON response, observed from a
running backend: 82 of 83 operations carry one (the 83rd returns a JPEG).
Keys present in every row are required; null is accepted anywhere and integer
and decimal are one type, so the contract enforces structure rather than
coincidences of the demo data. Its first export failed the unchanged API —
GeoJSON `coordinates` nest to a depth set by the geometry type — so
coordinates are now recorded only as "an array". Changing the contract is
deliberate: re-export, review the diff, commit.

**What the live checker now asserts.** Content coverage went from 11 endpoints
to 55, because "answered 200" is not the same as "answered with the data". The
eight planted violations are asserted at their **exact documented counts** --
5 boundary conflicts, 6 pits beyond, 6 dumps outside, 4 subsidence exposures,
7 stripping collapses, and grade slippage across exactly 8 mines. Those numbers
are already published in this README as the demonstration contract, and
`validate_seed.py` proves the same cases are geometrically real, so two
independent paths now have to agree on every one of them: the geometry says the
overlap exists, and the API says it is being reported. A join that quietly
stopped matching used to pass here; it now names the endpoint and prints
`returned 0 rows, expected 6`.

If one of those counts changes, that is the check working. Regenerating with a
different seed or editing the generator is a deliberate decision, and the
counts in this file move with it.

---

## Keeping the backends honest

`data/check_api_parity.py` exists because `api/main.py` is the only path to
the real database and **there is no PostgreSQL on the development machine** —
no Docker, no psycopg. Every runtime check in this project has exercised the
preview server, which is a Shapely re-implementation of the same contract.
That leaves the production API as a large body of code nothing has executed,
and unexecuted code is where divergence hides.

The checker cannot prove the SQL runs. It proves what is cheap to check and
expensive to get wrong:

- **Route parity** — every endpoint on one backend has a counterpart on the
  other, in both directions.
- **Identifier existence** — every schema-qualified table and every column
  the API's SQL names is present in `db/01_schema.sql`. A stale column name
  is what broke the static export silently once already.
- **Shared modules really shared** — the catalogue, the prospectivity scorer
  and the volume arithmetic are imported by both, not reimplemented.
- **No second implementation** of the volume in SQL, and no request value
  interpolated into a statement.

It found a real defect the first time it ran: the preview server was serving
OGC at `/api/v1/collections` while the static bundle and the API served it at
`/api/v1/ogc/collections`. A client written against the demo would have failed
against the deployment. All three now agree on 13 OGC routes.

```bash
python data/check_api_parity.py
```

Exits non-zero on any failure. It belongs in CI.

---

## Pit volumetry and the breach forecast

Two additions that go together, because both come out of the same surveys.

**The void is now measured, not assumed.** The volumetric reconciliation used
to compute what a mine removed as plan area times mean depth. That is exact
only if the pit floor is a horizontal plane, and no working pit is. Every
vertex of a surveyed pit already carried its own floor reduced level — the
schema keeps the Z deliberately rather than storing a depth, so the datum is
not lost — and `api/volumetry.py` now integrates over it as a TIN prism.

Both numbers are reported side by side. The old one is not quietly replaced:
when a mine is accused of removing more than it declared, the arithmetic
behind the accusation has to be inspectable. Across the 68 surveyed pits the
two differ by a median of **0.03%**, ranging to **±2.7%**, with 28 pits over
1%. That is a modest correction, and it is stated as one — the larger gain is
that a volume can now be computed for *every* survey, which is what makes the
next part possible.

**Pits now have a history, and a direction.** Each pit carries 3–5 surveys
going back up to eleven years. From them:

| | |
|---|---|
| Growth | ha/year, m/year of depth, Mm³/year of void |
| Edge advance | how fast the working face moves, in m/year |
| Clearance | metres from the pit edge to the sanctioned boundary |
| Outlook | Breached · Imminent · Near · Watch · Distant |

> `BPT/OC/0030 — 20.3 m of clearance, edge advancing 24.4 m/yr → about
> 0.8 years to the boundary`

This is the only forward-looking number on the platform, and it carries its
own method everywhere it appears: rates are measured **across the whole
record, not from the last pair** (two surveys can be months apart with one
flown in a wet season), and the date is a **linear extrapolation** — a prompt
to go and look, not a prediction. Below half a metre a year the projection is
suppressed entirely rather than reported as a fabricated precision.

The six pits the forecast calls *Breached* are **exactly** the six the
independent pit-beyond detector finds. Two separate code paths, same answer.

`/api/v1/analytics/pit-expansion`, `/api/v1/analytics/pit-volumetry`,
`/api/v1/mines/{id}/pit-history` — and the `working-pits` OGC collection now
carries all 274 surveys rather than only the current one.

---

## Standards interoperability: OGC API - Features and STAC

GeoServer already served WMS and WFS. Alongside them the platform now speaks
**OGC API - Features Part 1 (Core)** — the JSON-native successor to WFS — and
publishes a **STAC** catalogue of the change-detection products.

This is what lets someone pull the data into their own stack without going
through this portal at all:

```
/api/v1/ogc/                                     landing page
/api/v1/ogc/conformance                          classes implemented
/api/v1/ogc/api                                  OpenAPI 3.0 definition
/api/v1/ogc/collections                          10 collections
/api/v1/ogc/collections/boreholes/items?bbox=...&limit=100
/api/v1/ogc/collections/boreholes/items/1
/api/v1/ogc/stac                                 STAC catalogue
/api/v1/ogc/stac/search?datetime=2026-01-01/2026-12-31
```

Ten collections: lease boundaries, working pits, OB dumps, subsidence zones,
forest diversions, reference layers, prospect blocks, boreholes, ore seams and
detected surface change — 1,392 features. QGIS opens the collections list
directly; `ogr2ogr` reads it through the OAPIF driver; any STAC client can
harvest the change products.

**What is claimed, and what is not.** Core, GeoJSON and OAS30 only. Parts 2–5
(CRS negotiation, CQL2 filtering, transactions) are not implemented and are
therefore not listed — a conformance class is a promise a validator tests, so
an unbacked claim is a defect rather than a feature. The `oas30` claim is only
in the list because a real OpenAPI 3.0 document is served at the `service-desc`
link, generated from the same collection catalogue as the endpoints.

**One catalogue, three backends.** `api/ogc.py` holds the collection
definitions, the conformance list and the document builders; the PostGIS API,
the preview server and the static exporter all import it. A collection added
there appears on every backend or on none.

The pit volume works the same way and for a sharper reason: `api/main.py`
does **not** compute the void in SQL. PostGIS hands over the ring
coordinates and `api/volumetry.py` — the same module the demo path uses —
turns them into a volume. Two implementations of one piece of arithmetic is
precisely how the grade contract drifted apart earlier in this project, each
side internally consistent and disagreeing with the other. This is deliberate:
the multi-mineral migration went in on one backend and not the others, and the
result was a panel reading `undefined–5200 kcal/kg` and a browser scan pricing
limestone off a chromite band. Each implementation was internally consistent,
which is why nothing caught it.

**On the serverless build** the whole API is pre-rendered to files and
`_redirects` rewrites the clean spec URLs onto them, because Pages matches
static paths exactly and will not resolve `/conformance` to `conformance.json`
by itself. Two things cannot survive that and are handled honestly rather than
faked: paging is absent because each collection is written whole (so
`numberMatched` genuinely equals `numberReturned`), and `/stac/search` returns
the complete item set with a link that states filters were not applied. Every
one of the 1,490 URLs reachable from the landing page was crawled through the
rewrite rules and resolves to JSON — none fall through to the SPA fallback.

---

## On a phone

The phone layout is a different layout, not a narrower one. At 375 px a 272 px
sidebar beside a map leaves about 100 px of map, which is the one thing on this
screen that genuinely needs the space.

- Controls move into a **drawer** behind a hamburger; it closes itself the
  moment a tool runs, because leaving it over the map hides what the tool just
  drew.
- The mine and prospect panels become **bottom sheets** at 64% height, and the
  map fit is padded to match — otherwise selecting a mine centres it underneath
  the panel describing it.
- **Landscape** is a different problem again: a bottom sheet at 740x360 left
  37 px of map, so the sheets go to the sides there and keep their full height.
- Arming a scan puts a **banner over the map**, since with the controls in a
  drawer there is otherwise nothing on screen to say the next tap will scan.
- Result rows wrap to two lines instead of ellipsing. `BPT/OC/0106 · pit 1…`
  tells nobody which mine it is.
- Touch targets are 44 px, inputs are 16 px so iOS does not zoom on focus, and
  the wide tables scroll inside their own box rather than pushing the page
  sideways.

Verified at 375x812, 768x1024 and 740x360: no horizontal overflow in any view,
and the product name renders in full — it was being crushed to zero width by
the tab bar and role selector, which is why the role selector now lives in the
drawer on a phone.

---

## Four kinds of scanning

Beyond the point-scan prospectivity above, the platform scans in three more ways.

### Sweep an area, not a point

`Sweep the district` grids the ground and assesses every cell — 476 cells at
2 km in **0.2 s**, via an STRtree index and a short-circuit that skips cells
with no drilling. Cells are square so they tile without double-counting.

**Tonnage is computed on an area of influence, not on the cell.** Crediting a
cell's whole area with the mean seam thickness of the holes inside it makes the
answer a function of your grid: the same ground reported 755 Mt at 3 km cells
and 365 Mt at 2 km. Each borehole is now credited a radius of influence set by
the actual drill spacing (0.70 × mean nearest-neighbour, clamped 250–1200 m —
below the 0.707 needed to tile a square grid, so it under-credits rather than
over-). Totals are now stable across cell sizes; the residual spread is edge
effect, and the UI says so.

### Satellite change detection

`New excavation from imagery` — vegetation index differenced between two dates,
vectorised, intersected with the sanctioned boundary. Amber is change inside
the lease (mines expand; expected), red is change outside it.

**The pipeline is real. The imagery is not.** There is no rasterio, GDAL or
scene access here, so `data/detect_change.py` synthesises two-date rasters with
the pit smaller on the earlier date. To use real data, replace
`_synthetic_scene()` with a rasterio read of Sentinel-2 L2A B04/B08 — everything
downstream is unchanged. Nothing in this repository has processed a satellite
scene, and the sensor field says `Sentinel-2 L2A (synthetic)`.

The step that makes it work is the **scene normalisation**. Two scenes months
apart differ everywhere; here the seasonal offset runs −0.05 to −0.17, larger
than the −0.25 threshold being looked for. A raw difference flags the entire
scene. The pipeline removes the scene-wide median first, normalising against the
scene's own unchanged majority — which is what lets one fixed threshold mean the
same thing in March and October.

No model, deliberately: an officer can be shown both scenes, the threshold and
the polygon, and dispute any of the three.

> **The imagery pipeline and the ground survey agree 6/6, with no false
> positives and no misses.** Two entirely different sources — reflectance and
> DGPS — identify the same six mines.

### Volumetric reconciliation

Everything removed from a pit was either coal or overburden, so the surveyed
void should equal `reported OB + coal tonnes ÷ 1.35`. `v_volumetric_reconciliation`
checks the returns **against the ground** rather than against themselves. A
return can be written to be internally consistent; it still has to agree with a
survey the mine office does not produce.

Normal population runs 0.90–1.26×; flagged cases 1.60–2.18×. Getting there took
three fixes — sizing the pit from actual rather than rated output, restricting
pits to producing mines (a minimum-depth clamp made a 3%-output mine look 8×
over-excavated), and offsetting rather than enlarging the beyond-boundary pits.
Narrowing the population beat tuning the threshold until false positives went
away.

### Document scanning

Full-text search over page text, field extraction, and the check that matters:
**the file against the database.** A mining lease states the sanctioned capacity
and the leased area, and so does the master record. When they disagree one of
them is wrong, and nobody knows until the two are compared.

`api/extraction.py` is real, and so is its failure mode. A survey report saying
*"the computed extent is X against a recorded area of Y"* contains both the
document's figure and the database's — and first-match-wins grabs Y, so the
document appears to agree no matter what X says. The extractor now rejects
matches preceded by "recorded", "registered" or "as per record".

**OCR itself is not implemented.** No engine and no scanned pages here; in
production PaddleOCR (Apache 2.0, handles Telugu) writes into
`documents.document_page.text`. Documents marked `ocr_required` have no text and
therefore no extracted fields — **475 of 1,091 pages, 56.5% searchable**. That
is reported on the dashboard rather than hidden, because a search over a
half-ingested repository misses things, and one of the eight planted
contradictions is invisible for exactly that reason:

| | |
|---|---|
| Planted document/master contradictions | 8 |
| Detected | **7** |
| Correctly missed — all relevant documents awaiting OCR | 1 |
| False positives | **0** |

---

## Reports

The document is what actually leaves the building — the notice that gets
served, the statement accounts works from. Three print-ready reports and CSV
extracts, all generated **in the browser**, so the live build and the
serverless build produce identical documents. A demo cannot show a report the
deployed version turns out not to produce.

| Report | From | Contains |
|---|---|---|
| **Mine Compliance Report** | any mine panel | Particulars, every finding with its extent and basis, 12 months of coal-against-overburden, grades, revenue, penalties, safety incidents, documents with lapsed clearances flagged |
| **Prospectivity Assessment** | any block or scan | Verdict, resource with the derivation spelled out, drilling evidence, land availability by constraint, reasons, full borehole log |
| **Coalfield MIS Summary** | dashboard | Position, compliance exceptions, monthly production, risk watchlist, stripping collapses, grade slippage, prospect blocks |

Plus CSV on the four analytical tables — watchlist, stripping collapse, grade
slippage, prospects — with a UTF-8 BOM so Excel opens them correctly on
Windows, and RFC 4180 quoting so a value containing a comma cannot shift every
column after it.

**Two rules the reports keep:**

1. **The document repeats the arithmetic, not just the conclusion.** Each
   report carries "how this was derived" boxes — why a stripping ratio below
   the mine's own median matters, how a tonnage was computed and on what
   assumed density, why grade slippage is arithmetic rather than inference.
   The platform refuses to emit a bare score; a document that dropped the
   workings on the way to the printer would undo that at the last step, and the
   printed page is what reaches a hearing.

2. **Every document is unmistakably a demo.** These templates are shaped like
   the notices a regulator really serves — which is exactly why the demo copy
   carries a "SYNTHETIC DEMONSTRATION DATA" watermark, a "this is not a served
   notice" banner, and a footer stating that nothing in it is a statutory
   notice, demand, resource statement or certificate.

Reference numbers are deterministic per subject per day, so reopening the same
report reproduces the same reference and it can be quoted.

---

## Putting it online (Cloudflare Pages)

**Cloudflare cannot run this stack.** Workers are V8 isolates — no PostgreSQL,
no PostGIS, no Python with Shapely or psycopg; D1 is SQLite with no spatial
extension. Anyone who says otherwise is proposing to rewrite the spatial
engine.

What works instead: the demonstration dataset is synthetic and fixed, so every
response is computed once and served as a file.

```bash
./cloudflare/build.sh
npx wrangler login                 # once - opens a browser, your account
npx wrangler pages deploy cloudflare/dist --project-name minewatch
```

`build.sh` regenerates the seed, validates the geometry, exports the API as
static JSON, builds the frontend in serverless mode and assembles the bundle:
**649 files, 4.8 MB**. Free tier, permanent URL, no server.

**No credential belongs in this repository.** `wrangler login` is an OAuth flow
into your own account; nothing here reads or stores a token.

### What changes in the serverless build

Two endpoints take free parameters and cannot be enumerated:

| | Dynamic | Serverless |
|---|---|---|
| **Scan a location** | PostGIS | **Computed in your browser** with Turf |
| **Buffer** | any distance | precomputed at 500 / 1000 / 2000 / 5000 m, and the control offers only those |

The scan matters too much to degrade into a snapped grid, so it moves to the
client. `web/src/scanClient.js` is a narrow port of `api/prospectivity.py` —
and the thresholds are **not retyped**: they are fetched from
`constants.json`, written straight out of the Python module at export time.
Logic can be reviewed side by side; numbers cannot drift apart silently.

**The two were cross-checked on identical input** (79.4660 E, 18.7614 N,
1500 m radius):

| | Python | Browser |
|---|---|---|
| Verdict / grade / confidence | Prime · G10 · Indicated | identical |
| Boreholes (coal-bearing) | 23 (21) | identical |
| Net seam / depth / GCV / SR | 16.27 m · 70.6 m · 4433 · 3.22 | identical |
| Recoverable | 136.448 Mt | 136.62 Mt (+0.13%) |
| Available area | 690.43 ha | 691.3 ha (+0.13%) |

Worst divergence 1.96%, on a 15 ha figure where 0.3 ha is 2%. That is circle
discretisation — Turf uses 96 steps, Shapely 64 — not a difference in logic.

The portal shows a "Serverless build" note in the sidebar so nobody mistakes it
for the live stack.

### The other option: Cloudflare Tunnel

If you want the **real** stack public — actual PostGIS, actual GeoServer, live
queries — run it locally and expose it:

```bash
docker compose up -d --build && ./geoserver/init-geoserver.sh
npx cloudflared tunnel --url http://localhost:5173
```

Full fidelity, and it is only up while your machine is. The static export is
the one that stays up.

---

## Layout

```
coalfield-platform/
├── docker-compose.yml           PostGIS · GeoServer · API · web
├── db/
│   ├── 01_schema.sql            six schemas, versioned spatial, hash-chained audit,
│   │                            10 analysis views
│   └── 02_seed.sql              GENERATED — do not hand-edit
├── data/
│   ├── generate_seed.py         deterministic synthetic data generator
│   ├── validate_seed.py         geometry + encoding validator (run after every regen)
│   ├── preview_server.py        runs the portal with no database (see above)
│   └── export_static.py         exports the whole API as static JSON
├── cloudflare/
│   ├── build.sh                 one command: seed -> validate -> export -> build
│   └── dist/                    GENERATED deployable bundle
├── geoserver/init-geoserver.sh  OGC layer publication, styles, and verification
├── api/
│   ├── main.py                  FastAPI over PostGIS
│   └── prospectivity.py         shared scoring — no DB, no geometry, no I/O
└── web/                         React 18 + OpenLayers 9
```

Six schemas: `mine_master` · `spatial` · `operations` · `revenue` ·
`documents` · `governance`.

Structural properties kept from the outset because they are cheap now and
expensive to retrofit: every FK resolves to `mine_master.mine`; geometry in
PostGIS with Z-value support (3D-ready); boundaries versioned and
non-destructive; `audit_log` append-only and hash-chained; every mutable table
carries `created_by`/`updated_by`/timestamps.

---

## Document binaries, OCR, and the things deliberately not built

`documents.document` has carried an `object_key` and an `ocr_status` since the
first schema, and **nothing read either**. The platform held document
metadata, page text and extracted fields, and not one byte of any actual PDF:
an officer could search a mine plan and not open it.

**Object storage** is now `api/objectstore.py`, behind
`GET /api/v1/documents/{id}/file`. It does *not* pick a vendor — that is an
open decision (MinIO's AGPL versus an Apache-2.0 alternative, owned by
architecture + compliance), and writing `import minio` would settle by default
a licensing question somebody is being paid to answer. There are two backends,
selected by one config value:

```bash
MINEWATCH_OBJECT_STORE=file:///var/lib/minewatch/objects
MINEWATCH_OBJECT_STORE=s3://bucket?endpoint=https://minio.internal&region=in-1
```

The s3 backend speaks the plain S3 API, so MinIO, Ceph RGW, Garage, R2 and S3
itself all work, and `boto3` is imported lazily so a filesystem deployment
never carries an AWS SDK. `data/check_objectstore.py` fails if a vendor import
ever appears — it reads the imports from the AST, not the text.

**An object key is untrusted input**, and this is the only place in the
platform where a caller-supplied string becomes a filesystem path.
`validate_key()` refuses traversal, absolute paths, backslashes, nulls, empty
segments and over-long keys, and `_resolve()` re-checks containment *after*
resolution so a symlink planted inside the root cannot point out of it. Keys
are rejected, never sanitised: a key that had to be cleaned up came from
somewhere unexpected, and quietly rewriting it turns a bug into a file in the
wrong place.

**OCR** is `api/ocr.py`: an engine registry, a confidence floor, and a runner
that carries the engine name and confidence into the database so a reviewer
can see what read a page and how sure it was. **No engine ships with it.**
Tesseract, PaddleOCR and the cloud APIs answer different questions — Telugu
and Devanagari support, licensing, whether page images may leave the
Department's network at all — and none of that is settled.

With no engine installed it reports exactly that and changes nothing. That
matters more than it looks: `api/extraction.py` pulls royalty figures and
lease areas out of page text, and a plausible hallucinated tonnage flowing
into a royalty demand is the worst failure this platform could have. A page
that cannot be read stays NULL, stays `ocr_required`, and stays *visibly*
unsearchable. `GET /api/v1/storage/status` reports both the store and the OCR
engine, so "search finds nothing" always has a stated cause.

### What was deliberately not built

| | Why not |
|---|---|
| **Kafka** | Nothing here produces a stream. `data/monitor.py` reacts to a Sentinel-2 pass every few days, and `watch.py` measured 12 usable optical scenes in 90 days over Talcher. A broker would be infrastructure for a load that does not exist, and one more thing to run in a Department data centre. |
| **OpenSearch** | `idx_page_fts` already serves document search from Postgres at this corpus size. A second search engine means a second copy of the text and a reindex path that can silently fall behind — the failure this repository has already paid for once with stale view columns. |
| **An AI/ML service** | Argued against on the record. `detect_change.py` chooses index differencing precisely because an officer can be shown the two scenes, the threshold and the polygon and can disagree with any of them; a segmentation network would score better on a benchmark and could not be interrogated in a hearing. D7 makes the same point from the measurement side. Adding one now would contradict a documented decision, not fill a gap. |

Each of these is a decision that can be revisited with a reason. None of them
is blocked on code.

---

## TLS, and what is still plaintext

Nothing in this stack terminated TLS to begin with: the portal, the gateway,
GeoServer and Keycloak all spoke plain HTTP, and the OIDC flow carried an
access token over it. TLS is an **overlay**, not the default, because
START-HERE.md promises that `docker compose up -d --build` works on a laptop
with nothing else installed, and a stack that refuses to start until somebody
generates a certificate breaks that promise.

```bash
./deploy/make-dev-cert.sh
docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d --build
python data/check_tls.py --base https://localhost:8443 \
                         --dsn "postgresql://minewatch_app:app@localhost:5432/coalwatch?sslmode=require"
```

**Covered.** The portal, the API through the gateway and GeoServer behind
nginx on 443; Keycloak terminating its own TLS on 8543; and **Postgres**,
where the part that matters is not the certificate but `deploy/pg_hba_tls.conf`.
`ssl=on` by itself means the server *supports* TLS and still answers anything
that declines it — so a deployment can believe it is encrypted while a
misconfigured client reads every lease boundary in clear text. That file has
`hostssl` lines and no `host` lines, so a plaintext connection is refused at
the handshake. `data/check_tls.py --dsn` asserts both halves: that the
connection negotiates TLS 1.3, and that one with `sslmode=disable` is refused
**by pg_hba** rather than by something else.

**Still plaintext, stated rather than implied.** HTTP *between* containers:
the portal to Kong, Kong to the two APIs, and both APIs to Keycloak's JWKS
endpoint. On a single host that network is a loopback bridge and the exposure
is small; across hosts it is not, and that is the next piece of work. The
development certificate already carries `api`, `java-api` and `postgis` as
subject alternative names, so the certificate half of it is done.

**`sslmode=require`, not `verify-full`.** The development certificate is
self-signed, so verification would fail against it, and shipping a root CA
that nobody checks would be worse than saying which level is in use. A
deployment with a real certificate raises `PGSSLMODE` to `verify-full` and
changes nothing else.

## Known deviations from a production build

Both are conscious. Neither should drift into a delivery baseline by accident.

| Prototype | Production | Why |
|---|---|---|
| FastAPI (Python) | Whatever the delivery stack specifies | The demonstrated stack is PostGIS/GeoServer/OpenLayers/React; the API language is not on screen. Python is fast to build in and the AI/ML path is Python anyway. |
| Hand-rolled CSS charts | Apache Superset | Keeps the offline mode working and the bundle small. Superset is the production answer for configurable dashboards. |

Not implemented here: Keycloak (RBAC is simulated client-side), and — by
decision rather than omission — Kafka, OpenSearch and any AI/ML service. See
*Document binaries, OCR, and the things deliberately not built* below.

Automated change detection against a lease boundary now exists and needs none
of the above: `data/ingest_leases.py` loads a Directorate's sanctioned extents,
`data/detect_leases.py` runs real Sentinel-2 NDVI differencing and splits the
change on that boundary, and `data/monitor.py` closes the loop — new scene,
re-examine, queue for an officer. It runs on CPU with no model, per
`gis/OPEN_SOURCE_DELIVERY_PLAN.md` §2.4 — a bid document held outside
this repository (DECISIONS.md D6).

**What is still missing to run this for real is the register itself.** Nobody
has supplied sanctioned lease extents, so there is nothing authoritative to
measure against, and the detector says so rather than substituting an OSM
outline: on a register not marked `--authoritative` it reports change beyond
the *mapped outline* and refuses to phrase it as a breach.

The enforcement write side is real: cases carry evidence frozen at open, a
transition table enforced in both `api/cases.py` and `db/05_enforcement.sql`,
and a hash-chained audit log that `data/check_cases.py` actively tries to
forge. The portal carries it: **Open case** on any worklist row raises one with that
finding's figures frozen into it, and the **Cases** tab shows each case's
evidence, its history with the actor on every step, and only the next steps the
rules actually allow — the buttons are built from `GET
/enforcement/transitions`, not from a list copied into the frontend, so a rule
changed in `api/cases.py` and `db/05_enforcement.sql` cannot leave a stale
button behind. The audit chain's status is in the header, and a broken one is
the loudest thing on the page.

One thing it does not have: on the preview server the actor is whatever the
request claims, because that backend has no identity at all. The PostGIS
backend takes the actor from the validated token instead, and both report
`actor_is_unverified` — the portal marks every such name *(claimed)* rather
than presenting it as an identity.
