# Sentinel architecture

Sentinel has one FastAPI application and two optional background processes. Choose SQLite for local use or PostgreSQL for an authenticated environment that needs workers.

```mermaid
flowchart LR
  Browser[Dashboard and user sessions] --> API[FastAPI]
  Machine[Scoped service key or signed webhook] --> API
  API --> Score[Canonical features, LightGBM and rules]
  Score --> DB[(SQLite or PostgreSQL)]
  API --> DB
  API -. shared limits .-> Quota[(Optional Redis quota server)]
  DB --> Dispatch[PostgreSQL outbox dispatcher]
  Dispatch --> Broker[(Redis broker)]
  Broker --> Worker[Celery worker]
  Worker --> DB
  API -. metrics .-> Prometheus
  API -. trace context .-> Tempo[OTel Collector and Tempo]
  Worker -. spans .-> Tempo
  Prometheus --> Grafana[Private Grafana]
  Tempo --> Grafana
```

Scoring saves one authoritative result per transaction ID. A replay of matching inputs returns that result. An accepted job has a committed database record and publication intent. Workers use bounded retries and resume unfinished items. Redis coordinates the flow while PostgreSQL owns durable records.

Authenticated users open investigations explicitly. An analyst submits findings with specific evidence versions. A different supervisor records a decision, and a separate action resolves the case against that approval. The audit event and each case mutation are atomic. [Investigation workflow](phase-9-investigation-management.md)

The hosted demo uses its own fictional SQLite data. The standard application exposes 40 operations in OpenAPI, including legacy aliases. The authenticated operations probes are outside that public schema. [API guide](api.md) · [Phase 10 observability](phase-10-production-infrastructure.md)

Rules use only transactions for the same merchant: a ten-minute velocity count and an amount z-score against merchant history. Rules can create `REVIEW`, but cannot independently create `BLOCK`. The classifier uses the single `ulb-v1` contract: ULB elapsed-seconds `Time`, `V1`–`V28`, and `Amount`. The raw dataset is validated without mutation; exact duplicate observations are retained, while duplicate groups are kept atomic during the chronological 70% train / 15% validation / 15% test split. An internal tail of the training partition is used for optional Platt calibration, thresholds are selected only on validation, and the final test partition remains untouched until evaluation.

Training writes a versioned model artifact and a SHA-256-verified metadata sidecar. The backend loads them only when the artifact, metadata, model version, feature order, contract version, and training status agree. Missing or incompatible files fail closed.

Evidence generation is the only LLM step. The system prompt prohibits external facts and requires exact source values for factual fields. Pydantic validates the response, then a second grounding validator checks every cited field/value. Two failures route to a deterministic template.
