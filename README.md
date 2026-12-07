# Location Sync AI Service

Python / FastAPI service that scores location data quality, detects anomalies, and predicts how
to resolve data conflicts for the
[Location Sync Gateway](https://github.com/c-kiplimo/Location-Sync-Gateway).

The gateway calls `POST /api/v1/resolution/predict` for conflicts its rules flag for review, and
applies the prediction only when confidence is ≥ 0.9. If this service is down, the gateway keeps
its rule-based decision, so nothing breaks.

📐 **Design:** [docs/SOLUTION_DESIGN.md](docs/SOLUTION_DESIGN.md)

## Quick start

**Local (Python 3.9+):**

```bash
python -m venv venv
source venv/bin/activate            # Windows: venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8081 --reload
```

**Docker:**

```bash
docker build -t location-sync-ai-service .
docker run -d -p 8081:8081 --name ai-service location-sync-ai-service
```

Then open http://localhost:8081/docs for the interactive API.

## API

| Method | Path | Description |
|---|---|---|
| POST | `/api/v1/resolution/predict` | Predict AUTO_ACCEPT / AUTO_REVERT / FLAG_FOR_REVIEW with reasoning |
| POST | `/api/v1/quality/score` | Quality score 0–100 with breakdown, issues and severity |
| POST | `/api/v1/anomaly/detect` | Anomaly score 0–1 with reasons (rules, history comparison, Isolation Forest) |
| GET | `/health` | Status and model modes |
| GET | `/metrics` | Prometheus metrics |

### Examples

```bash
curl -X POST localhost:8081/api/v1/resolution/predict -H "Content-Type: application/json" -d '{
  "conflict": {"locationId": 1003, "fieldType": "PHONE", "source": "GOOGLE_MY_BUSINESS",
               "externalValue": "+254799999999", "uberallValue": "+254712345678",
               "qualityScore": 85, "anomalyScore": 0.2, "confidence": 0.9}}'
# {"predictedOutcome":"AUTO_REVERT","confidence":0.9,
#  "reasoning":["Phone numbers are centrally managed by HQ", ...],"mlScore":null}

curl -X POST localhost:8081/api/v1/anomaly/detect -H "Content-Type: application/json" -d '{
  "snapshot": {"locationId": 1002, "name": "Test Location",
               "coordinates": {"latitude": 0, "longitude": 0}}}'
# {"anomalyScore":0.9,"isAnomalous":true,"anomalyReasons":["SUSPICIOUS_NULL_ISLAND: ..."], ...}

curl -X POST localhost:8081/api/v1/quality/score -H "Content-Type: application/json" -d '{
  "snapshot": {"locationId": 1001, "name": "Test Restaurant",
               "coordinates": {"latitude": -1.286, "longitude": 36.817},
               "address": {"street": "123 Test St", "city": "Nairobi", "postalCode": "00100", "country": "Kenya"},
               "phone": "+254712345678", "categories": ["Restaurant"]}}'
# {"overallScore":..,"breakdown":{"coordinates":20,"address":20,...},"issues":[...],"severity":"LOW"}
```

On Windows PowerShell, use `curl.exe` and escape the JSON, or use `/docs`.

## How decisions are made

Resolution prediction is rule-based for now (see the
[design doc](docs/SOLUTION_DESIGN.md#31-resolution-predictor) for the full table):

1. Quality < 40 → **AUTO_REVERT** (0.95)
2. Anomaly > 0.7 → **FLAG_FOR_REVIEW** (0.85)
3. Field policy: phone and categories → **AUTO_REVERT** (0.9); Google opening hours with good
   quality → **AUTO_ACCEPT** (0.85); ERP closures → **AUTO_ACCEPT** (0.95); coordinates and
   unclear cases → **FLAG_FOR_REVIEW**.

## Testing and code quality

```bash
pytest -q                      # unit tests
pytest --cov=app               # with coverage
black app tests && ruff check app tests && mypy app
```

## Configuration

The service needs no configuration. It listens on the port given to `uvicorn` (8081 by
convention, which is what the gateway's `AI_SERVICE_URL` expects).

## Project layout

```
app/
├── main.py                       FastAPI app and routes
├── models/schemas.py             Pydantic request/response models
└── services/
    ├── resolution_predictor.py
    ├── quality_scorer.py
    └── anomaly_detector.py
tests/                            pytest suites
docs/SOLUTION_DESIGN.md           Design
```

## Status

Working: all three endpoints, health, Prometheus metrics, gateway integration with fallback.
Not yet: trained ML models (`/api/v1/models/train/*` return `not_implemented`), authentication.
