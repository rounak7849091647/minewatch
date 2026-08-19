# Open-Source AI/ML Delivery Plan — DMG Telangana Web-GIS

**Project:** Web-based GIS-enabled Mine Monitoring Platform & DSS (TGTS/HWP3/DMG-GIS/2026)
**Supersedes:** `AI_ML_STACK.md` (kept as the tool reference; this document is the executable plan)
**Companion to:** `PROJECT_PLAN.md` (Tracks A/B/C, dates, sprints, gates)
**Source of truth:** `Technical_Bid_DMG_GIS_FINAL.pdf`
**Plan date:** 06 Aug 2026

---

## 0. Why this document exists

`AI_ML_STACK.md` is a good tool survey. It is not a plan, and it contains one
structural concession that should not be accepted:

> "Add TorchGeo/Prithvi and Qwen 3 via vLLM **only if** GPU nodes make it into
> the SRS-phase sizing."

That sentence trades away committed capability against a hardware decision made
by someone else. Module 1 promises change detection for unauthorised mining;
§6.3 promises four AI/ML use cases. If GPU is refused at T+30, the plan above
loses automated change detection and natural-language MIS query outright.

This plan removes that dependency. **Every committed capability gets a CPU-only
implementation that fully satisfies the contractual wording.** GPU becomes an
upgrade tier that improves precision and latency — never a precondition for
delivering scope.

Three additions beyond that:

1. **A licence gate with a named owner**, because "open source" is asserted at
   every layer of §3.2 and is checkable by a TEC member with a browser.
2. **Acceptance criteria per capability**, because UAT requires 100% defect
   closure (Serial 100) and "the model seems fine" is not a testable statement.
3. **Track A work**, because the demonstration is live now and the AI/ML story
   is currently one API endpoint.

---

## 1. The parity principle

Every AI/ML capability is built at two tiers. Tier 0 ships regardless. Tier 1
ships if GPU capacity is provisioned.

| | Tier 0 — CPU baseline | Tier 1 — GPU upgrade |
|---|---|---|
| **Commitment** | Contractually sufficient on its own | Discretionary improvement |
| **Hardware** | Existing §3.4.1 sizing, unchanged | 2 prod + 1 non-prod GPU nodes |
| **Decision point** | None — build it | SRS phase, closes **T+30** |
| **If refused** | Nothing is lost | Tier 0 remains in production |

**Build rule:** Tier 0 is built first, in every case, and is never removed when
Tier 1 lands. Tier 1 is deployed behind the same service interface, so the
fallback is a config flag, not a rebuild. This also gives O&M a live degradation
path if a GPU node fails mid-contract — the capability degrades in accuracy, it
does not disappear, and that is what the ≥99% uptime SLA actually requires.

---

## 2. Commitment → component matrix

Every AI/ML-touching commitment in the bid, with what delivers it. Licences are
OSI-approved throughout; the "Licence" column is the answer given if challenged.

### 2.1 The four §6.3 use cases — no foundation model, by design

| # | Commitment | Tier 0 (CPU) | Tier 1 | Licence |
|---|---|---|---|---|
| 1 | Production anomaly detection with **explanation of deviation vs history and capacity** | `statsmodels` STL + robust MAD z-score + `scikit-learn` IsolationForest ensemble; `SHAP` for per-flag attribution | — (no benefit) | BSD-3 / MIT |
| 2 | Revenue forecasting | `LightGBM` on lag/calendar features, `StatsForecast` classical baseline for comparison | — | MIT / Apache 2.0 |
| 3 | Compliance risk scoring | `scikit-learn` gradient boosting + `SHAP` per-decision explanation | — | BSD-3 / MIT |
| 4 | Unauthorised mining risk | Weighted fusion: PostGIS spatial conflict signal × operational anomaly × change-detection area (§2.4) | Same fusion, better change-detection input | — |

These train in minutes on this data volume and run on CPU. **Do not substitute
an LLM.** Every automated flag is human-reviewed before enforcement (§6.3), and
"the system recommends, officers decide" only holds if the recommendation
carries a reason an officer can read aloud in a hearing. `SHAP` is what turns
"score 0.87" into "3.4× this lease's own 12-month median, 380% of approved
monthly capacity" — which is the sentence the bid already promised.

**Retain the deterministic path.** The prototype's SQL anomaly detection
(`api/main.py:456`) stays in production as the reference implementation. The ML
ensemble runs alongside it and must agree on the planted cases; divergence is a
defect, not a model improvement.

### 2.2 Document intelligence — Module 2

Lease deeds, mine plans, DGPS reports, environmental clearances, statutory
certificates, inspection reports, legal files. Many scanned. Many in Telugu.

| Need | Tier 0 (CPU) | Tier 1 | Licence |
|---|---|---|---|
| OCR — English + Telugu | **PaddleOCR** (CPU inference, batch) | Same model, GPU batch — throughput only | Apache 2.0 |
| OCR fallback | **Tesseract 5** + `tel.traineddata` | — | Apache 2.0 |
| Layout / table extraction | **Docling** | — | MIT |
| Indic-tuned recognition | **AI4Bharat / Bhashini** artefacts (verify per model) | — | MIT (per-model check) |

OCR is a **batch, offline workload** — documents are ingested and indexed, not
transcribed at interactive latency. That is why CPU is genuinely sufficient here
rather than a compromise. Size it as a queue with a throughput target, not a
response-time target.

> **Correction to `AI_ML_STACK.md` §2.1 on Surya / Marker.** GPL-3.0 *is*
> OSI-approved and sits inside §3.2's stated "Apache/MIT/BSD/GPL" family, so the
> licence family is not the problem. The real issues are (a) the vendor's
> commercial-licence requirement above a revenue/funding threshold, and (b)
> GPL-3.0 copyleft reaching the service that links it. Both are avoidable —
> PaddleOCR + Docling cover the same ground under Apache/MIT. Skip them.

**This is the highest-value item in the whole AI/ML scope.** The bid promises
tagging, metadata search and full-text search across the document repository.
Without OCR, scanned documents are opaque blobs and that promise is half met.
It is the gap most likely to surface in UAT, where 100% defect closure applies.

### 2.3 Semantic search — Module 2 + helpdesk KB

| Need | Tier 0 (CPU) | Tier 1 | Licence |
|---|---|---|---|
| Vector storage | **pgvector** in the existing PostgreSQL 16 | — | PostgreSQL |
| Embeddings (multilingual) | **BGE-M3** via ONNX Runtime, batch-indexed | Same, GPU batch | MIT |
| Alternative | **multilingual-e5-large** | — | MIT |
| Indic-specific | **MuRIL** | — | Apache 2.0 |
| Reranking | **bge-reranker-v2-m3** (CPU, top-50 only) | GPU | Apache 2.0 |

`pgvector` over a separate vector DB: same database, same backup regime, same HA
topology, same DR drill, and it joins directly against `lease_master.lease` so a
semantic hit carries its lease context for free. **No new operational surface to
size for the Department** — which matters, because infrastructure is
Department-provisioned and every new component is a new request.

Embedding at index time is batch. Query-time embedding is one short text on CPU
(single-digit ms with ONNX Runtime). Reranking is capped at the top 50. The
interactive path never needs GPU.

### 2.4 Change detection — Module 1, the capability most at risk

The bid delivers temporal comparison as a **visual** swipe tool. Automating it
is where the platform earns the "decision support" in its name. This is the
capability `AI_ML_STACK.md` was prepared to drop.

**Tier 0 — spectral index differencing. No model. CPU. Fully explainable.**

```
Sentinel-2 L2A scenes (free, ESA, government-acceptable)
  → clip to lease boundary + 500 m buffer  (rasterio / rioxarray, PostGIS geom)
  → per-date NDVI, NDBI, BSI  (numpy — arithmetic on bands, nothing learned)
  → bi-temporal difference, Otsu or fixed threshold → change mask
  → vectorise mask (rasterio.features.shapes) → PostGIS polygons
  → ST_Difference against spatial.lease_boundary (is_current)
  → area of change OUTSIDE the approved boundary, in hectares
  → risk score → same watchlist as the operational anomalies
```

Licences: `rasterio` BSD-3, `rioxarray` Apache 2.0, `GDAL` MIT, `numpy` BSD-3,
`scikit-image` BSD-3, PostGIS GPL-2.0.

This is a **defensible** implementation for an enforcement context precisely
because there is no model in it. "Vegetation index dropped below threshold X
over Y hectares outside the sanctioned boundary between date A and date B" is a
statement an officer can put in a notice. A segmentation model's output is not.

**Tier 1 — learned segmentation, for precision.** `TorchGeo` (MIT) +
**Prithvi-EO** (Apache 2.0, IBM/NASA) or `segmentation-models-pytorch` (MIT)
backbones; **SAM 2** (Apache 2.0) for promptable refinement of operator-drawn
areas. Reduces false positives from seasonal vegetation change and cloud
shadow — a real improvement, and a genuine differentiator to demonstrate. But
Tier 0 already discharges the commitment.

> **Do not use Ultralytics YOLO.** AGPL-3.0, requiring a commercial licence for
> anything not open-sourced. It breaks the "no licence fees" claim in §3.2 if
> used unlicensed. If detection (not segmentation) is ever needed, use
> `mmdetection` or `detectron2` (both Apache 2.0), or RT-DETR via
> `transformers` (Apache 2.0). Nothing is lost.

### 2.5 Bilingual — English / Telugu

| Need | Tier 0 (CPU) | Tier 1 | Licence |
|---|---|---|---|
| Translation EN ↔ te | **IndicTrans2 distilled (200M)** via CTranslate2 | IndicTrans2 1B on GPU | MIT |
| Speech-to-text | **faster-whisper** small/medium, batch | large-v3 on GPU | MIT |
| TTS for training material | **AI4Bharat IndicTTS** (verify per artefact) | — | per-model |

UI labels, helpdesk macros and training materials are **translated once at build
time and reviewed by a human**, not machine-translated live. That is both better
Telugu and zero runtime cost. Subtitling the committed Telugu training videos is
a batch job run once. None of this needs GPU.

### 2.6 Natural-language MIS query — the only genuine LLM use

Legitimate uses: NL query over MIS ("leases in Karimnagar with royalty
outstanding over 6 months"), narrative summaries on scheduled reports, helpdesk
KB retrieval.

| | Tier 0 (CPU) | Tier 1 (GPU) |
|---|---|---|
| **Serving** | `llama.cpp` server, GGUF Q4_K_M | **vLLM**, OpenAI-compatible API |
| **Model** | **Qwen3-4B** (Apache 2.0) | **Qwen3-14B / 32B** or **Mistral Small 3.x** (Apache 2.0) |
| **Throughput** | ~10–15 tok/s, adequate for a non-realtime query box | Interactive |
| **Below that** | Guided query builder — dropdown-composed filters, zero model. Already how the prototype dashboard filters work. | — |

Licences: `vLLM` Apache 2.0, `llama.cpp` MIT, `Ollama` MIT (dev laptops only).

**Model choice is a licensing decision, not a benchmark decision.**

| Model | Licence | Verdict |
|---|---|---|
| Qwen 3 (1.7B / 4B / 14B / 32B) | Apache 2.0 | ✅ Use. Genuinely permissive, strong multilingual |
| Mistral Small 3.x | Apache 2.0 | ✅ Use |
| Llama 3.3 / 4 | Llama Community Licence | ❌ Not OSI-approved. Contradicts §3.2 |
| Gemma 3 | Gemma Terms of Use | ❌ Custom licence with use restrictions |

§3.2 claims "recognized open-source licenses (Apache/MIT/BSD/GPL)" at every
layer. Llama and Gemma do not qualify, and this is a five-second check for
anyone who wants to find it.

**Hard guardrail — write this into the SRS, not just the code.** The LLM must
never compute a royalty figure, a production total, or an outstanding balance.
Those come from the royalty engine, deterministically, auditably. The LLM
translates a question into a **parameterised query against a whitelisted view
set** and narrates a result it was handed. It performs no arithmetic on
regulated financial data. Enforce structurally: constrained decoding to a query
grammar, read-only DB role, no free-form SQL execution path.

### 2.7 Infrastructure components — one substitution to consider

| Bid component | Licence | Note |
|---|---|---|
| PostgreSQL 16 / PostGIS | PostgreSQL / GPL-2.0 | ✅ |
| GeoServer | GPL-2.0 | ✅ Within §3.2's stated family |
| OpenLayers | BSD-2 | ✅ |
| Keycloak | Apache 2.0 | ✅ |
| Apache Superset | Apache 2.0 | ✅ |
| OpenSearch | Apache 2.0 | ✅ |
| Kong Gateway (OSS) | Apache 2.0 | ✅ |
| MLflow | Apache 2.0 | ✅ |
| Harbor | Apache 2.0 | ✅ |
| **MinIO** | **AGPL-3.0** | ⚠️ See below |
| GLPI / Zammad (ITSM) | GPL / AGPL | ✅ |

> ⚠️ **MinIO warrants a decision.** AGPL-3.0 is OSI-approved, so the §3.2 claim
> survives. Two operational concerns: AGPL network-copyleft obligations attach
> to a service made available over a network, and MinIO's community build has
> been progressively narrowed relative to its commercial edition. For a 32-month
> O&M contract with an exit-management clause, that is a supplier-risk question
> worth answering at SRS rather than at exit. Apache-2.0 alternatives that keep
> the S3 API surface: **SeaweedFS**, **Apache Ozone**; **Ceph RGW** (LGPL) if
> the Department already runs Ceph. Changing this is a one-line change in the
> document service if the S3 client is used through an interface. Decide by
> SRS; do not discover it in month 20.

---

## 3. The licence gate

§3.2 makes an absolute claim about every layer. It is verifiable by anyone with
a browser, and a finding here is a credibility problem, not a technical one.

**Model Licence Register** — one row per model artefact, in the same compliance
pack as Form T4:

| Field | Example |
|---|---|
| Model name | `BAAI/bge-m3` |
| Source | Hugging Face |
| Revision SHA | `5617a9f...` (pinned, not `main`) |
| Licence | MIT |
| Weights licence ≠ repo licence? | No |
| Commercial-use verdict | Permitted |
| Verified by / date | `<name>` / `<date>` |

**Rules:**

- **Weights carry their own terms, frequently more restrictive than the repo.**
  Verify the weights, not the GitHub badge.
- Anything CC-BY-NC, or carrying a custom acceptable-use policy, is
  **disqualifying** for a government production deployment.
- **No artefact enters the registry without a register row.** Enforce in CI —
  the deployment job fails on an unregistered model hash. This turns a policy
  into a build gate.
- Re-verify at every major release and at the quarterly security review.

**Owner:** AI/ML Engineer, countersigned by Compliance.
**First submission:** with the SRS pack, T+30.
**Cost of getting this wrong:** a CERT-In audit finding, or a licence challenge
at exit management when source and artefacts are handed over.

---

## 4. The offline contract

Production must run with the internet unplugged. Serial 199/204 requires India
residency; the cluster must never reach `huggingface.co` at runtime.

**Treat model weights as versioned build artefacts, identical to container images.**

| Control | Implementation | Gate |
|---|---|---|
| Weights mirrored | Pulled at build time → object store, pinned by revision SHA | CI |
| No runtime egress | `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`; NetworkPolicy denies egress from the inference namespace | Deploy |
| Artefact scanning | Trivy over model artefacts as for any image | CI |
| **safetensors only** | Reject `.bin` / pickle. Pickle deserialisation is arbitrary code execution | CI — hard fail |
| Version pinned to release | Model SHA in the release tag, so rollback restores the model too | Release |
| Reproducible | Same input + same model SHA → same output, recorded in MLflow | Nightly |

The pickle point is not theoretical — it will come up in the CERT-In audit, and
"we only load safetensors, enforced in CI" is a one-sentence answer that closes
it. Build the check now, not after the finding.

**Air-gap rehearsal:** before Beta Go-Live, bring the full stack up in staging
with egress denied at the NetworkPolicy level and run the UAT scenario suite.
Anything that reaches out fails there instead of in production.

---

## 5. TRACK A — pre-award, live now

The demonstration is 35 of 100 marks and is the only thing that matters this
month. AI/ML is currently one SQL endpoint and one sentence in the run sheet.

### 5.1 P0 defects found in review — fix before any rehearsal

| # | Defect | Impact | Fix |
|---|---|---|---|
| 1 | `data/generate_seed.py:553` — `OUT.write_text(...)` has no `encoding=` | On Windows the em-dash at seed line 5491 is written as cp1252 `0x97`. PostgreSQL (UTF8) aborts the file: `invalid byte sequence for encoding "UTF8"`. **Empty database, dead demo.** The README instructs regeneration. | `OUT.write_text("\n".join(out) + "\n", encoding="utf-8")` |
| 2 | Map consumes **zero** GeoServer layers — `MapView.jsx` uses OSM + XYZ + FastAPI GeoJSON only | §15.3 requires the demonstration on the delivery stack. "GeoServer is running, here's GetCapabilities in a tab" is a weak answer to "is this map served through GeoServer?" | Publish the reference layers as WMS and consume them via `ol/source/TileWMS`. They are static — ideal candidate. Makes GeoServer load-bearing. |
| 3 | Offline fallback not built; both basemaps external (OSM + ArcGIS World Imagery) | Venue Wi-Fi failure costs ~20 marks | Pre-seed GeoWebCache, or ship an MBTiles basemap + `ol-mbtiles`. **Rehearse with the network physically off.** |
| 4 | `spatial.v_lease_overlap` — `ST_Area(ST_Intersection(a,b)::geography)` | Edge-touching polygons yield LineString / GeometryCollection; `ST_Area` on a geography GeometryCollection errors → the view throws → conflict detection, `mis_summary` **and** risk watchlist all 500 simultaneously. Today's 6 planted overlaps are true area overlaps so it holds — any re-seed or boundary edit can break it. | Wrap: `ST_CollectionExtract(ST_Intersection(a.geom,b.geom), 3)` before area/output |
| 5 | `web/Dockerfile` copies only `package.json`, runs `npm install`; no `.dockerignore` | README tells you to `npm install` locally; the subsequent `COPY . .` drags host `node_modules` (Windows binaries) into `node:20-alpine`. Build failure, or a bundle that differs from the rehearsed one. | Add `.dockerignore` (`node_modules`, `dist`); `COPY package*.json ./` + `npm ci` |
| 6 | `geoserver/init-geoserver.sh` — `req()` ends `\|\| true` under `set -e` | Every REST call always "succeeds". A 500 on datastore creation looks identical to success. | Assert `201`/`409`, exit non-zero otherwise |

### 5.2 AI/ML additions to the prototype — ranked by marks per hour

Only #1 and #2 are worth doing before the TEC session. #3 if there is time.

1. **SHAP-style attribution on the existing anomaly table** *(≈4 h, CPU, no new
   infrastructure).* The endpoint already returns median, deviation multiple and
   capacity utilisation. Render them as a one-line plain-English explanation per
   flagged lease. This is §6.3's promise made visible, and it is the line that
   lands in the room: *"the system recommends, officers decide — and here is the
   reason it recommended."*

2. **A change-detection panel showing the Tier 0 pipeline on one lease**
   *(≈1 day).* Pre-compute offline against two Sentinel-2 dates over one
   synthetic lease; ship the resulting change polygon as a static GeoJSON layer
   next to the swipe tool. Converts "we will do change detection" into "here it
   is, and here is the hectare figure outside the sanctioned boundary." Do not
   attempt live imagery processing during the demonstration.

3. **PaddleOCR over one scanned Telugu document** *(≈half day).* The document
   panel currently shows metadata only. Extracted searchable text on one
   document evidences the Module 2 full-text search commitment.

**Do not** stand up vLLM, a vector database, or a live model service for the
demo. It adds failure modes on a 30-minute clock and earns no marks — §15.2's
run sheet has no AI/ML slot. The AI/ML story is told in the architecture segment
and evidenced by the anomaly table.

### 5.3 The sentence to have ready

> "Everything you have seen runs on CPU on the sizing already submitted. The GPU
> nodes in our SRS-phase proposal buy automated satellite change detection and
> natural-language query on top of that — they don't gate anything we've
> committed to."

That answer is only true if this plan is followed. It is worth more than a slide.

---

## 6. TRACK B — delivery, T → T+120

Slotted into the existing sprint plan (`PROJECT_PLAN.md` §B.2). AI/ML is
scheduled in Sprint 4, which is **too late for anything with a data dependency**
— so the ingestion and labelling work starts in Sprint 1.

| Window | AI/ML workstream | Exit gate |
|---|---|---|
| **T → T+30** (Sprint 0 / SRS) | Model Licence Register v1. Two-tier sizing submitted (§7). AI/ML §3.2 clauses written into the SRS incl. the §2.6 LLM guardrail. Offline/artefact CI controls specified. Data availability assessed for each of the four §6.3 use cases. | **Signed SRS carries the AI/ML annexe and both sizing options. This gate closes at T+30 and does not reopen.** |
| **T+30 → T+45** (S1) | Document ingestion pipeline + OCR queue (PaddleOCR CPU). `pgvector` extension enabled, embedding schema defined. Sentinel-2 acquisition and tiling job — imagery is Department-provided (Serial 8/10/117), so **raise the request at kick-off**. | OCR round-trips one real scanned Telugu document end to end |
| **T+45 → T+60** (S2) | BGE-M3 batch indexing over the ingested corpus; semantic + full-text search live in the document module. Tier 0 change-detection pipeline built and running as a scheduled job. | Semantic search returns lease-contextualised hits; change polygons land in PostGIS |
| **T+60 → T+72** (S3) | Anomaly ensemble (STL + IsolationForest) trained on onboarded production data; SHAP attribution wired to the API contract. Deterministic SQL detector retained as reference; **agreement test on planted cases is a CI gate.** Revenue forecast baseline. | Ensemble and reference detector agree on the reference set |
| **T+72 → T+84** (S4) | Risk fusion across spatial + operational + change-detection signals, weights configurable by the Department. Compliance risk scoring + SHAP. MLflow registry, BentoML packaging, MinIO/S3 artefact flow, KServe or plain Deployments. **Tier 1 built here if GPU landed at T+30.** | All four §6.3 use cases demonstrable with explanations |
| **T+84 → T+90** (Hardening) | **Air-gap rehearsal** — full stack, egress denied, UAT suite. Model artefact scanning in CI. Register re-verified. Inference load-tested inside the 1,000/2,500-user envelope. | Zero egress attempts; performance budgets met |
| **T+90 → T+115** (UAT) | Officer-facing explanation review — do the flags read as defensible? Threshold tuning **with the Department**, recorded as configuration, not code. | 100% UAT defect closure (Serial 100) |
| **T+115 → T+120** | Model versions pinned to the release tag. Rollback tested including model rollback. | Go-Live checklist item (h) |

**Split the inference service into two Deployments** — CPU (tabular, embedding,
OCR) and GPU (LLM, vision) — behind one gateway route. The cheap path must never
queue behind GPU scheduling, and if GPU is absent the CPU deployment is the whole
service with no code change.

**Sequencing rule:** OCR and imagery ingestion are the long poles because they
depend on Department-supplied inputs. Start both in Sprint 1 even though the
models are Sprint 4 work. A model with no data at T+72 cannot be recovered inside
the buffer.

---

## 7. Hardware — how to ask, and what happens if refused

§3.4.1 lists no GPU. Infrastructure is Department-provisioned (Serials
70/82/86/88/189); sizing is the SI's responsibility. Final sizing is confirmed
jointly with TGTS **during the SRS phase, which closes at T+30**. Miss that
window and there is no contractual route to add GPU later.

**Submit both options in one document, at SRS, as a single decision for the
Department:**

| Option | Addition to §3.4.1 | Buys | If declined |
|---|---|---|---|
| **A — Baseline** | None | All committed §6.3 capability, OCR, semantic search, Tier 0 change detection | — |
| **B — Enhanced** | 2 × prod (8 vCPU, 32 GB, 1 × 24 GB GPU — L4/A10 class) + 1 × non-prod, same spec | Learned change detection (fewer false positives), interactive NL query, faster OCR/embedding backfill | **Option A ships. No committed scope is lost.** |

Two nodes in production, not one — a single GPU node is a single point of
failure against a ≥99% monthly uptime SLA.

**Frame it as an upgrade, not a dependency.** A sizing request that reads as
"the AI/ML scope needs this" invites a scope argument and a delay. One that
reads "here is the committed baseline, here is what an additional ₹X of capacity
would add" is a straightforward procurement decision — and it is also the honest
description, given §1 above.

**Escalate at T+25** if the sizing decision is not scheduled. This sits inside
the existing T+5 infrastructure-provisioning risk (`PROJECT_PLAN.md` §5) and
should be tracked on the same line.

---

## 8. Acceptance criteria

100% of UAT defects must be fixed within one week and retested before Go-Live
(Serial 100). That standard is unmeetable if "the AI is wrong" is admissible as
a defect. Each capability therefore gets a testable contract, agreed at SRS.

| Capability | Acceptance criterion |
|---|---|
| Anomaly detection | Every flag returns observed value, lease median, deviation multiple, % of approved monthly capacity, and a plain-language sentence. Ensemble agrees with the deterministic reference detector on 100% of the reference case set. No flag without an explanation — enforced by schema. |
| Revenue forecasting | MAPE reported against a naive-seasonal baseline on a held-out period. Beating the baseline is the criterion; a specific MAPE number is not, and must not be committed to. |
| Compliance risk scoring | Every score decomposes into named contributing factors with weights. No unattributed score is renderable. |
| Unauthorised mining risk | Every watchlist entry traces to its constituent signals with each signal's value. Weights are Department-configurable at runtime. |
| OCR | ≥95% character accuracy on a Department-agreed 50-document English sample; ≥85% on a 25-document Telugu sample. Sample selected **jointly** and frozen before testing. |
| Semantic search | Agreed query set returns the expected document in the top 5 for ≥90% of queries. |
| Change detection | Change polygons land in PostGIS with area outside the sanctioned boundary in hectares. **Recall over precision** — the criterion is "no missed change over X ha", with false positives reviewed by an officer. |
| NL query | Generated queries execute only against whitelisted views. Zero arithmetic performed by the model on financial figures — verified by test, not by prompt. |
| All models | Loadable offline from the registry, safetensors, licence-register row present, version pinned to release tag. |

**Write the sample selection into the SRS.** "≥95% OCR accuracy" against a
sample chosen after the fact by whoever is unhappy is an unbounded liability.
Frozen sample, agreed before testing, is a closed one.

---

## 9. TRACK C — O&M, 32 months

| Obligation | Cadence | Note |
|---|---|---|
| Model drift monitoring | Continuous | Alert on input-distribution shift, not just on error — labels arrive late or never |
| Anomaly threshold review | Quarterly, with the Department | Configuration change, not a release |
| Model retraining | Annual, or on drift alert | Full MLflow lineage; previous version stays deployable |
| Licence register re-verification | Quarterly, with the security review | Upstream licences do change |
| Model artefact VAPT | Quarterly, alongside the standard VAPT | safetensors check, registry access controls |
| Offline verification | Each DR drill | Confirms no runtime egress dependency has crept in |

**Exit management (§10.5):** model artefacts, training code, the licence
register, MLflow lineage and the frozen evaluation sets are all handover items.
A model the Department cannot retrain after exit is a lock-in the exit clause
does not permit. Say so explicitly in the handover inventory.

---

## 10. Risks specific to this plan

| Risk | I | L | Mitigation | Trigger |
|---|---|---|---|---|
| GPU declined at SRS | L | M | Tier 0 discharges all committed scope by design | Sizing decision not scheduled by T+25 |
| Department-supplied imagery arrives late | H | M | Imagery is Department-provided (Serial 8/10/117); request at kick-off, log as a dependency; Tier 0 pipeline built and tested against open Sentinel-2 in the interim | No imagery feed identified at SRS sign-off |
| Scanned document quality below OCR threshold | M | M | Frozen jointly-agreed sample; manual-correction workflow in the document module as the safety net | <85% on the first real batch |
| Model licence changes upstream | M | L | Pinned revision SHA + mirrored weights — an upstream relicence cannot reach production | Quarterly re-verification |
| An LLM answer is treated as authoritative on a financial figure | **H** | M | Structural: read-only role, whitelisted views, no arithmetic path. Not a prompt instruction. UI labels model output as advisory | Any UAT scenario asking the model to compute |
| AI/ML scheduled S4 but data-dependent | H | M | Ingestion + imagery start S1; models S4 | Ingestion not live by T+45 |
| MinIO AGPL / community-edition risk | M | M | Decide at SRS; S3 access behind an interface so substitution is a config change | — |

---

## 11. Decisions that belong to a human

Per `HANDOFF.md` §7 — flagged, not resolved.

1. **Do we propose Option B (GPU) at all?** It is additional Department capital
   expenditure for capability beyond the committed baseline. Commercial and
   relationship judgement, not a technical one.
2. **MinIO, or substitute at SRS?** AGPL network-copyleft and community-edition
   trajectory against a 32-month contract with exit obligations.
3. **Is automated change detection promised in UAT, or delivered as an
   enhancement?** Promising it raises the acceptance bar under Serial 100's
   100%-closure rule. The bid's own wording is a visual tool.
4. **Who owns the Model Licence Register?** Proposed: AI/ML Engineer,
   countersigned by Compliance. Needs a named person before it means anything.
5. **P0 items 2 and 3 in §5.1 cost roughly two engineer-days before the TEC
   session.** Prioritisation against the §16.4 evidence work is a PM call.

---

### Assumptions

1. Award is not yet announced; the TEC demonstration is still ahead.
2. `T` is the work order date, currently unknown; all Track B dates are relative.
3. The prototype's FastAPI deviation (`prototype/README.md`) does not extend to
   the delivery API layer, which remains Java 21 + Spring Boot 3.x per §3.2. The
   AI/ML inference service is Python in both.
4. Sentinel-2 is acceptable as the imagery source for Tier 0. If the Department
   supplies higher-resolution commercial imagery, the pipeline is unchanged; the
   thresholds are retuned.
