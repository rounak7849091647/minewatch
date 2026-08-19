# HANDOFF — DMG Telangana Web-GIS Project

**Read this first.** It is the entry point for anyone picking up this work,
including a fresh Claude session with no prior context.

> ⚠️ **Confidential.** This bundle contains `Technical_Bid_DMG_GIS_FINAL.pdf`,
> marked *Proprietary & Confidential* by Legal Care AI Private Limited. Share
> only with people authorised to see the bid.

---

## 1. What this is

| | |
|---|---|
| **Tender** | TGTS/HWP3/DMG-GIS/2026 |
| **Project** | Web-based GIS-enabled Mine Monitoring Platform & Decision Support System |
| **Client** | Department of Mines & Geology, Govt. of Telangana |
| **Tendering authority** | Telangana Technology Services Ltd (TGTS), Hyderabad |
| **Bidder / SI** | Legal Care AI Private Limited |
| **Bid submitted** | 25 Jul 2026 (deadline was 27 Jul 2026) |
| **Bundle prepared** | 05 Aug 2026 |
| **Award status** | **Not yet announced.** TEC technical demonstration still ahead. |

The bid commits to a 100% open-source platform (GeoServer, PostgreSQL/PostGIS,
Java Spring Boot, ReactJS, OpenLayers) delivered in **120 days** from work order,
followed by **32 months** of SLA-backed O&M.

---

## 2. Where things stand

Three tracks. **Only Track A is live right now.**

| Track | Window | Status |
|---|---|---|
| **A — Pre-award**: TEC demonstration + pending submission items | Now → award | **ACTIVE** |
| **B — Delivery**: work order (T) → Go-Live (T+120 = T1) | On award | Planned, not started |
| **C — O&M**: 32 months | T1 onward | Planned, not started |

**The immediate priority is the TEC demonstration.** It carries 35 of 100
technical marks, and §15.3 of the bid requires a *working* Web-GIS application
on the delivery stack — not slides, not a mock-up.

A working prototype has been built and is in this bundle. It has not yet been
run end-to-end (see §6).

---

## 3. What's in this bundle

```
.
├── HANDOFF.md                          ← you are here
├── PROJECT_PLAN.md                     full execution plan, all three tracks
├── AI_ML_STACK.md                      self-hosted open-source AI/ML tooling decisions
├── Technical_Bid_DMG_GIS_FINAL.pdf     the submitted bid (52 pp.) — source of truth
└── prototype/                          working Web-GIS demo application
    ├── README.md                       run instructions + demo run sheet
    ├── docker-compose.yml              PostGIS · GeoServer · API · web
    ├── db/01_schema.sql                six schemas, lease-centric
    ├── db/02_seed.sql                  GENERATED — do not hand-edit
    ├── data/generate_seed.py           deterministic synthetic data generator
    ├── geoserver/init-geoserver.sh     OGC layer publication via REST
    ├── api/                            FastAPI over PostGIS
    └── web/                            React 18 + OpenLayers 9
```

**Document map — read in this order:**

1. `HANDOFF.md` (this file) — context and current state
2. `PROJECT_PLAN.md` — what happens when, who does it, what the gates are
3. `prototype/README.md` — how to run the demo and what to show
4. `AI_ML_STACK.md` — only if working on the AI/ML scope
5. `Technical_Bid_DMG_GIS_FINAL.pdf` — the contractual source of truth; every
   commitment in the other documents traces back to a section of this

---

## 4. Run the prototype

Requires Docker. **Start Docker Desktop first** — it was not running when this
bundle was built, which is why the stack is unverified end-to-end.

```bash
cd prototype && docker compose up -d --build
```

Wait ~60 s for GeoServer, then publish the OGC layers:

```bash
./geoserver/init-geoserver.sh
```

| Surface | URL |
|---|---|
| Portal | http://localhost:5173 |
| API docs (OpenAPI 3.0) | http://localhost:8000/docs |
| GeoServer | http://localhost:8080/geoserver (`admin` / `geoserver`) |
| WFS capabilities | http://localhost:8080/geoserver/dmg/wfs?service=WFS&version=2.0.0&request=GetCapabilities |

Frontend dev with hot reload: `cd web && npm install && npm run dev`

Full reset: `docker compose down -v && docker compose up -d --build`

---

## 5. What the prototype does

All data is **synthetic**. District centroids are real Telangana coordinates;
every lease, boundary, production figure and leaseholder is fabricated. Royalty
rates are indicative, not the statutory schedule.

- Multi-layer 2D map — lease boundaries by status, forest, eco-sensitive zones,
  water bodies; per-layer toggle + opacity
- Search with auto-suggest (lease no. / mine name / leaseholder)
- Click any lease → **consolidated view**: master data, 12-month production,
  revenue & outstanding, spatial record with accuracy/quality, compliance,
  documents — all in one panel
- Spatial analysis — buffer, lease-on-lease conflict detection, protected-area
  encroachment
- Boundary version history — superseded vs current, overlaid
- Temporal swipe comparison
- Dashboards — 7 KPIs, district/mineral/status breakdowns, production trend,
  risk watchlist, anomaly table, expiry tracker; district rows drill into the map
- RBAC — Field Officer / District Officer / Executive, jurisdiction-locked,
  sensitive layers restricted by role
- Anomaly detection — robust MAD z-score, with the deviation **explained**
  (vs the lease's own median, and vs approved capacity)

**Dataset:** 220 leases · 10 districts · 235 boundaries (15 versioned) ·
4,536 production records · 24 reference layers · **6 planted boundary conflicts**
· **9 planted anomalies** (3.3×–4.5×) · 31 encroachment cases.

The generator is **deterministic** (seed `20260805`). This is deliberate — you
rehearse against specific leases and those must not move between the dry run and
the TEC session. **Do not remove the fixed seed.**

---

## 6. Verified vs not verified

Be precise about this; do not assume the stack works.

**Verified:**
- Frontend builds clean — `vite build`, 268 modules, 509 kB
- `api/main.py` and `data/generate_seed.py` compile
- Seed SQL: 5,413 INSERT statements, balanced parentheses
- **Geometry: 0 self-intersecting polygons, all rings closed, 6/6 planted
  overlaps confirmed to actually intersect, 31 lease/reference intersections**

**NOT verified — Docker daemon was stopped:**
- Schema applying in PostGIS
- API returning data end-to-end
- GeoServer layer registration
- The frontend against a live API

**First task for whoever picks this up:** start Docker, bring the stack up, and
confirm all four.

> A geometry bug was caught and fixed during the build: the first generator
> sorted random angles then forced minimum separation, which can push the final
> vertex past 2π and wrap the ring. One polygon came out self-intersecting, and
> PostGIS throws `TopologyException` on `ST_Intersection` for those — exactly
> the call conflict detection depends on. It would have failed mid-demo on the
> centerpiece feature. Now uses evenly-spaced angles with bounded jitter.

---

## 7. Open decisions and flags

These are the things that need a human decision. They are the most important
part of this handoff.

### 🔴 Blocking — evidence for §16.4 items 4 and 5 (30 marks)

Turnover (FY 2022–25) and prior open-source GIS project experience are worth
15 marks each. Bid §1.7 states the DPIIT certificate substitutes for the
*supporting documentation* under Pre-Bid Serials 167/168 but **does not waive
the evaluation criteria themselves**. Against a 70/100 qualifying floor this is
tight. Resolve what evidence can actually be produced, and brief the presenters
to carry the substantive-capability argument in the room.

### 🔴 Offline fallback for the demo

Both base maps are external tile services. Bad venue Wi-Fi kills the demo, and
that is 20 marks. Pre-seed a GeoWebCache tile cache or ship an MBTiles basemap,
then rehearse with the network off. **Not built yet.**

### 🟠 Concurrency target is inconsistent inside the bid

§8.1 says 100 hits/sec for the Go-Live demonstration. §1.1 records the Pre-Bid
clarification (Serials 125, 101) that testing must cover the full Annexure IX
load — **1,000 concurrent users, 2,500 peak**, with 500 concurrent GIS users as
a subset (Serial 233). Size, tune and test to 1,000/2,500. Treat 100 hits/sec as
the demonstration floor, not the engineering target.

### 🟠 Hardware sizing has no GPU nodes

Bid §3.4.1 lists no GPU. Infrastructure is Department-provisioned; sizing is the
SI's responsibility. Any satellite change detection or local LLM needs GPU.
Final sizing is confirmed jointly with TGTS **during the SRS phase, which closes
at T+30** (Serials 88, 235). Miss that window and there is no contractual route
to add GPU later. See `AI_ML_STACK.md` §4.1 for indicative nodes.

### 🟠 Department infra provisioning by T+5

The entire T+120 schedule assumes the Department has cloud and hardware
configured by T+5 (Serials 70, 82, 86, 88, 189). It is the only dependency that
can consume the whole ~32-day internal buffer before a line of production code
exists. Raise at kick-off, log as a formal dependency, escalate immediately if
at risk. This risk is **not** in the bid's own register — it was added in
`PROJECT_PLAN.md` §5.

### 🟡 Model licences (if adopting AI/ML)

Avoid Llama and Gemma — their licences are not OSI-approved, and bid §3.2 claims
"recognized open-source licenses (Apache/MIT/BSD/GPL)" at every layer. Use
Qwen 3 or Mistral (genuinely Apache 2.0). Ultralytics YOLO is AGPL-3.0. Model
weights carry different terms than the repo hosting them.

### 🟡 Prototype uses FastAPI, not Spring Boot

Bid §3.2 names Java 21 + Spring Boot 3.x for delivery. The prototype uses
FastAPI because §15.3 scopes the *demonstrated* stack to
PostGIS/GeoServer/OpenLayers/React — the API language is not shown — and Python
buys ~2 weeks. Documented in `prototype/README.md` and in a header comment in
`api/main.py`. **This must not drift into the delivery baseline by accident.**

### 🟡 Prototype credentials are in the repository

`dmg/dmg` and `admin/geoserver`. Change before any non-local use.

---

## 8. Immediate next actions

From `PROJECT_PLAN.md` §7:

| # | Action | Owner |
|---|---|---|
| 1 | Start Docker, verify the prototype stack end-to-end | Engineering |
| 2 | Build the offline tile fallback and rehearse with the network off | Engineering |
| 3 | Resolve evidence position on §16.4 items 4 and 5 — **blocking** | Finance / BD |
| 4 | Close §16.4 items 1, 2, 6 (30 marks, fully in our control) | HR / Compliance |
| 5 | Complete Form P7 — named personnel, 16 dev + 6 O&M roles, no consolidation | PM |
| 6 | Two timed dry runs with the actual presenter team | PM |
| 7 | Draft the T+5 infrastructure dependency letter for kick-off | Cloud/DevOps |

---

## 9. Starting a fresh Claude session on this work

Put this bundle in a folder, open Claude Code there, and paste:

```
I'm working on a government GIS tender project. Read HANDOFF.md first — it's the
entry point and explains everything. Then read PROJECT_PLAN.md for the delivery
plan, and prototype/README.md if the task touches the demo application.

Technical_Bid_DMG_GIS_FINAL.pdf is the submitted bid and the contractual source
of truth — it's 52 pages, so read it with the pages parameter in ranges, not all
at once. Every commitment in the other documents traces back to a section of it.

Key context: the bid was submitted 25 Jul 2026, award is not yet announced, and
the immediate priority is the TEC technical demonstration (35 of 100 technical
marks). Section 7 of HANDOFF.md lists open decisions — please don't silently
resolve those, flag them.

<then your actual task>
```

**Notes for whoever's Claude picks this up:**

- The PDF has no text layer issues but is 52 pages — read it in ranges.
  `pdftotext` was not available on the original machine; a `pypdf` extraction in
  a venv worked fine.
- `prototype/db/02_seed.sql` is **generated**. Never hand-edit it. Change
  `data/generate_seed.py` and re-run `python3 data/generate_seed.py`.
- The generator is stdlib-only and needs no dependencies.
- Don't remove the fixed random seed — demo reproducibility depends on it.
- Section 7 above lists decisions that belong to a human. Surface them rather
  than picking a default.
