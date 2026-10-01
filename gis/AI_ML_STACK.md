# AI/ML Stack — Self-Hosted, No External APIs

**Project:** DMG Telangana Web-GIS Mine Monitoring Platform
**Constraint:** 100% open source, no proprietary or usage-based licensing (§3.2), no third-party
hosted inference APIs, all data resident in India (DPDP Act; Serial 199, 204)
**Companion to:** `PROJECT_PLAN.md`

---

## 0. Two clarifications before the tool list

**"No API" means no third-party hosted API.** A self-hosted model still exposes an HTTP endpoint —
vLLM serves an OpenAI-compatible API inside your own cluster. That is not a compliance problem, it is
the target architecture. It also means application code written against a standard client library keeps
working if the model behind it is swapped.

**Hugging Face is an external service.** Pulling weights at build time is fine. Depending on it at
runtime is not — the production cluster must never reach out to `huggingface.co`. Mirror every model
into MinIO (already in the stack) or a Harbor/Nexus registry, pin by revision SHA, and set
`HF_HUB_OFFLINE=1` in production. Treat model weights as versioned build artifacts, exactly like
container images.

---

## 1. Where you need a model — and where you emphatically don't

The bid commits to four AI/ML use cases (§6.3). **Three of them should not use a foundation model.**

| Use case | Right tool | Not this |
|---|---|---|
| Production anomaly detection | `statsmodels` STL decomposition + `scikit-learn` IsolationForest / robust z-scores, or `PyOD` | An LLM. It would be slower, less accurate, unexplainable, and impossible to defend in an enforcement proceeding |
| Revenue forecasting | `LightGBM` / `XGBoost` on lag features, or Nixtla `StatsForecast` for classical baselines | A time-series foundation model — the data volume doesn't justify it |
| Compliance risk scoring | `scikit-learn` gradient boosting + `SHAP` for per-decision explanation | Anything unexplainable. An officer must be able to see *why* a lease was flagged |
| Unauthorized mining risk | Rule fusion: PostGIS spatial conflict signals × operational anomaly scores, weighted | — |

These are all BSD/MIT/Apache, run on CPU, train in minutes on this data volume, and are already named
in the bid. **Do not replace them with an LLM to sound more advanced.** Every automated flag is
human-reviewed before enforcement action (§6.3) — a model an officer cannot interrogate is a liability,
and "the system recommends, officers decide" only holds if the recommendation has a reason attached.

`SHAP` (MIT) on the tabular models is the single highest-value addition here: it turns "anomaly score
0.87" into "production 3.4× the 12-month median, against approved capacity of X" — which is what the
bid already promises as "explanation of deviation vs history and capacity."

---

## 2. Where open-source models genuinely add capability

### 2.1 Document intelligence — the biggest real win

Module 2 requires ingesting lease deeds, mine plans, DGPS/topographic survey reports, environmental
clearances, statutory certificates, inspection reports, and legal files — many scanned, many in Telugu.

| Need | Tool | License | Notes |
|---|---|---|---|
| OCR (English + Telugu) | **PaddleOCR** | Apache 2.0 | Telugu supported; strongest general choice |
| OCR alternative | **Tesseract 5** + `tel.traineddata` | Apache 2.0 | CPU-friendly, mature, weaker on complex layouts |
| OCR alternative | **docTR** | Apache 2.0 | Clean PyTorch/TF, good for structured forms |
| Layout & table extraction | **Docling** (IBM) | MIT | PDF → structured Markdown/JSON, preserves tables |
| Indic-tuned OCR | **AI4Bharat / Bhashini** models | MIT (verify per model) | Purpose-built for Indian scripts; check each artefact |

> ⚠️ **Surya / Marker** are excellent OCR and PDF tools but are GPL-3.0 with commercial-license terms
> above a revenue/funding threshold. Verify the current terms against your entity before adopting —
> do not assume "on GitHub" means "usable here."

**Why this matters:** the bid promises tagging, metadata search, and full-text search across the
document repository. Without OCR, scanned documents are opaque blobs and that promise is only half met.
This is the gap most likely to surface during UAT.

### 2.2 Semantic search over documents

You already run PostgreSQL 16 and OpenSearch — you do not need a new vector database.

| Need | Tool | License |
|---|---|---|
| Vector storage | **pgvector** (PostgreSQL extension) or **OpenSearch k-NN** | PostgreSQL / Apache 2.0 |
| Embeddings (multilingual) | **BGE-M3** (BAAI) | MIT |
| Embeddings (alternative) | **multilingual-e5-large** | MIT |
| Indic-specific embeddings | **MuRIL** (Google) | Apache 2.0 |
| Reranking | **bge-reranker-v2-m3** | Apache 2.0 |
| Orchestration | **sentence-transformers** | Apache 2.0 |

`pgvector` is the pragmatic choice: same database, same backup regime, same HA topology, joins directly
against `lease_master` so a semantic hit carries its lease context for free. No new operational surface,
no new thing to size for the Department.

### 2.3 Satellite change detection — highest-value model use in the project

Module 1 promises temporal imagery comparison and swipe-based change detection for unauthorized mining.
The bid delivers this as a *visual* tool. Making it *automated* is where a vision model earns its place.

| Need | Tool | License |
|---|---|---|
| Geospatial ML framework | **TorchGeo** | MIT |
| Geospatial foundation model | **Prithvi-EO** (IBM/NASA) | Apache 2.0 |
| Segmentation backbones | **segmentation-models-pytorch** | MIT |
| Promptable segmentation | **SAM 2** (Meta) | Apache 2.0 |
| Raster I/O | **rasterio**, **rioxarray**, **GDAL** | BSD / Apache / MIT |

Pipeline: Sentinel-2 scenes (free, government-acceptable) → tile to lease boundaries → bi-temporal
change mask → intersect with `spatial.lease_boundary` in PostGIS → area of change *outside* the approved
boundary → risk score fed into the same watchlist as the operational anomalies.

> ⚠️ **Ultralytics YOLO is AGPL-3.0.** It requires a commercial licence for any use you don't
> open-source. Avoid it here, or budget the licence — either way it breaks the "no licence fees" claim
> in §3.2 if used unlicensed.

### 2.4 Bilingual support (English / Telugu)

The bid commits to bilingual UI labels, bilingual helpdesk, and bilingual training materials.

| Need | Tool | License |
|---|---|---|
| Translation (EN ↔ Telugu) | **IndicTrans2** (AI4Bharat) | MIT |
| Speech-to-text | **Whisper** (OpenAI, weights) | MIT |
| Faster inference | **faster-whisper** (CTranslate2) | MIT |
| TTS for training material | **AI4Bharat IndicTTS** | verify per model |

Whisper's weights are MIT despite the vendor — genuinely usable. Useful for subtitling the Telugu
training videos the bid commits to producing.

### 2.5 If you want a local LLM

Legitimate uses: natural-language query over MIS ("show leases in Karimnagar with royalty outstanding
over 6 months"), narrative summaries on scheduled reports, and helpdesk knowledge-base retrieval.

**Serving:**

| Tool | License | When |
|---|---|---|
| **vLLM** | Apache 2.0 | Production. Best throughput, OpenAI-compatible API, K8s-friendly |
| **Ollama** | MIT | Developer laptops and the prototype. Trivial setup |
| **llama.cpp** | MIT | CPU-only or constrained deployment; GGUF quantisation |
| **TGI** | Apache 2.0 | Alternative to vLLM |

**Model choice is a licensing decision, not a benchmark decision:**

| Model | License | Verdict for this bid |
|---|---|---|
| **Qwen 3** (4B / 8B / 14B / 32B) | Apache 2.0 | ✅ Recommended. Genuinely permissive, strong multilingual |
| **Mistral Small 3.x** | Apache 2.0 | ✅ Recommended |
| **Llama 3.3 / 4** | Llama Community License | ❌ Not an OSI-approved licence. Contradicts §3.2's "Apache/MIT/BSD/GPL" claim |
| **Gemma 3** | Gemma Terms of Use | ❌ Same problem — custom licence with use restrictions |

Your bid states every layer uses "recognized open-source licenses (Apache/MIT/BSD/GPL)." Llama and
Gemma do not qualify. **Use Qwen 3 or Mistral.** A TEC or auditor who checks this will find it.

**Guardrail:** an LLM must never compute a royalty figure, a production total, or an outstanding
balance. Those come from the royalty engine, deterministically, and are auditable. The LLM's role is
translating a question into a query and narrating a result it was handed — never arithmetic on
regulated financial data.

---

## 3. Serving and MLOps

| Layer | Tool | License |
|---|---|---|
| Model registry & versioning | **MLflow** (already in bid) | Apache 2.0 |
| Inference service | **FastAPI** + **ONNX Runtime** for tabular/embedding; **vLLM** for LLM | MIT |
| Model packaging | **BentoML** | Apache 2.0 |
| K8s model serving | **KServe** or plain Deployments | Apache 2.0 |
| Multi-framework server | **Triton Inference Server** | BSD-3 |
| Weight storage | **MinIO** (already in bid) | AGPL |
| Container registry | **Harbor** | Apache 2.0 |
| Annotation (if training custom models) | **Label Studio** Community | Apache 2.0 |
| Experiment tracking | **MLflow** | Apache 2.0 |

Architecture stays as the bid describes it: **AI/ML Inference Service** as one containerised
microservice behind the API gateway, models pulled from MinIO at startup, no egress. Split it into two
deployments in practice — a CPU one for tabular/embedding/OCR and a GPU one for LLM/vision — so the
cheap path isn't blocked behind GPU scheduling.

---

## 4. Three things that need action, not just a tool choice

### 4.1 The hardware sizing given to the Department has no GPU

§3.4.1 lists Kubernetes workers, PostgreSQL, GeoServer, MinIO, OpenSearch, Kafka/Redis — **no GPU
nodes**. Infrastructure is Department-provisioned (Serial 70/82/86/88/189) and sizing is our
responsibility. Every capability in §2.3 and §2.5 above needs GPU, and the tabular models in §1 do not.

Final sizing is confirmed jointly with TGTS during the SRS phase (Serial 88, 235) — **that is the window
to add GPU nodes, and it closes at T+30.** Miss it and the Department has no GPU capacity provisioned,
with no contractual route to add it.

Indicative addition if you adopt LLM and/or vision:

| Tier | Node | Purpose |
|---|---|---|
| Production | 2 × (8 vCPU, 32 GB RAM, 1 × 24 GB GPU — L4/A10 class) | LLM inference (7–14B, quantised) + vision; 2 nodes for HA |
| Non-prod | 1 × (8 vCPU, 32 GB RAM, 1 × 24 GB GPU) | Model dev, evaluation, batch change-detection jobs |

If you adopt only OCR + embeddings + tabular ML, CPU nodes suffice and the current sizing holds — this
is a scope decision to make *before* SRS sign-off, not after.

### 4.2 Model licences are not code licences

Weights carry their own terms and they are frequently more restrictive than the repository they sit in.
Add a **model licence register** to the same compliance pack as Form T4: model name, source, revision
SHA, licence, commercial-use verdict, date verified. Anything CC-BY-NC or with a custom acceptable-use
policy is disqualifying for a government production deployment. This is a five-minute-per-model check
that prevents a finding during the CERT-In audit or a licence challenge at exit.

### 4.3 Production must be able to run with the internet unplugged

Concretely:
- Mirror all weights to MinIO, pinned by revision SHA
- `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` in production
- Model artefacts scanned by Trivy in CI like any other artefact
- Prefer **safetensors** over pickle — pickle deserialisation is arbitrary code execution, and this will
  come up in the CERT-In audit
- Model version pinned in the release tag, so a rollback restores the previous model too

---

## 5. Recommended minimum stack

If you adopt nothing else from this document:

1. **`scikit-learn` + `statsmodels` + `LightGBM` + `SHAP`** — all four bid AI/ML use cases, CPU-only,
   explainable, defensible in an enforcement context. This is the commitment you already made.
2. **PaddleOCR + Docling** — makes the document repository actually searchable, including Telugu.
3. **BGE-M3 + pgvector** — semantic document search with no new infrastructure.
4. **MLflow + MinIO + FastAPI** — versioned, offline, auditable serving. Already in the stack.

Add TorchGeo/Prithvi (automated change detection) and Qwen 3 via vLLM (NL query) **only if** GPU nodes
make it into the SRS-phase sizing. Both are strong differentiators; neither is worth committing to
without the hardware secured.
