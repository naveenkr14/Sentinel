# Sentinel API guide

With the API running locally, open `/docs` for the interactive API reference or `/openapi.json` for the schema. The standard application registers **40 application operations**, including 11 legacy aliases. That count excludes framework documentation and the private operations routes. Feature switches and roles govern access. The hosted demo serves fictional read-only data and omits the private workflow routes.

## Browser and analyst operations

Sign in with `POST /api/v1/auth/login`. The response sets a session cookie. Keep the cookie for subsequent requests. Read the CSRF token from `GET /api/v1/auth/csrf` and send it as `X-CSRF-Token` with cookie-authenticated writes. Keep the cookie jar current after session rotation. Treat a 401 as missing or expired authentication and a 403 as a permissions or request-policy failure. [Roles and session handling](phase-6-backend-security.md)

| Methods and paths | Purpose |
| --- | --- |
| `GET /api/v1/auth/csrf`, `GET /api/v1/auth/me` | Issue a CSRF token or read the signed-in profile. |
| `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `POST /api/v1/auth/rotate-session` | Open, revoke or rotate a session. |
| `POST /api/v1/transactions/score`, `POST /api/v1/score` | Submit one transaction. Matching retries preserve the saved score. Different inputs for the same ID return 409. |
| `GET /api/v1/transactions`, `GET /api/v1/transactions/{transaction_id}` | List scores or read the stored transaction and score. |
| `POST /api/v1/evidence`, `GET /api/v1/evidence/{case_id}` | Prepare or retrieve an evidence draft. |
| `GET /api/v1/metrics` | Read the model evaluation metrics. |
| `GET /api/v1/model`, `GET /api/v1/model/metadata` | Inspect model metadata and scoring thresholds. |
| `GET /api/v1/system/health`, `GET /api/v1/system/readiness`, `GET /api/v1/system/settings` | Check liveness, scoring readiness and effective console settings. |

Existing clients can keep using `POST /transactions/score`, `POST /score`, `GET /transactions`, `GET /transactions/{transaction_id}`, `GET /metrics`, `POST /evidence`, `GET /evidence/{case_id}`, `GET /health`, `GET /readiness`, `GET /model` and `GET /model/metadata`. Browser sessions use a cookie scoped to `/api/v1`. Use the versioned routes for authenticated browser calls.

## Service ingestion

Enable ingestion for the selected authenticated environment. Service endpoints use scoped bearer credentials. Webhooks use a configured signing secret and the signed body. Commit neither service credentials nor signing secrets. See the linked reports for request shapes, limits and fictional examples. [Ingestion and webhooks](phase-7-transaction-ingestion.md) · [Background jobs](phase-8-redis-background-processing.md)

| Method and path | Access and result |
| --- | --- |
| `POST /api/v1/ingestion/transactions` | `transactions:ingest` scope. Returns a committed score. |
| `POST /api/v1/ingestion/batch` | `transactions:batch_ingest` scope. Submit a `transactions` array and read the ordered item results. Each item commits independently. |
| `POST /api/v1/webhooks/transactions` | Uses `X-Sentinel-Source`, `X-Sentinel-Timestamp` and `X-Sentinel-Signature`. A verified replay preserves the committed result. |
| `POST /api/v1/ingestion/batch/async` | Batch scope and an `Idempotency-Key`. Requires the enabled background job stack. Returns 202 and a status URL. |
| `GET /api/v1/jobs/{job_id}` | The submitting credential can read progress and available results. |

## Investigations and private operations

Cases require an enabled investigation workflow and a human session. Each action checks the caller's role and the case version. Evidence snapshots and review details can be read by authorized users. [Investigation roles, request examples and workflow](phase-9-investigation-management.md)

| Methods and paths | Purpose |
| --- | --- |
| `POST /api/v1/cases`, `GET /api/v1/cases` | Open a case from a stored transaction or list accessible cases. |
| `GET /api/v1/cases/{case_id}`, `POST /api/v1/cases/{case_id}/actions` | Read a case or submit a versioned workflow action. |
| `GET /api/v1/cases/{case_id}/audit` | Read the case audit history. |
| `GET /api/v1/cases/{case_id}/evidence/{evidence_id}` | Read an evidence snapshot. |
| `GET /api/v1/cases/{case_id}/reviews/{submitted_version}` | Read the review for a submitted version. |

`GET /ops/readiness` and `GET /ops/metrics` use a separate operations token and are outside OpenAPI. Keep both behind the private operator network. Readiness returns 503 when a required dependency is unavailable. [Operations and rollout runbook](production-runbook.md)
