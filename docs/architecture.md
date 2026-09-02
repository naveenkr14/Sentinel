# Sentinel architecture

The request path is deliberately narrow:

```mermaid
flowchart LR
  T[Transaction JSON] --> R[Deterministic rules]
  T --> M[LightGBM classifier]
  R --> D[Cost-sensitive decision]
  M --> D
  D --> Q[Analyst queue]
  T --> E[Grounded evidence agent]
  E --> V[Schema + exact-value validator]
  V -->|valid| S[(SQLite draft)]
  V -->|invalid twice| F[Source-only fallback]
  F --> S
```

Rules use only transactions for the same merchant: a ten-minute velocity count and an amount z-score against merchant history. Rules can create `REVIEW`, but cannot independently create `BLOCK`. The classifier uses the ULB dataset's `Time`, `V1`–`V28`, and `Amount` columns. Splitting is chronological: 70% train, 15% calibration, 15% test. Threshold selection happens only on calibration data.

Evidence generation is the only LLM step. The system prompt prohibits external facts and requires exact source values for factual fields. Pydantic validates the response, then a second grounding validator checks every cited field/value. Two failures route to a deterministic template.
