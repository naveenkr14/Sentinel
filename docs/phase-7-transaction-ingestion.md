# Sentinel Phase 7 transaction ingestion

## Summary

Sentinel accepts individual submissions, ordered batches, and signed transaction webhooks through three new backend-only routes. All three use the existing model, merchant-history rules, transaction IDs, and advisory scoring workflow. SQLite remains the default and PostgreSQL is optional. Machine ingestion starts disabled, is unavailable in local preview and synthetic mode, and remains outside the hosted demo.

## Verified Phase 6 baseline

The starting Git commit was `d52626a`. The 37 modified or untracked entries from Phases 5 and 6 were the working baseline. They covered the API, SQLite and PostgreSQL storage, security helpers and CLI tools, migration scripts, tests, Compose configuration, and phase reports. No files were required to be clean, and earlier work was retained. The starting SHA-256 of their sorted path-and-file-hash inventory was `FB4BE2BD1639EECD6CDBEC4504EF8299E8E43ACDF209FD8768050EA0C64D4412`.

The complete pre-change suite passed **138 tests in 80.55 seconds**, including 23 real PostgreSQL cases. That run verified SQLite version 5, PostgreSQL security revision `0002_security`, five backend roles, administrator permissions and invariants, cookie/session security, audit rollback, demo isolation, and the exact 28-route OpenAPI baseline. Existing unresolved limits include process-local login throttling, no tenant or object ownership model, and deployment-specific proxy and cookie settings. No unresolved critical issue blocked this phase. [Phase 6 report](phase-6-backend-security.md)

## Architecture, identity, and atomicity

The browser scoring route first resolves an existing transaction by ID. Identical data returns its saved score, and changed data returns 409. New transactions load merchant history through the Phase 4 index, run the existing advisory rules and model, then use a conflict-safe insert. Phase 7 extracts that candidate-preparation step for reuse while keeping the browser route’s existing validation and responses. [Shared scoring](../backend/app/api/routes_score.py)

```text
Machine request
  → reject disabled and demo requests
  → scoped bearer check or signed webhook check
  → bounded body and ULB feature validation
  → existing-result check or inference outside the write transaction
  → atomic score lookup or insert and receipt when applicable
  → advisory response
```

The workspace still has one transaction ID namespace. The server’s request correlation ID is for tracing one HTTP request. It grants no access and does not control idempotency. A webhook receipt uses the independent key `(source_id, event_id)`. It stores a digest of the exact body and the existing transaction ID.

The webhook claims the receipt inside the same transaction that saves or checks the score and records the successful event. Its foreign key is checked at commit. If a process fails before commit or a database write fails, both writes roll back. A retry can then claim the event. A concurrency loser with the same body returns the winner’s persisted score. A same-key request with different bytes gets 409 and cannot save another transaction under that event. A different event referencing an identical existing transaction can get its own receipt without replacing the score. The lock covers only database writes and comparisons. [Ingestion workflow](../backend/app/ingestion/processing.py)

## New API operations

| Method and path | Authentication | Request | Success |
| --- | --- | --- | --- |
| POST `/api/v1/ingestion/transactions` | Bearer with `transactions:ingest` | One ULB-compatible transaction | 200 with the existing `ScoreResponse` |
| POST `/api/v1/ingestion/batch` | Bearer with `transactions:batch_ingest` | `{"transactions":[...]}` | 200 with ordered per-item outcomes |
| POST `/api/v1/webhooks/transactions` | A configured source’s HMAC and fresh signing timestamp | Signed event envelope | 200 with `event_id`, `duplicate`, and `score` |

The original 28 method/path combinations are retained, and these routes have no legacy aliases. A browser cookie does not authenticate them. Keys and webhook signatures grant no access to the browser’s transaction listings. Newly ingested rows are visible through the existing authenticated transaction endpoints.

All routes reject disabled or prohibited modes with 403. Invalid credentials and expired or invalid signatures return 401, and a valid key with the wrong scope returns 403. Oversized requests return 413, unsupported media types 415, slow request bodies 408, and invalid JSON or data 422. An unavailable model or persistence failure returns a generic 503. The batch’s 200 response contains each item’s corresponding status.

The machine transaction allowlist includes the transaction and merchant identifiers, amount, currency, timestamp, dispute flag, optional merchant context, and all 29 additional ULB inputs. Submit `Time` and each of `V1` through `V28`. The server derives model `Amount` from the transaction amount, as the browser route does. Personal identifiers and unrecognized fields such as card numbers or CVVs are rejected. Use fictional values and opaque identifiers. Validation errors do not echo inputs.

Run this example from `C:\Sentinel`. It creates a fictional request against an explicitly enabled local backend. Set the key in the environment using the CLI’s one-time value. The generated features are test data.

```powershell
$txn = [ordered]@{
  transaction_id = 'SYNTHETIC-op-001'
  merchant_id = 'synthetic-market'
  amount = 25.50
  currency = 'USD'
  timestamp = '2026-01-01T00:00:00Z'
  is_disputed = $false
  Time = 12.0
}
1..28 | ForEach-Object { $txn["V$_"] = 0.0 }
$headers = @{Authorization = "Bearer $env:SENTINEL_SIM_API_KEY"}
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/ingestion/transactions -Headers $headers -ContentType 'application/json' -Body ($txn | ConvertTo-Json -Compress)
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/ingestion/batch -Headers $headers -ContentType 'application/json' -Body (@{transactions = @($txn)} | ConvertTo-Json -Depth 5 -Compress)
```

Successful score responses include the canonical transaction ID, the advisory decision and its reason, model and rule fields, and `human_review_required: true`. A changed payload for an existing ID returns 409 with `transaction_id already exists with different data`. A batch can return a mix of successes and errors. For example, an invalid item has `{"index":1,"status":422,"error":{"message":"Invalid or missing model features"}}`. A successful item includes its score and `duplicate` flag. These item statuses remain in the response even if another item fails.

## Machine credential lifecycle

The operator CLI authenticates against Phase 6 first and requires the ADMIN-only `service_credentials:manage` grant. An issued key holds a non-sensitive identifier and 32 random bytes encoded as a URL-safe secret. The database stores only a SHA-256 digest of the complete key. Verification uses constant-time comparison and rejects missing, expired, revoked and out-of-scope keys. Revocation is rechecked under the final transaction’s credential lock, so an operator can revoke a key while an earlier request is still computing without that request saving a new score. Creation accepts a lifetime from one to 365 days. Rotation revokes the old key and issues a replacement with the same scopes in one transaction. The new secret appears once in the CLI response.

Listings contain IDs, labels, scopes and lifecycle timestamps. Success audits contain the non-sensitive ID. No last-used field was added because committed ingestion events already record service activity. Avoid redirecting the CLI’s secret output to a retained log file. Use a secret store for any persistent key. [Credential implementation](../backend/app/ingestion/credentials.py)

Run these examples in `C:\Sentinel` against the intended test store. Use an existing authorized operator. The values shown are fictional.

```powershell
.\.venv\Scripts\python.exe backend\manage_service_credentials.py --actor operator@example.invalid create --label 'Fictional adapter' --scope transactions:ingest --scope transactions:batch_ingest --days 7
.\.venv\Scripts\python.exe backend\manage_service_credentials.py --actor operator@example.invalid list
.\.venv\Scripts\python.exe backend\manage_service_credentials.py --actor operator@example.invalid rotate $credentialId --days 7
.\.venv\Scripts\python.exe backend\manage_service_credentials.py --actor operator@example.invalid revoke $credentialId
$env:SENTINEL_SIM_API_KEY = Read-Host -MaskInput 'One-time fictional test key'
```

## Bounded batches and secure webhooks

The default batch limit is 10 items and `SENTINEL_INGESTION_MAX_BATCH` accepts 1 through 100. Each item is validated and committed independently, in submission order. Identical entries can replay within the batch. Conflicts, unavailable scoring and validation failures are reported per item. Empty and malformed envelopes fail before processing. The body is limited to 256 KiB, including when no Content-Length is provided. Body reading has a five-second deadline. The sequential processing loop stops starting items after a five-second budget and reports 503 for those remaining. An item already running can finish after the budget, subject to existing database timeouts. No worker pool is created per batch.

The webhook envelope contains `event_id`, `source_id`, `event_type` set to `transaction.submitted`, and `transaction`. Source and event identifiers contain 1 to 80 ASCII letters, digits, underscores, or hyphens. Supply each of these headers exactly once.

- `X-Sentinel-Source` identifies a configured source and must match the envelope.
- `X-Sentinel-Timestamp` is the canonical decimal UTC Unix timestamp in seconds. Differences of more than 300 seconds in either direction are rejected.
- `X-Sentinel-Signature` is `sha256=` followed by 64 lowercase hex characters.

The HMAC-SHA256 message is `ASCII("v1\n" + timestamp + "\n" + source_id + "\n")` followed immediately by the **unmodified UTF-8 request bytes**. There is no trailing delimiter unless it is in the original body. Verify the digest before parsing JSON or running model inference. Do not reserialize or trim the body when retrying. A retry after the signing window needs a fresh timestamp and signature over the **same** raw body. Successful receipts persist separately from the signing window and survive process restarts. A new event with a stale signature remains unauthorized. [Webhook verifier](../backend/app/ingestion/webhook.py) · [Python HMAC documentation](https://docs.python.org/3.12/library/hmac.html)

Configure `SENTINEL_WEBHOOK_SECRETS` as a process secret mapping source IDs to 32-byte keys encoded as 64 hex characters. Hashes of bearer keys cannot verify webhook signatures. Do not reuse keys between the two mechanisms. Change the signing secret outside the database and restart the app. Re-sign outstanding retries with the new secret. Use TLS for non-loopback deployments and authenticated secret-management infrastructure. Phase 7 only exercised localhost.

## Ingestion audit

The audit table records server correlation ID, service or source identifier, timestamp, outcome, elapsed milliseconds and, for batches, success, failure and duplicate counts. A new score and its committed event share a transaction. The batch summary is best-effort after its independently committed items. Failed attempts and repeat delivery are sampled by event type and known service where available. Unauthenticated requests never persist caller-supplied source IDs. Event details contain fixed categories and counts. Raw bodies, keys, signatures, and headers are excluded. Existing ADMIN, SUPERVISOR, and AUDITOR event-list grants still govern CLI audit access.

## Migrations, cutover and rollback

SQLite migration **6** and PostgreSQL revision **`0003_ingestion`** add service credential and webhook receipt tables, a receipt-to-transaction index, and optional audit detail columns. Previous migrations remain in place. The copy tool accepts v4 through v6. A v6 rehearsal preserves webhook receipts and audit data, so the destination retains replay history. It excludes service credentials and sessions. Reissue machine keys and provision signing secrets separately on an approved cutover. Raw secrets are never copied. [PostgreSQL migration](../backend/migrations/versions/0003_ingestion.py) · [SQLite-to-PostgreSQL copy](../backend/migrate_sqlite_to_postgres.py)

Run from `C:\Sentinel` with `SENTINEL_DATABASE_URL` pointed at a disposable database. PostgreSQL is upgraded explicitly. SQLite upgrades when the selected application database is initialized.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini current
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $snapshotPath
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $snapshotPath --apply
```

Use `SENTINEL_ENABLE_INGESTION=0` and restart to pause ingestion without destroying replay history. Before any storage rollback, stop writers and take consistent backups. Reconcile accepted transactions and retain receipts. PostgreSQL downgrade to `0002_security` is for an empty rehearsal only and refuses if Phase 7 credentials, receipts or audit data exist. SQLite has no automatic downgrade. Do not restore old storage over accepted writes.

## Simulator and local verification

Run from `C:\Sentinel`. Configure an isolated test database and a valid model. The localhost POST smoke test used the existing local model in read-only mode. Set `SENTINEL_ENABLE_INGESTION` before starting an authenticated, non-preview backend.

```powershell
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_ENABLE_INGESTION = '1'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP ('sentinel-ingestion-rehearsal-' + [guid]::NewGuid() + '.sqlite3')
$env:SENTINEL_SIM_WEBHOOK_SECRET = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SENTINEL_WEBHOOK_SECRETS = @{synthetic = $env:SENTINEL_SIM_WEBHOOK_SECRET} | ConvertTo-Json -Compress
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Run simulator commands from `C:\Sentinel` in a second shell with the appropriate fixture secrets set there. The first command generates only. Add `--send` to submit. The simulator permits literal loopback destinations, disables proxies and redirects, and prints HTTP counts rather than credentials or server payloads.

Point the operator shell at the same disposable SQLite file as the running app before bootstrapping the fictional operator or provisioning a test key. Keep the database path and secrets in that shell’s environment.

```powershell
.\.venv\Scripts\python.exe backend\scripts\simulate_transactions.py --count 15 --seed 21 --merchants synthetic-market,synthetic-travel --min-amount 5 --max-amount 200 --start '2026-01-01T00:00:00Z' --burst-size 5 --burst-interval 900
.\.venv\Scripts\python.exe backend\scripts\simulate_transactions.py --mode single --send --count 10 --duplicate-every 3 --conflict-every 4 --invalid-every 7 --rate 5
.\.venv\Scripts\python.exe backend\scripts\simulate_transactions.py --mode batch --send --seed 22 --count 20 --batch-size 10 --rate 10
.\.venv\Scripts\python.exe backend\scripts\simulate_transactions.py --mode webhook --send --seed 23 --source synthetic --count 4 --webhook-retry
```

For tests, start the disposable PostgreSQL service from [Phase 5](phase-5-postgresql.md). Run from `C:\Sentinel` and use a loopback test URL. Tests create unique disposable databases.

```powershell
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_ENABLE_ANTHROPIC = 'false'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP ('sentinel-phase7-test-' + [guid]::NewGuid() + '.sqlite3')
$env:SENTINEL_POSTGRES_TEST_URL = Read-Host -MaskInput 'Disposable PostgreSQL test URL'
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider backend\tests
```

## Verification and integrity

The focused run passed 23 cases, including the original OpenAPI compatibility checks. The final backend suite passed **159 tests in 110.47 seconds**, including all 138 previous tests and 21 new ones. Ten new tests and 23 prior tests exercised real PostgreSQL 16.16. The run checked all 28 original method/path pairs and both original OpenAPI fingerprints separately from the three additive routes. The credential CLI also passed an isolated create, list, rotate, and revoke smoke test.

The expanded suite synchronized submission from single, batch, and webhook routes against the same ID. It covered the following.

- Scope, revocation, expiry, rotation, preview denial and safe credential listing.
- Individual score parity, missing feature rejection, body limits, and independent ordered batch results.
- Tampered and expired signatures, changed bytes under one event ID, replay races over independent database connections, and a separate namespace per signer. The unique receipt constraint applies across processes.
- A forced write failure that rolled back both score and receipt, then allowed a retry. The test models an interrupted write through an injected error.
- Revocation while inference was running, concurrent webhook and browser scores, and SQLite v6 copy to a disposable PostgreSQL database with receipt retention and machine credential exclusion.

The actual loopback simulator run with the current model returned three successful single results, one transaction conflict and one validation failure. A ten-item batch returned ten successes in about 1.06 seconds, including simulator startup and HTTP. Six successful webhook responses covered three submitted events and their retries. The simulator refused a remote destination before sending. These are smoke-test results, not an external load estimate or a statement about model accuracy.

All 12 existing frontend tests and the production build passed in a disposable copy. Vite retained its existing bundle-size warning. The frontend tree remained `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54` and the SHA-256 across the 39 tracked frontend files remained `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. The frontend diff and status remained empty. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

| Unchanged file | SHA-256 before and after |
| --- | --- |
| Active `sentinel-lgbm-ulb-v2.pkl` | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active metadata | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy `sentinel_model.pkl` | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source ULB CSV | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| Published metrics JSON | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published metrics Markdown | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

The isolated PostgreSQL rehearsal service was stopped afterward and its named volume was retained. No commit, push, deployment, model activation, or migration of existing data took place.

## Phase 7 files

| Files | Purpose |
| --- | --- |
| [routes_ingestion.py](../backend/app/api/routes_ingestion.py), [ingestion package](../backend/app/ingestion), [manage_service_credentials.py](../backend/manage_service_credentials.py) | Bounded HTTP intake, signed webhook verification, shared score workflow, and operator-only credential management. |
| [routes_score.py](../backend/app/api/routes_score.py), [features.py](../backend/app/ml/features.py), [main.py](../backend/app/main.py), [config.py](../backend/app/config.py) | Reused scoring and feature checks, additive route registration, and opt-in flags. |
| [models/db.py](../backend/app/models/db.py), [storage/postgres.py](../backend/app/storage/postgres.py), [0003_ingestion.py](../backend/migrations/versions/0003_ingestion.py), [copy utility](../backend/migrate_sqlite_to_postgres.py) | Schema, same-transaction score and receipt, and cutover preservation. |
| [security/policy.py](../backend/app/security/policy.py), [security/admin.py](../backend/app/security/admin.py), [security/audit.py](../backend/app/security/audit.py), [security/persistence.py](../backend/app/security/persistence.py) | Credential management permission, audit access, fields, and transaction binding. |
| [simulator](../backend/scripts/simulate_transactions.py), [ingestion tests](../backend/tests/test_ingestion_phase7.py), [compatibility tests](../backend/tests/test_api_compatibility.py), [migration expectation](../backend/tests/test_scoring_history.py) | Fictional workloads, regression coverage, exact original fingerprints retained with explicit new routes, and SQLite version expectation. |

## Remaining limits and recommended Phase 8

One merchant’s complete history still affects scoring cost. Synchronous batches share API-process resources, and model work already running may exceed the batch admission budget. SQLite still permits one writer at a time. The app has no per-service distributed quota or tenant boundary. A service with a valid scope shares one transaction ID namespace. A signing secret grants write authority only through its configured source. Monitor fixture traffic, keep sizing conservative, and plan receipt retention with a replay-safety review before removing any records.

For Phase 8, define durable batch acceptance and retry semantics first. Measure pending work and throughput before introducing workers or Redis, and keep the existing synchronous API contract. Consider shared admission controls, recoverable queue claims and externally managed signing-secret rotation before public use. Preserving the frontend remains a separate requirement for any new asynchronous status experience.
