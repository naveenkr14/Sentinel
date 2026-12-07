# Sentinel Phase 2 backend integrity

## Executive summary

Sentinel now keeps the first committed score for a transaction ID. When matching requests overlap, both receive that stored result. If the requests contain different data, the request that loses the write race receives the same 409 conflict it would receive if it arrived later. Evidence drafts and their transaction references now commit together, including when the demo creates its sample drafts. SQLite, the existing API, and the frontend remain in place. Scoring is advisory, and evidence still requires human approval.

## Verified root causes

- The score route checked for a transaction ID, ran inference, and later called an upsert. Two workers could both see an unused ID. The primary key limited storage to one row, but the upsert replaced its contents. A caller could receive a score that differed from the final stored score.
- Evidence creation committed its packet before attempting to set the transaction’s evidence reference. If the second write failed or the source disappeared, the packet could still be returned as a stored draft or remain disconnected.
- Python’s SQLite connection context manager handled commit and rollback. Several helpers relied on the connection being garbage-collected for closure. The storage context now closes it explicitly after the transaction exits.

The new tests reproduced the first two failures with concurrent requests, separate SQLite connections, and injected write failures before production code changed. See the [Phase 1 audit](backend-audit.md#11-prioritized-findings).

## API compatibility baseline

The suite captured the canonicalized OpenAPI paths and component schemas before changing backend code. It pins both fingerprints and lists the 28 method/path pairs explicitly. This covers 17 versioned pairs and 11 legacy aliases. Runtime tests cover behaviors outside OpenAPI, including cookie scope, CSRF, error envelopes, preview identity, the hosted mutation guard, draft replacement, and score replay. They compare fixture values or match responses to the values stored by the same request when timestamps or identifiers are generated. [Compatibility tests](../backend/tests/test_api_compatibility.py)

| Method and paths | Request and response | Success, access, and usual failures | Existing frontend consumer |
| --- | --- | --- | --- |
| GET `/api/v1/auth/csrf` | No body. Token and CSRF cookie. | Public 200. | Mutation wrapper. |
| POST `/api/v1/auth/login` | `AuthLogin` → `AuthLoginResponse` and session cookie. | 200. Conditional CSRF 403, invalid credentials 401, validation 422, limited 429. | Sign-in. |
| POST `/api/v1/auth/logout` | No body. Logout flag and cookie removal. | 200. Conditional CSRF 403. | Auth context. |
| GET `/api/v1/auth/me` | No body. `PublicUser`. | 200 user or 401. | Auth startup. |
| POST `/api/v1/auth/rotate-session` | No body. `AuthLoginResponse` and replacement session cookie. | 200. Actual session required, with 401 or CSRF 403. | Client helper. |
| POST `/api/v1/transactions/score`, `/api/v1/score`, `/transactions/score`, `/score` | `Transaction` → `ScoreResponse`. | 200 new or identical replay. Protected 401, CSRF 403, differing data 409, validation 422, storage/model 503. | Score form. |
| GET `/api/v1/transactions`, `/transactions` | No body. Array of `ScoreResponse`. | 200 with existing full array and order. Protected 401, storage 503. | Dashboard, Queue, Evidence. |
| GET `/api/v1/transactions/{transaction_id}`, `/transactions/{transaction_id}` | Path ID. `StoredTransaction`. | 200. Protected 401, missing 404, storage 503. | Queue drawer and Evidence. |
| POST `/api/v1/evidence`, `/evidence` | `EvidenceRequest` with transaction ID → `StoredEvidence`. | 200 creation or regeneration. Protected 401, CSRF 403, missing 404, undisputed 409, validation 422, storage 503. | Evidence page and drawer. |
| GET `/api/v1/evidence/{case_id}`, `/evidence/{case_id}` | Path ID. `StoredEvidence`. | 200. Protected 401, missing 404, storage 503. | Evidence page. |
| GET `/api/v1/metrics`, `/metrics` | No body. `MetricsResponse`. | 200 in trained, demo, and missing-metrics modes. Protected 401. | Metrics. |
| GET `/api/v1/system/health`, `/health` | No body. Status and human-review flag. | Public 200. | Operational checks. |
| GET `/api/v1/system/readiness`, `/readiness` | No body. Status and component checks. | Public 200 or 503 with the same shape. | Dashboard, Settings, Render. |
| GET `/api/v1/model/metadata`, `/api/v1/model`, `/model/metadata`, `/model` | No body. `ModelMetadataResponse`. | 200 in trained, unavailable, and demo modes. Protected 401. | Dashboard and Settings. |
| GET `/api/v1/system/settings` | No body. Workspace, mode, role, security, and rule settings. | 200. Protected 401. | Settings. |

Ordinary route failures keep the existing error code, message, and request ID fields. Request schema validation adds field errors. Readiness and the hosted mutation guard have their own existing response shapes. Real analyst and admin sessions keep the original cookie settings. The default cookie path is `/api/v1`, so a browser does not send that cookie automatically to unversioned aliases. Preview still requires the configured loopback origin and CSRF on mutations. Hosted demo reads use the restricted demo identity. Its middleware rejects writes before application handlers run. [Detailed schema and error baseline](backend-audit.md#3-api-inventory-and-compatibility-baseline)

## Scoring lifecycle and duplicate decisions

| Before | After |
| --- | --- |
| Authenticate and validate, then look up the ID. An identical stored request replays and different data conflicts. | Same fast path and canonical JSON comparison for existing records. |
| Read history and run scoring when the ID is absent. | Same scoring history, model, thresholds, and advisory decisions. Work runs before any write lock is acquired. |
| Upsert the input and score and return the current request’s result. | Insert with `ON CONFLICT(transaction_id) DO NOTHING`. Read the winning row on the same connection before commit. Return its score if the input matches, or use the existing 409 response if it differs. |

The transaction ID already has a primary key. SQLite makes the final insertion decision across independent connections and processes. A Python lock would only coordinate requests in one process. The HTTP API had no rescore operation for an existing ID, so the first committed result is authoritative and the losing write cannot change the payload, score, evidence reference, or timestamps. No new headers or response types are required. Concurrent requests may both finish inference before one wins the write. [Scoring route](../backend/app/api/routes_score.py) · [SQLite storage](../backend/app/models/db.py)

## Evidence workflow and transaction boundaries

**Before:** Read and validate source → generate draft → commit draft → commit transaction link independently.

**After:** Read and validate source → generate and validate draft → open a short `BEGIN IMMEDIATE` transaction → recheck source → write draft and link → commit together.

The route still returns 404 for an initially missing source and 409 for an initially undisputed source. The final check compares the stored transaction, its score, and its creation timestamp with the source used to generate the packet. It ignores fields that evidence regeneration itself changes, including the evidence link and transaction update time. If the source is removed or changed mid-request, SQLite writes neither record and the route uses its existing 503 persistence response. The link update must affect exactly one matching transaction. A conflict with a different evidence owner or a mismatched existing link fails without reassigning the records.

Drafting and provider calls occur outside the write transaction. The provider, privacy filtering, validation, grounding, deterministic fallback, and human approval behavior use the existing code. Regeneration still replaces the case’s one draft. Concurrent successful regenerations each commit a complete packet and link, and the last committed draft is what later reads see. A failed regeneration keeps the prior draft and reference. The API and demo seed both use the same atomic save. [Evidence route](../backend/app/api/routes_evidence.py) · [Demo seed](../backend/app/demo.py)

## SQLite configuration and migration

- Every storage connection closes after its operation. Under Python’s SQLite context manager, success commits pending work and an exception rolls it back. The score insert opens the write transaction through its first data modification. Evidence starts its transaction before source revalidation so a different writer cannot change the source between that read and the link update.
- Connections still enable foreign keys and have a five-second lock timeout. Waiting allows short conflicts to clear. A persistent conflict returns a storage failure instead of waiting indefinitely. The lock test temporarily uses a shorter timeout to keep the test fast. Connections stay scoped to their calling thread.
- This phase leaves the configured journal mode alone. SQLite still has one concurrent writer, and changing the journal mode is unnecessary to make either write atomic.
- No tables, columns, indexes, constraints, or migration versions changed. The existing migration runner remains in use. No live or user database was accessed, scanned, or repaired. The audit confirmed an orphan risk in the old code, and tests reproduced it only in disposable data. Existing databases have no foreign key between transactions and evidence, so a future integrity inventory should report inconsistent pairs before any cleanup is considered.

## Modified files

| File | Role |
| --- | --- |
| [`backend/app/models/db.py`](../backend/app/models/db.py) | Owns connection cleanup, first-write score persistence, and the evidence draft/link transaction. |
| [`backend/app/api/routes_score.py`](../backend/app/api/routes_score.py) | Applies one replay/conflict rule to both the fast path and concurrent writes. |
| [`backend/app/api/routes_evidence.py`](../backend/app/api/routes_evidence.py) | Passes the verified source snapshot to the atomic save. |
| [`backend/app/demo.py`](../backend/app/demo.py) | Saves seeded evidence through the same atomic path. |
| [`backend/tests/test_api_compatibility.py`](../backend/tests/test_api_compatibility.py) | Captures the API contract and checks session, preview, and hosted entry-point behavior. |
| [`backend/tests/test_write_integrity.py`](../backend/tests/test_write_integrity.py) | Synchronizes requests and injects database errors to exercise rollback and stale sources. |
| `docs/phase-2-backend-integrity.md` | Records the Phase 2 decisions, verification and rollback. |

The audit report was already present as an untracked file when Phase 2 began. It was preserved.

## New test coverage

- **API compatibility.** OpenAPI routes and schemas, session issuance and rotation, cookie and CSRF scope, sign-out, authorized and unauthorized access, scoring and evidence response shapes, all legacy aliases, settings, metrics, preview, and hosted read-only startup.
- **Scoring integrity.** Overlapping identical and different payloads for the same ID, replay without inference, unrelated IDs, a failure after insertion, preservation of stored data, and held-lock failure followed by a successful retry.
- **Evidence integrity.** Concurrent regenerations, injected failure after the draft write and after the link update, rollback on a new case and on regeneration, missing and undisputed sources, and sources removed or changed during drafting. The relevant tests query SQLite directly to confirm storage after a failed API response.

## Test results

| Run | Result |
| --- | --- |
| Before changing runtime code | 46 passed in 16.53 seconds, including all 42 original backend tests and four new compatibility tests. |
| New regressions against the original code | Five expected failures and six passes. The failures exposed differing results for identical concurrent scores, two successes for conflicting payloads, a disconnected draft, an overwritten draft after failed regeneration, and a draft written after its source was removed. |
| After scoring changes | All five scoring integrity cases passed. |
| After evidence changes | All seven evidence integrity cases passed, including rejection of a score that changed during generation. |
| Final backend suite | **58 passed in 39.77 seconds**. All 42 original cases and 16 new cases passed. The 28 OpenAPI pairs and both fingerprints matched. |
| Frontend in a disposable copy | **12 passed** across three test files. The production build succeeded with Vite’s bundle-size warning. |

Backend checks ran through `python -m pytest -p no:cacheprovider -q backend/tests` with disposable SQLite files and external drafting disabled. Hosted verification ran the actual hosted ASGI entry point against a temporary seeded database and a static HTML fixture. It checked seeded reads, settings and readiness, and verified write denials on versioned and legacy routes. Local preview exercised the loopback and origin checks, CSRF, and the score and draft workflows. No hosted infrastructure received test traffic.

## Frontend freeze

| Check | Start and finish |
| --- | --- |
| Git tree of `HEAD:frontend` | `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54` |
| SHA-256 of tracked working-copy frontend files | `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD` |
| `git diff HEAD -- frontend` and frontend Git status | Both empty. |

The checksum combines each of the 39 tracked file hashes with its repository-relative path using the same procedure as the audit. These checks also matched after compatibility capture, scoring, and evidence persistence. Frontend commands ran only in a disposable copy, where build and cache output could not affect the frozen workspace. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

## Remaining limitations and Phase 3 recommendation

Start Phase 3 with an approved, read-only integrity inventory on a sanitized database copy, followed by a backup/restore rehearsal and a PostgreSQL adapter parity plan. Keep the deployed demo isolated and confirm migration results with record counts and reference checks before a cutover. SQLite still serializes writes. Different IDs can score against overlapping snapshots of history, and repeated work can occur under concurrency. Evidence generation remains synchronous. Existing authentication transactions and migration initialization were outside the targeted changes.

The loaded model and independently read thresholds can still drift, duplicate examples can still cross dataset splits, and new scores still read full transaction history. Track those as separate changes with scoring parity checks. This phase did not retrain a model, change thresholds, benchmark production traffic, or verify live Render runtime behavior.

## Rollback

If rollback is needed, stop the affected service’s writers and retain a consistent SQLite backup. Revert the four Phase 2 runtime files together to the audited commit `5b45dcdbd8293d05e40e3cc19fb40edf0839c8aa`. Run the compatibility smoke tests against a disposable copy before restoring service. No schema downgrade or database restore is required for this code rollback. Keep records accepted by Phase 2. The old write-race and split-evidence behavior would return, so keep writes paused where possible until the corrected build is back.
