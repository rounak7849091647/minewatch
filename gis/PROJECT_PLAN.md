# DMG Telangana — Web-GIS Mine Monitoring & Decision Support System
## Project Execution Plan

**Tender:** TGTS/HWP3/DMG-GIS/2026
**Client:** Department of Mines & Geology, Govt. of Telangana (via TGTS)
**Bidder / SI:** Legal Care AI Private Limited
**Source of truth:** `Technical_Bid_DMG_GIS_FINAL.pdf` (52 pp., submitted 25 Jul 2026)
**Plan date:** 05 Aug 2026

---

## 0. Where we are and what this plan covers

The technical bid was submitted on 25 Jul 2026 against a 27 Jul 2026 deadline. Award has not been
announced. The plan therefore has three tracks, only the first of which is live today:

| Track | Window | Status |
|---|---|---|
| **A. Pre-award** — TEC demonstration, prototype, pending submission items | Now → award | **Active now** |
| **B. Delivery** — work order (T) to Go-Live (T+120 = T1) | T → T1 | Contingent on award |
| **C. O&M** — 32 months, co-terminus with contract | T1 → T1+32 mo | Contingent on award |

**Anchor commitments the whole plan is built to defend** (from §2.1, amended by Pre-Bid Minutes 05/03/2026):

- SRS signed off — **T+30** (internal target T+13)
- Beta Go-Live — **T+90** (internal target T+70)
- Go-Live — **T+120 = T1** (internal target T+88)
- Payment split — 15% SRS / 50% Beta / 35% Go-Live / O&M in 11 quarterly instalments
- Uptime ≥99%/month, basic map ≤2 s, complex map ≤5 s, 100 hits/sec sustained, RTO ≤4 h, RPO ≤15 min
- **100% of ALL UAT defects fixed within 1 week and retested before Go-Live** (Serial 100 — no tiered closure)

The ~32-day internal buffer between our targets and the contractual dates is the single most valuable
asset in this plan. Every decision below is judged by whether it protects that buffer.

---

# TRACK A — Pre-Award (active now)

## A.1 Critical path: the TEC demonstration

35 of 100 technical marks ride on the demonstration (§15.0). It is scored against six itemised
components under Serial 172, and the prototype must be a **working Web-GIS app on the delivery stack**
(PostGIS + GeoServer + OpenLayers + React) — not a mock-up (§15.3).

**Prototype scope — build order (highest marks per unit of effort first):**

| # | Capability | Marks tied | Effort | Build order |
|---|---|---|---|---|
| 1 | Multi-layer 2D map: lease boundaries, admin hierarchy, forest/eco-sensitive, water bodies, transport — toggle + opacity + legend | 5 | M | 1 |
| 2 | Configurable dashboards + chart→map drill-down, filters by district/mineral/status, export | 5 | M | 2 |
| 3 | Spatial analysis: buffer, proximity, overlay conflict detection vs protected zone, measurement, compliance report | 5 (shared with #1) | M | 3 |
| 4 | Navigation & search: pan/zoom/identify, bookmarks, auto-suggest by lease ID / mine / mineral / leaseholder / district→mandal→village | — (supports #1) | S | 4 |
| 5 | Temporal swipe comparison across imagery dates | — (supports #1) | S | 5 |
| 6 | RBAC: distinct Field Officer / District Officer / Executive views | — (evidences §4.5) | S | 6 |

**Demo data:** generic geospatial datasets are acceptable (Serial 165), but the bid commits to
lease-centric sample data to evidence domain understanding. Build a synthetic Telangana lease dataset:
~200 leases across 5–6 districts with realistic mineral types, production series (including 3–4 planted
anomalies for the AI/ML story), royalty ledgers, and 2–3 deliberate boundary-overlap cases for the
conflict-detection demo.

**Run sheet is fixed at ~30 min + Q&A** (§15.2). Rehearse to the clock: 3 min understanding / 7 min map
canvas / 4 min spatial analysis / 5 min dashboards / 4 min delivery approach / 3 min architecture &
sizing / 6 min O&M + exit.

**Presenters** (§15.4) — must be the same people committed in Form P7, not pre-sales:
PM (understanding + approach), GIS Solution Architect (prototype + spatial), Technical/Cloud Architect
(architecture + sizing), O&M Service Manager (O&M + exit).

**Logistics:** prototype runs on our own infrastructure, in person at TGTS. Rehearse on the venue
network profile; have a fully offline fallback (local containers + pre-seeded tiles) — a demo that
dies on venue Wi-Fi loses 20 marks.

## A.2 Pending submission items (§16.4) — 30 marks in our direct control

| # | Item | Where | Marks | Owner |
|---|---|---|---|---|
| 1 | IT professionals on roll — HR-certified list (Name, Designation, Qualification, Domain, Experience) | §11.0, Form T5 | 10 | HR |
| 2 | Certifications — ISO 9001:2015 (2), ISO 27001:2013/2022 (3), CMMI L3 (2) / L5 (5), valid copies | §1.8, Form T3 | 10 | Compliance |
| 3 | Form P7 — named personnel for **16 dev + 6 O&M roles, no role consolidation** (Serial 136) | §11.1–11.2, Form P7 | Eligibility | PM |
| 4 | Turnover FY 2022–25 — audited financials, or DPIIT certificate as permitted alternative | PQ docs | 15 | Finance |
| 5 | Open-source Web/Mobile GIS experience — work orders + completion certs, or DPIIT alternative | PQ docs | 15 | BD |
| 6 | Data security & compliance self-declaration on letterhead + proofs | Form T3 | 10 | Compliance |
| 7 | EMD ₹5.00 lakh, or DPIIT certificate for exemption | Financial bid | Eligibility | Finance |
| 8 | Bidder name, submission date, authorised signatory on cover + Forms T1–T5 | Cover, T1–T5 | Eligibility | PM |

**Flag — this is the largest open risk in Track A.** The bid states the DPIIT certificate substitutes
for *supporting documentation* under Serials 167/168 but **does not waive the evaluation criteria**
(§1.7). Items 4 and 5 carry 30 marks between them. If we cannot evidence turnover and prior GIS project
experience on merit, the technical score depends disproportionately on the demonstration (35) plus
manpower/certifications/security declaration (30). Against a 70/100 qualifying floor, that is tight.
Resolve before the TEC session: confirm exactly what evidence we can produce for items 4 and 5, and
brief the presenters to carry the substantive-capability argument in the room.

## A.3 Track A timeline

```
Week 1   Prototype scaffold: PostGIS + GeoServer + OpenLayers + React containerised; synthetic dataset v1
Week 2   Map canvas, layer control, search/identify, bookmarks; dashboards v1
Week 3   Spatial analysis toolset, swipe, RBAC views, compliance report export; dataset v2 with anomalies
Week 4   Dry run 1 (internal, timed) → fixes → dry run 2 with full presenter team → offline fallback verified
Ongoing  §16.4 items closed in parallel; do not serialise behind the prototype
```

---

# TRACK B — Delivery (T → T+120)

## B.1 Phase map

| Phase | Contract | Internal | Exit gate |
|---|---|---|---|
| Initiation & landing zone | T → T+10 | T → T+8 | Project plan submitted; Dev/QA envs live; CI/CD green |
| Requirements & SRS | T+10 → T+30 | → T+13 | **Signed SRS + data model + API catalogue + wireframes → 15% payment** |
| Sprints 1–4 + data onboarding | T+30 → T+84 | → T+72 | All 11 modules feature-complete |
| Hardening → Beta Go-Live | T+84 → T+90 | → T+70 | **SIT passed, data onboarded, perf baseline → 50% payment** |
| UAT, security audit, training | T+90 → T+115 | → T+82 | 100% UAT defects closed; zero high/critical security findings |
| Go-Live cutover | T+115 → T+120 | → T+88 | **Go-Live checklist (§2.3.14 a–l) → 35% payment** |
| Hypercare | T1 → T1+30d | same | Stabilised; handover to steady-state O&M |

## B.2 Sprint plan (from §2.3, unchanged)

| Sprint | Window | Scope | Department demo |
|---|---|---|---|
| **0** | T → T+30 | Environments, CI/CD, GIS platform baseline, SRS, data model, wireframes | SRS walkthrough + sign-off |
| **1** | T+30 → T+45 | GIS portal core (layers, nav, search, identify); lease master CRUD; Keycloak RBAC/MFA/SSO; audit framework | Live map with lease + reference layers; role-based login |
| **2** | T+45 → T+60 | Spatial repository (DGPS/ETS versioning); document management + approval workflows; measurement & spatial analysis | Consolidated lease view; doc upload/preview/approve; buffer & conflict analysis |
| **3** | T+60 → T+72 | Operational & financial modules; royalty engine; bulk upload; validation rules; notification service | Production entry → royalty computation → reminder, end to end |
| **4** | T+72 → T+84 | Dashboards & MIS (Superset + GIS drill-down); AI/ML anomaly detection; integrations; exports | Executive dashboard, anomaly alerts, integration round-trips |
| **Hardening** | T+84 → T+90 | SIT closure, perf tuning, defect burn-down | Beta Go-Live readiness review |

**Parallel streams that must not slip behind the sprint train:**

- **Spatial data onboarding** — T+15 (kick-off) / T+30 → T+80, GIS Data Specialist-led, seven-stage
  pipeline with a validation quality gate and non-destructive versioned loading (§6.1). District-batch
  sign-off from the Department; issue log with resolution SLAs.
- **Integrations** — T+45 → T+90 (bid sequences from T+45 to leave a month of certification headroom,
  §9.2). Stub-based development from Sprint 1 so integration work is never blocked on a departmental
  endpoint that arrives late.
- **Security** — SAST/DAST from Sprint 1; interim VAPT at Beta; CERT-In empanelled audit scheduled with
  **two remediation cycles** before Go-Live.

## B.3 Service decomposition (build assignment)

Ten microservices behind a Kong/Spring Cloud Gateway (§3.3). Suggested repo/ownership split:

| Service | Owns | Primary schema | First sprint |
|---|---|---|---|
| Lease Master | Lease entity, leaseholder, admin hierarchy, milestones, expiry alerts | `lease_master` | S1 |
| Spatial Data | Geometry ingest, versioning, rollback, CRS transform, metadata & quality | `spatial` | S1→S2 |
| Document | Upload/preview/download, versions, categories, approval workflow | `documents` (+ MinIO) | S2 |
| Operations | Production, dispatch, stockpile, machinery, workforce, bulk upload, validation | `operations` | S3 |
| Revenue/Royalty | Rate master, computation, demand, payments, levies, DMF/NMET, penalties, outstanding | `revenue` | S3 |
| Dashboard/MIS | Aggregations, report templates, scheduled reports, exports | read replicas | S4 |
| Notification | SMS / WhatsApp / email dispatch, reminders, escalations | `governance` | S3 |
| Integration | Payment, gateways, departmental APIs, imagery feeds | — | S4 |
| Admin/Audit | Users, roles, permissions, append-only hash-chained audit, API transaction log | `governance` | S1 |
| AI/ML Inference | Anomaly scoring, forecasts, risk scores; MLflow-versioned models | `operations` (read) | S4 |

**Sequencing rule:** Lease Master + Admin/Audit + Spatial Data are the foundation — nothing downstream
is demonstrable until the lease entity and RBAC exist. That is why they are Sprint 1 and why Sprint 1
slipping is the one slip that cannot be absorbed.

## B.4 Data model — six schemas (§3.5)

`lease_master` · `spatial` · `operations` · `revenue` · `documents` · `governance`

Non-negotiable properties, all of them RFP-derived and all of them cheap now / expensive later:

- Every FK enforces referential integrity **to the lease master**.
- Time-variant tables **partitioned by period** — sized for 10 M spatial features and multi-year history.
- Every mutable table carries `created_by` / `updated_by` / timestamps feeding the audit pipeline.
- `audit_log` is **append-only and hash-chained**, before/after values, IP, timestamp, ≥5-year retention.
- Historical operational/financial records are **never overwritten** — non-destructive by design.
- All geometry in PostGIS **with Z-value support**, GiST indexes, CRS metadata, quality indicators, full
  version lineage and rollback. Z-values are what keep the CesiumJS 3D path open without re-modelling.

## B.5 Environments (§5.1)

| Env | Ready by | Purpose |
|---|---|---|
| Development | T+4 | Feature dev, unit tests, code review gates |
| QA / SIT | T+4 | Integration, regression, automated suites |
| UAT / Staging | T+30 | Departmental UAT, security testing, load testing (production-like) |
| Production | T+60 | Live HA topology, cutover-ready |
| DR | T+60 | Warm standby, different seismic zone |

**Constraints:** non-production data must not be hosted outside the production VPC, and **all dev and
staging environments remain within India** (Serial 199, 204). Non-production data is masked.

**CI/CD (§5.2):** commit → SonarQube gate → OWASP Dependency-Check + Trivy → unit tests with coverage
threshold → build & containerise → deploy to QA with automated API/regression suites → manual approval
gate → rolling production deploy with automatic rollback on health-check failure. Terraform + Ansible
for infrastructure; signed, version-tagged artifacts; Argo CD GitOps.

## B.6 Quality gates (§12.3) — a build that fails these does not promote

| Dimension | Tooling | Gate |
|---|---|---|
| Unit / code quality | JUnit 5, Jest, SonarQube | ≥80% service coverage; zero blocker/critical smells |
| API & regression | REST Assured, Postman/Newman in CI | 100% pass per release |
| Performance & load | JMeter / Gatling | ≤2 s basic map, ≤5 s complex map at target concurrency; 100 hits/sec sustained |
| Security | OWASP ZAP, Dependency-Check, Trivy + CERT-In VAPT | Zero open high/critical at Go-Live |
| GIS-specific | Topology validation, CRS transformation accuracy | 100% valid geometries; sub-metre tolerance vs control points |
| UAT | Departmental scenario scripts, OSS ALM tracker | §12.2 gates certified |

**Load testing starts T+50, not at the end.** The bid commits to continuous load testing from T+50 with
40% capacity headroom and autoscaling validated in staging. A load-test shortfall discovered at T+115 is
unrecoverable inside the buffer.

**Concurrency target — read this carefully.** Section 8.1 says 100 hits/sec for the Go-Live
demonstration, but §1.1 records the Pre-Bid clarification (Serial 125, 101) that the system shall be
tested for the **full Annexure IX load: 1,000 concurrent users, 2,500 peak**, with 500 concurrent GIS
users as a subset (Serial 233). Size, tune and test to 1,000/2,500 — treat 100 hits/sec as the
demonstration floor, not the engineering target.

## B.7 Go-Live checklist (§2.3.14) — 12 items, all mandatory

(a) UAT & compliance certificates · (b) training completion letter · (c) jointly prepared Go-Live
checklist · (d) full software documentation · (e) user manual + Line-Department helpdesk catalogue ·
(f)–(g) 100 hits/sec third-party load demonstration on production infra, at our cost, expressly not
limited to logged-in users · (h) all security findings remediated and re-verified · (i)–(j) all
departmental + SMS + WhatsApp + payment + GIS/imagery integrations certified · (k) Excel/PDF report
downloads demonstrated across modules · (l) minimum 30 days hypercare with augmented staffing.

Track these as a formal dossier from T+90 onward — each item needs a named owner and a document, and
several (certificates, letters) depend on Department action, so they must be requested early.

## B.8 Team (§11.1) — 16 dev roles, no consolidation permitted

PM (1) · GIS Solution Architect (1) · GIS Developer (2) · Backend Developer (2) · Frontend Developer (2)
· DBA (1) · Cloud & DevOps Engineer (1) · AI/ML Engineer (1) · Integration Specialist (1) · QA & Testing
Engineer (2) · GIS Data Specialist (1) · Technical Documentation Specialist (1)

**Deployment model** (Serial 131–137): PM onsite as required by the Department, under Department/TGTS
supervision; the 16-person development team operates from the SI office; others onsite on a need basis.
**Role consolidation using higher-skilled profiles is not acceptable** — each role needs a dedicated
resource meeting the prescribed qualification. Named backups per role; replacements of equal or higher
profile require Department approval.

---

# TRACK C — O&M (32 months)

**Team (§11.2, 6 roles):** Technical Support Lead (onsite/offsite as required) · GIS Support Engineer ·
Application Support Engineer · DBA · Cloud Support Engineer · Helpdesk Support Executive.

**Helpdesk:** ITSM ticketing (GLPI/Zammad) via phone, email, web portal. Telangana Government working
days, **10:00–19:00, English and Telugu**. Severity-based routing, knowledge base, Line-Department
catalogue.

**SLA (§10.2):**

| Severity | Response | Resolution |
|---|---|---|
| Critical | ≤30 min | ≤4 h |
| High | ≤1 h | ≤6 h |
| Medium | ≤2 h | ≤12 h |
| Low | ≤3 h | ≤24 h |

Uptime ≥99%/month for application, GIS services, API and database (HA engineered for ≥99.5%), excluding
approved scheduled maintenance capped at 4 h/month with advance intimation. Daily incremental / weekly
full backups; RTO ≤4 h, RPO ≤15 min; quarterly restoration drills. Annexure X penalty matrix accepted,
capped at 10% of quarterly payable. Security audit findings carry **0.10%/week** delay penalty exposure.

**Recurring obligations:** quarterly VAPT, security audit on every major release, DR drills, certificate
and key rotation, monthly operational reports, quarterly invoices with milestone-period reports,
quarterly capacity reviews.

**Exit management (§10.5):** activated in the final six months. Handover = source code + build scripts,
IaC, full DB extracts and GIS data in open formats (SQL, GeoJSON/Shapefile), all repository documents,
configuration inventories, credentials, escrow release, updated documentation, shadow-support period,
then certified deletion from our environments.

---

## 4. Governance

| Forum | Cadence | Participants | Output |
|---|---|---|---|
| Daily stand-up | Daily, 15 min | SI delivery team, tech leads | Blockers log, day plan |
| Weekly progress review | Weekly | PM, Dept. Nodal Officer, module leads | Progress report, RAID update |
| Sprint demo | End of each sprint | Dept. domain users, SI team | Demo record, feedback log |
| PMU Working Group | Weekly/fortnightly | Dept. PMU, TGTS, SI PM, leads | Decisions register, action tracker |
| Steering Committee | Monthly | DMG/TGTS leadership, Delivery Head, PM | Milestones, risks, change approvals |
| UAT coordination call | Daily during UAT | Dept. UAT nominees, QA Lead | Defect status vs 100% closure |
| Incident bridge | On Sev-1/Sev-2 | O&M team, Dept. Nodal Officer | Incident report, RCA |
| O&M service review | Monthly (O&M) | TGTS/DMG, Technical Support Lead | SLA report, incidents, CRs |
| Quarterly business review | Quarterly | Steering Committee, SI leadership | Service credits, improvement plan |

**Escalation:** PM → Delivery Head → SI Director; Department side: Nodal Officer → PMU → Steering
Committee. **Anything unresolved at one level for two working days escalates automatically.**

Single shared project repository holds all minutes, decisions, RAID log, deliverables and sign-offs,
Department-accessible throughout and handed over intact at exit.

---

## 5. Risk register

| Risk | I | L | Mitigation | Trigger to watch |
|---|---|---|---|---|
| Legacy spatial data quality (gaps, datum inconsistencies, topology errors) | H | M | GIS Data Specialist stream from T+15; automated topology validation; district-batch Department sign-off | >10% geometry rejection in any district batch |
| Compressed 90-day development window | H | M | Pre-configured GIS baseline; parallel data & integration streams; T+70/T+88 internal buffers; §2.3.15 incremental prioritisation | Any sprint closing <90% of committed scope |
| Dependency on external integration endpoints | M | M | Early endpoint identification in SRS; stub-based development; certification window T+70→T+88 | Endpoint not identified by SRS sign-off |
| UAT/approval cycle delays | M | M | Sprint demos as progressive UAT; approval timelines gate payments per RFP; joint approval calendar | Any approval >5 working days late |
| Security audit findings late in cycle | H | L | SAST/DAST from Sprint 1; interim VAPT at Beta; CERT-In audit with two remediation cycles | Any high/critical finding after T+100 |
| Load-test shortfall at Go-Live | H | L | Performance budgets per service; continuous load testing from T+50; 40% headroom; autoscaling validated in staging | p95 map load >1.5 s in staging at T+60 |
| Key personnel attrition | M | L | Named backups per role; documentation-first culture; Department-approved equal/higher replacements | Any of the 16 roles vacant >5 working days |
| Scope drift | M | M | Formal CR framework (§2.3.13b) — in-scope changes at no cost, out-of-scope to Project Awarding Committee | >2 CRs open beyond one sprint |
| **Department-side infra provisioning slips** | **H** | **M** | Infra is the Department's obligation (Serial 70/82/86/88/189); sizing supplied at SRS; escalate at T+5 if not configured | Cloud landing zone not ready at T+5 |

The last row is not in the bid's register but belongs there. The entire T+120 schedule assumes cloud and
hardware are configured by **T+5** by the Department. That is the only dependency that can consume the
whole internal buffer before we have written a line of production code. Raise it at kick-off, log it as
a formal dependency, and escalate the moment it is at risk.

---

## 6. Scope boundaries — what we are explicitly NOT doing

Worth keeping visible; these are where scope creep will try to enter.

- **Vehicle-wise GPS/IoT real-time tracking** — out of scope. Dispatch recording is permit-level only;
  GPS tracking sits in a separate departmental system we may integrate with (Serial 57–59, 116).
- **Treasury/eTreasury integration and online payment collection through the platform** — not required
  (Serial 118).
- **3D GIS module** — architecture must be 3D-*ready*; no 3D module in current scope (Serial 20, 224).
- **Georeferencing and vector digitisation of scanned mine plans** — not required (Serial 41).
  Digitisation of non-digital records is the Department's or a separate agency's (Serial 6, 36).
- **Cloud/hardware infrastructure cost** — Department-provisioned; not in our quote.
- **CERT-In audit cost** — Department-borne; we own remediation only (Serial 123, 192, 195).
- **Satellite imagery, SMS/WhatsApp, payment gateway subscriptions** — Department-provided with
  transactional costs borne by them; we build the APIs and wrappers (Serial 8, 10, 19, 108, 112, 117, 211).
- **WAF and SSL certificates** — provided through Department/cloud infrastructure (Serial 205).

---

## 7. Immediate next actions

| # | Action | Owner | By |
|---|---|---|---|
| 1 | Stand up prototype scaffold (PostGIS + GeoServer + OpenLayers + React, containerised) | GIS Solution Architect | Week 1 |
| 2 | Build synthetic Telangana lease dataset with planted anomalies and overlap cases | GIS Data Specialist | Week 1 |
| 3 | Close §16.4 items 1, 2, 6 (30 marks, fully in our control) | HR / Compliance | Week 2 |
| 4 | Resolve evidence position on §16.4 items 4 and 5 (30 marks, DPIIT-dependent) | Finance / BD | Week 1 — **blocking** |
| 5 | Complete Form P7 with named personnel for all 22 roles, no consolidation | PM | Week 2 |
| 6 | Two timed dry runs with the actual presenter team; verify offline fallback | PM | Week 4 |
| 7 | Draft the T+5 infrastructure dependency letter for kick-off | Cloud & DevOps Engineer | On award |

---

### Assumptions made in writing this plan

1. Award has not yet been announced; the TEC demonstration is still ahead. If the demo has already
   happened, Track A collapses to the §16.4 closure items and Track B becomes the live plan.
2. `T` is the work order date and is currently unknown — all Track B dates are relative.
3. `/Users/apple/gis` is intended as the working repository for the prototype (Track A) and,
   subsequently, the delivery codebase.
