# Sentinel architecture

The request path is deliberately narrow:

```mermaid
flowchart LR
  T[Transaction JSON] --> P[Pydantic validation]
  P --> X[Canonical ULB feature transformer]
  P --> R[Deterministic rules]
  X --> M[LightGBM classifier]
  R --> D[Cost-sensitive decision]
  M --> D
  D --> S[(SQLite transaction record)]
  S --> Q[Analyst queue]
  S --> E[Grounded evidence agent]
  E --> V[Schema + exact-value validator]
  V -->|valid| S[(SQLite draft)]
  V -->|invalid twice| F[Source-only fallback]
  F --> E2[(SQLite evidence draft)]
  V --> E2
```

Rules use only transactions for the same merchant: a ten-minute velocity count and an amount z-score against merchant history. Rules can create `REVIEW`, but cannot independently create `BLOCK`. The classifier uses the single `ulb-v1` contract: ULB elapsed-seconds `Time`, `V1`–`V28`, and `Amount`. The raw dataset is validated without mutation; exact duplicate observations are retained, while duplicate groups are kept atomic during the chronological 70% train / 15% validation / 15% test split. An internal tail of the training partition is used for optional Platt calibration, thresholds are selected only on validation, and the final test partition remains untouched until evaluation.

Training writes a versioned model artifact and a SHA-256-verified metadata sidecar. The backend loads them only when the artifact, metadata, model version, feature order, contract version, and training status agree. Missing or incompatible files fail closed.

Evidence generation is the only LLM step. The system prompt prohibits external facts and requires exact source values for factual fields. Pydantic validates the response, then a second grounding validator checks every cited field/value. Two failures route to a deterministic template.
