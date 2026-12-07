# Location Sync AI Service — Solution Design

The AI service is the scoring and prediction component of the Location Sync platform. The
[location-sync-gateway](https://github.com/c-kiplimo/Location-Sync-Gateway) detects field
conflicts between external sources and the master location record; this service helps decide
what to do with the conflicts the gateway's own rules cannot settle.

The full platform design (Kafka pipeline, persistence, reliability, monitoring) lives in the
gateway's [docs/SOLUTION_DESIGN.md](https://github.com/c-kiplimo/Location-Sync-Gateway/blob/develop/docs/SOLUTION_DESIGN.md).
This document covers the AI service only.

---

## 1. Role in the platform

```mermaid
flowchart LR
    CC[Gateway ConflictConsumer] --> RE[ResolutionEngine<br/>rules]
    RE -- AUTO_ACCEPT / AUTO_REVERT --> DONE[decision stored]
    RE -- FLAG_FOR_REVIEW --> ADV[AiResolutionAdvisor]
    ADV -- POST /api/v1/resolution/predict --> AI[AI service :8081]
    AI -- outcome + confidence + reasoning --> ADV
    ADV -- confidence >= 0.9 --> DONE
    ADV -- lower confidence, error or timeout --> KEEP[keep FLAG_FOR_REVIEW]
```

Design constraints that follow from this role:

- **Never on the critical path.** The gateway calls with a 1 s connect / 2 s read timeout and
  keeps its rule decision on any failure. The service can be down without losing data.
- **Stateless.** Every request carries what it needs (the conflict, optionally history). No
  database, no shared model state between requests, so instances scale horizontally.
- **Explainable.** Every prediction returns human-readable `reasoning`, which the gateway stores
  as the decision's explanation.

## 2. API

| Endpoint | Used by gateway | Purpose |
|---|---|---|
| `POST /api/v1/resolution/predict` | **Yes** | Outcome, confidence and reasoning for one conflict |
| `POST /api/v1/quality/score` | No | 0–100 quality score with breakdown and issues |
| `POST /api/v1/anomaly/detect` | No | 0–1 anomaly score with reasons |
| `POST /api/v1/models/train/{anomaly,resolution}` | No | Placeholders; return `not_implemented` |
| `GET /health` | Prometheus / ops | Status and model modes |
| `GET /metrics` | Prometheus | Request counts and latency |
| `GET /docs`, `GET /redoc` | Developers | Interactive OpenAPI docs |

Contracts are Pydantic models in `app/models/schemas.py`. Field names are camelCase and enums
travel as their names (`"PHONE"`, `"AUTO_REVERT"`), matching the Kotlin client classes in the
gateway's `client/ai/AiServiceClient.kt`.

## 3. Components

```
app/
├── main.py                       FastAPI app, routes, Prometheus instrumentation
├── models/schemas.py             Request/response contracts and enums
└── services/
    ├── resolution_predictor.py   Resolution prediction
    ├── quality_scorer.py         Quality scoring
    └── anomaly_detector.py       Anomaly detection
```

### 3.1 Resolution predictor

Rule-based today, structured so a trained model can replace `_predict_with_rules` without
changing the API. Features: field type, source, quality score, anomaly score, base confidence.

Evaluation order:

1. **Quality < 40 (critical)** → AUTO_REVERT, 0.95. Bad data is never accepted.
2. **Anomaly score > 0.7** → FLAG_FOR_REVIEW, 0.85.
3. **Field policy:**

| Field | Condition | Outcome | Confidence |
|---|---|---|---|
| PHONE | any | AUTO_REVERT | 0.90 |
| CATEGORIES | any | AUTO_REVERT | 0.90 |
| OPENING_HOURS | Google, quality ≥ 70 | AUTO_ACCEPT | 0.85 |
| OPENING_HOURS | otherwise | FLAG_FOR_REVIEW | 0.70–0.75 |
| TEMPORARY_CLOSURE | ERP | AUTO_ACCEPT | 0.95 |
| TEMPORARY_CLOSURE | POS / other | FLAG_FOR_REVIEW | 0.70–0.75 |
| ADDRESS | quality ≥ 80 | AUTO_ACCEPT | 0.75 |
| WEBSITE | Google, quality ≥ 70 | AUTO_ACCEPT | 0.75 |
| COORDINATES | any | FLAG_FOR_REVIEW | 0.80 |
| other | — | FLAG_FOR_REVIEW | 0.60 |

If `historical_decisions` are supplied, confidence is raised (up to 0.95) when > 70 % of similar
past decisions agree, and lowered when < 30 % agree.

Because the gateway only applies predictions with confidence ≥ 0.9, in practice the AI resolves
phone, category, critical-quality and ERP closure conflicts, and everything else stays with a
human.

### 3.2 Quality scorer

Five validators, 20 points each: coordinates (missing, null island, out of range), address
completeness, opening hours, keywords/metadata (name, categories, description), and consistency
with history. Severity: < 40 CRITICAL, < 60 HIGH, < 80 MEDIUM, otherwise LOW. The gateway has an
equivalent Kotlin implementation that it uses in-process.

### 3.3 Anomaly detector (hybrid)

- **< 10 historical snapshots:** rules — null island, extreme latitude, missing critical fields,
  implausibly short phone or name.
- **≥ 10 historical snapshots:** an Isolation Forest trained **per request** on that history. A
  shared model would leak one location's patterns into another's requests.
- **Always:** compare with the latest historical snapshot — moves > 50 km (0.9) or > 1 km (0.6),
  name change (0.5), phone change (0.4).

The final score is the maximum of the signals; `isAnomalous` is score > 0.5.

## 4. Key decisions

| Decision | Reason |
|---|---|
| Separate Python service | Access to scikit-learn / PyOD and a path to trained models without adding them to the JVM gateway; deploys and scales independently. |
| Rules before ML | No labelled history exists yet. Rules give a reasonable, explainable baseline and generate the decisions a model will later train on. |
| Stateless, per-request models | Safe horizontal scaling and no cross-location contamination. |
| Gateway decides when to trust the AI | The 0.9 threshold lives in the gateway, so business owners control automation without redeploying the AI service. |

## 5. Operations

- **Run:** `uvicorn app.main:app --host 0.0.0.0 --port 8081`, or the `Dockerfile`.
- **Health:** `GET /health` → `{"status":"UP","models":{"quality_scorer":"rule-based","anomaly_detector":"hybrid","resolution_predictor":"rule-based"}}`.
- **Metrics:** `http_requests_total{handler,status}` and `http_request_duration_seconds` via
  `prometheus-fastapi-instrumentator`. The gateway's Prometheus scrapes them (job `ai-service`)
  and alerts with `AiServiceDown`; the gateway-side counter
  `location_sync_ai_predictions_total{result}` shows applied / kept / unavailable.
- **Tests:** `pytest -q` (quality scorer and anomaly detector).

## 6. Roadmap

| Item | Notes |
|---|---|
| Trained resolution model | Train a classifier (for example XGBoost) on the gateway's `resolution_decisions`; fill `mlScore`; implement `/models/train/resolution`. |
| Single scoring source of truth | Quality and anomaly scoring exist in both Kotlin and Python; pick one. |
| Tests for the predictor | Cover the field policy table and history adjustment. |
| Authentication | Endpoints are open and CORS allows all origins; restrict before exposing beyond the cluster. |
| LLM explanations (optional) | `openai` / `anthropic` are in `requirements.txt` but unused. Remove them or implement explanations. |
