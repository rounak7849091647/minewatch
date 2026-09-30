# DMG Telangana Web-GIS — Demonstration Prototype

Working Web-GIS application on the delivery stack, built for the TEC technical
demonstration (Technical Bid §15.0 — **35 of 100 technical marks**).

Per §15.3 this is a real application on the proposed stack, not a mock-up:
**PostgreSQL 16 + PostGIS 3.4 · GeoServer · OpenLayers 9 · React 18.**

> All data is **synthetic**. District centroids are real Telangana coordinates;
> every lease, boundary, production figure, royalty ledger and leaseholder is
> fabricated. Royalty rates are indicative and are **not** the statutory schedule.

---

## Run it

```bash
docker compose up -d --build
```

Then, once GeoServer is responding (~60 s), publish the OGC layers:

```bash
./geoserver/init-geoserver.sh
```

| Surface | URL |
|---|---|
| Portal | http://localhost:5173 |
| API docs (OpenAPI 3.0) | http://localhost:8000/docs |
| GeoServer admin | http://localhost:8080/geoserver (`admin` / `geoserver`) |
| WMS capabilities | http://localhost:8080/geoserver/dmg/wms?service=WMS&version=1.3.0&request=GetCapabilities |
| WFS capabilities | http://localhost:8080/geoserver/dmg/wfs?service=WFS&version=2.0.0&request=GetCapabilities |
| PostGIS | `localhost:5432` — `dmg` / `dmg` / `dmg_gis` |

Frontend development with hot reload:

```bash
cd web && npm install && npm run dev
```

Reset everything including the database:

```bash
docker compose down -v && docker compose up -d --build
```

---

## Regenerating the data

```bash
python3 data/generate_seed.py
```

Stdlib only — no dependencies. Writes `db/02_seed.sql`, which Postgres applies
on first boot after `db/01_schema.sql`.

**The generator is deterministic** (seed `20260805`). This is not incidental:
you rehearse against specific leases with specific anomalies and specific
overlaps, and those must be in the same place at the TEC session as they were
in the dry run. Do not remove the fixed seed.

Current dataset:

| | |
|---|---|
| Leases | 220 across 10 districts |
| Boundaries | 235 (15 leases carry a superseded version) |
| Reference layers | 24 (forest, eco-sensitive, water bodies) |
| Production periods | 4,536 monthly records over 24 months |
| DGPS surveys | 99 |
| **Planted boundary conflicts** | **6 pairs** — verified to intersect |
| **Planted production anomalies** | **9** — 3.3× to 4.5× spikes |
| Lease/reference intersections | 31 encroachment cases |

The cheat sheet — which leases, which months, which spike factors — is written
as comments at the foot of `db/02_seed.sql` and printed by the generator.

---

## What it demonstrates

Mapped to the six scored components of Pre-Bid Minutes Serial 172.

| # | Scored component | Marks | Where |
|---|---|---|---|
| 1 | Multi-format visualization — 2D imagery, thematic layers, interactive tools, navigation | 5 | Map canvas, layer panel, swipe, analysis toolbox |
| 2 | Dashboards — configurable, operational monitoring and analytics | 5 | Dashboards tab, district drill-down |
| 3 | Understanding the project requirements | 5 | Lease-centric model throughout |
| 4 | Implementation methodology, resources, training, risk | 5 | `../PROJECT_PLAN.md` (held outside this repository — DECISIONS.md D6) |
| 5 | Technical architecture & hardware sizing | 5 | Bid §3.0, §3.4.1 |
| 6 | O&M, helpdesk, escalation, exit management | 10 | Bid §10.1, §10.2, §10.5 |

**Implemented here:**

- **Multi-layer 2D map** — lease boundaries styled by status, reserved forest,
  eco-sensitive zones, water bodies; per-layer toggle and opacity; legend swatches
- **Search with auto-suggest** — lease no., mine name, leaseholder (`pg_trgm`)
- **Identify & consolidated lease view** — click any lease for spatial +
  operational + financial + compliance + documents in one panel
- **Spatial analysis** — buffer (any distance) with everything caught inside,
  lease-on-lease conflict detection, protected-area encroachment
- **Boundary version history** — superseded and current versions overlaid,
  demonstrating non-destructive versioning and the rollback path
- **Temporal swipe** — draggable comparison between two imagery sources
- **Dashboards** — 7 KPIs, district/mineral/status breakdowns, production trend,
  risk watchlist, anomaly table, expiry tracker; district rows drill into the map
- **RBAC** — Field Officer / District Officer / Executive. Field and district
  roles are jurisdiction-locked; eco-sensitive layers are restricted by role
- **Anomaly detection** — robust MAD z-score with the deviation *explained*
  (observed vs the lease's own median, and vs approved capacity)
- **Risk watchlist** — spatial conflict fused with operational anomaly, weights
  visible and tunable rather than learned
- **Coordinate readout** on hover, scale bar — explicit Module 1 requirements

---

## Suggested demo sequence

Matches the §15.2 run sheet. Roughly 16 minutes of prototype time.

1. **Open on the state view, Executive role.** 220 leases, all layers on. Toggle
   forest and eco-sensitive to show the layer framework and opacity control. *(1 min)*
2. **Search** "Kakatiya" or a lease number → auto-suggest → select → the map
   flies to the lease and the consolidated panel opens. Walk the panel: master
   data, 12-month production spark, revenue with outstanding, spatial record with
   accuracy and quality, documents. **This is the single-source-of-truth claim,
   made concrete.** *(3 min)*
3. **Boundary version history** on a versioned lease — superseded ring in red
   dashes, current in blue. Historical states permanently retrievable. *(1 min)*
4. **Detect lease conflicts** → 6 conflicts, ranked by overlap area, intersection
   geometry drawn in red. Click through to a lease. *(2 min)*
5. **Protected-area encroachment** → leases inside forest / eco-sensitive zones
   with encroachment area in hectares. *(1 min)*
6. **Buffer** 500 m on the selected lease → everything caught inside, with
   distances. *(1 min)*
7. **Swipe** → drag the imagery divider. This is the change-detection workflow;
   say the automated version is TorchGeo/Prithvi and needs the GPU nodes in the
   sizing. *(1 min)*
8. **Dashboards tab** → KPIs, then click a district row → back to the map,
   filtered. That is the bidirectional GIS drill-down. *(3 min)*
9. **Anomaly table** → a flagged lease with "4.5× its own median, 380% of monthly
   approved capacity". Say explicitly: *the system recommends, officers decide.* *(2 min)*
10. **Switch role to Field Officer** → jurisdiction locks to one district,
    eco-sensitive layer greys out as restricted. *(1 min)*

Have the **WFS GetCapabilities** document in a browser tab. OGC compliance is
claimed repeatedly in the bid (§3.1, §4.1, §9.2); showing a live capabilities
document beats describing it.

---

## Before the TEC session

- [ ] **Offline fallback.** Both base maps are external tile services. Venue
      Wi-Fi failing must not kill the demo — pre-seed a local tile cache via
      GeoWebCache, or ship an MBTiles basemap, and rehearse with the network off.
- [ ] **Two timed dry runs** with the actual presenter team (§15.4 — the
      Committee is supposed to meet the delivery team, not a pre-sales proxy).
- [ ] **Change every credential.** `dmg/dmg` and `admin/geoserver` are prototype
      values and are in this repository.
- [ ] Confirm the venue's screen aspect ratio; the layout assumes ≥1280 px wide.
- [ ] Rehearse the answer to "is this real data?" — it is synthetic, say so
      plainly and immediately. Serial 165 expressly permits generic datasets.

---

## Deliberate deviations from the delivery architecture

Both are conscious and time-boxed. Neither should drift into the delivery baseline.

| Prototype | Delivery | Why |
|---|---|---|
| FastAPI (Python) | Java 21 + Spring Boot 3.x (§3.2) | §15.3 scopes the demonstrated stack to PostGIS/GeoServer/OpenLayers/React — the API language is not shown. Python buys ~2 weeks, and the AI/ML inference service is Python in the delivery architecture anyway. |
| Hand-rolled CSS charts | Apache Superset (§3.2) | Keeps the offline fallback working and the bundle small. Superset is the delivery answer for configurable dashboards. |

Not implemented here, and out of scope for the demonstration: Keycloak
(RBAC is simulated client-side), MinIO document binaries (metadata only),
Kafka, OpenSearch, the AI/ML service as a separate container.

---

## Layout

```
prototype/
├── docker-compose.yml          PostGIS · GeoServer · API · web
├── db/
│   ├── 01_schema.sql           six schemas, versioned spatial, hash-chained audit
│   └── 02_seed.sql             GENERATED — do not hand-edit
├── data/generate_seed.py       deterministic synthetic data generator
├── geoserver/init-geoserver.sh OGC layer publication via REST
├── api/                        FastAPI over PostGIS
└── web/                        React 18 + OpenLayers 9
```
