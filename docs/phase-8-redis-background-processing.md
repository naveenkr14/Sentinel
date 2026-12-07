# Sentinel Phase 8 · Redis and background processing

## Executive summary

Sentinel can accept a transaction batch immediately and process it in a separate Celery worker. PostgreSQL records the job and its intent to publish in one commit. Redis transports job IDs and, when enabled separately, enforces shared request limits. An authenticated reviewer can also queue an evidence draft from the backend command line. The worker still leaves review and approval to a person.

SQLite, local preview, the hosted read-only demo, and the synchronous ingestion and evidence routes work without Redis or Celery. SQLite has the additive job schema for migration parity. Background execution is restricted to PostgreSQL.

## Phase 7 baseline and audit

The fresh baseline run passed 159 backend tests, including 33 real PostgreSQL cases, in 137.12 seconds. Git HEAD started at `d52626a8369d78fd7065a2e2dee256ad966887a8`. The starting working tree already included 49 intentional working-tree entries (17 modified and 32 untracked), covering PostgreSQL storage and migrations, security, service ingestion, their tests and reports, and `compose.postgres.yml`. The starting frontend status was empty. The starting schema was SQLite v6 and PostgreSQL `0003_ingestion`. See the [Phase 7 report](phase-7-transaction-ingestion.md) for the preceding ingestion benchmarks.

<details>
<summary>Initial Git status inventory</summary>

| Status | Starting paths |
| --- | --- |
| Modified in `backend/app` | `api/routes_auth.py`, `api/routes_evidence.py`, `api/routes_metrics.py`, `api/routes_score.py`, `api/routes_system.py`, `config.py`, `main.py`, `ml/features.py`, `models/db.py`, `security/csrf.py`, `security/dependencies.py`, `security/rate_limit.py`, `security/sessions.py` |
| Other modified files | `backend/create_admin.py`, `backend/reset_admin_password.py`, `backend/tests/test_api_compatibility.py`, `backend/tests/test_scoring_history.py` |
| Untracked in `backend/app` | `api/routes_ingestion.py`, `ingestion/__init__.py`, `ingestion/credentials.py`, `ingestion/processing.py`, `ingestion/webhook.py`, `security/admin.py`, `security/audit.py`, `security/persistence.py`, `security/policy.py`, `storage/__init__.py`, `storage/postgres.py` |
| Other untracked backend files | `backend/alembic.ini`, `backend/benchmarks/pg_rehearsal.py`, `backend/benchmarks/storage_comparison.py`, `backend/manage_security.py`, `backend/manage_service_credentials.py`, `backend/migrate_sqlite_to_postgres.py`, `backend/migrations/env.py`, `backend/migrations/script.py.mako`, `backend/migrations/versions/0001_initial.py`, `backend/migrations/versions/0002_security.py`, `backend/migrations/versions/0003_ingestion.py`, `backend/requirements-postgres.txt`, `backend/scripts/simulate_transactions.py`, `backend/tests/test_ingestion_phase7.py`, `backend/tests/test_postgres_storage.py`, `backend/tests/test_security_phase6.py` |
| Untracked infrastructure and reports | `compose.postgres.yml`, `docs/phase-5-benchmark-results.json`, `docs/phase-5-postgresql.md`, `docs/phase-6-backend-security.md`, `docs/phase-7-transaction-ingestion.md` |

</details>

Phase 7 runs each batch in order inside an API request, with a five-second admission budget. Its login limiter lives in the API process. Scoring checks existing transaction IDs, loads merchant history and runs inference before opening the write transaction. Evidence can wait for an external provider, then validates and links a draft to its source in one write. Phase 4 already moved the model and metric report into a validated process-local snapshot. Redis helps share admission state and transport independent work. Merchant-history queries, fraud-rule state, authorization and transaction records still need the authoritative database. An async FastAPI endpoint allows the process to serve other requests while it awaits I/O. A Celery job runs independently after the HTTP response, and the database preserves pending work if an API process stops.

## Redis architecture

The local Compose overlay uses Redis **7.4.9**, redis-py **5.2.1**, and Celery **5.5.3**. Each Redis service has a separate password, bound memory, a health check and a loopback-only host port. Quotas use a persistent non-evicting instance on 56379, the optional cache uses an evicting instance on 56380, and the broker has an append-only file and `noeviction` on 56381. These are default development ports. Sharing an evicting server with the broker could remove queued work. Sharing it with quotas could reset a live counter early. Use separate private endpoints and authenticated Redis URLs, with `rediss://` for traffic crossing a trusted local boundary.

| Setting | Purpose |
| --- | --- |
| `SENTINEL_INFRA_NAMESPACE` | Unique name for each environment and database cluster, combined with a digest of the PostgreSQL database name or SQLite file path. All API replicas and workers serving it use the same name. |
| `SENTINEL_ENABLE_REDIS_QUOTA=1` and `SENTINEL_QUOTA_REDIS_URL` | Shared quotas. Set the same independent `SENTINEL_QUOTA_KEY_SECRET` on every API instance. |
| `SENTINEL_ENABLE_REDIS_CACHE=1` and `SENTINEL_CACHE_REDIS_URL` | Optional evaluation-series cache. Leave off for the current local report workload. |
| `SENTINEL_ENABLE_BACKGROUND_JOBS=1` and `SENTINEL_BROKER_REDIS_URL` | Enable PostgreSQL-backed jobs and configure their broker. Enable ingestion separately for batch submission and execution. |
| `SENTINEL_REDIS_TIMEOUT_SECONDS` and `SENTINEL_REDIS_MAX_CONNECTIONS` | Client socket and connect deadlines, 0.5 seconds by default, and maximum pooled connections per workload per API process, 16 by default. The API closes its pools on shutdown. |

### Shared quotas

The ingestion limiter uses a fixed 60-second window beginning with the first charge. A single Lua call tests and increments all relevant counters with TTLs. The fixed window uses little memory and can permit a burst near a window boundary. A token bucket smooths that boundary but adds refill rules. Login uses a sliding Redis-time window to preserve the existing pair, account and address behavior. Both pending password checks and failures consume a slot. Success releases its own reservation and clears completed failures for the address-account pair. Defaults are 5 per pair, 20 per account, and 50 per address over 300 seconds. When shared mode is disabled, the original local login limiter remains in use.

The per-credential minute limits are 60 individual submissions, 20 synchronous batch submissions, 20 asynchronous batch submissions and 120 status reads. Individual and batch scoring share a 300-item allowance, charged by actual batch length. A verified webhook source gets 60 requests per minute. Signatures and service credentials are verified before service quotas are evaluated. The backend uses only the address supplied by ASGI. Configure the ASGI server with the actual trusted reverse proxies, or leave forwarding trust off for direct access. Usernames and addresses are HMAC-derived key components. A full quota returns 429 with `Retry-After`. Failure to reserve a quota in explicitly enabled Redis mode returns 503. A distributed quota does not change the authentication contract or grant access. [Redis rate-limiter guidance](https://redis.io/docs/latest/develop/use-cases/rate-limiter/redis-py/)

### Cache policy

The optional cache stores only the published precision-recall series and threshold-cost table for five minutes, up to 128 KiB per entry. The cache key contains its environment/database namespace, schema version and a digest of the authoritative numerical series. A changed series naturally uses a new key. A miss is populated from the local model report. Missing, corrupt or unavailable entries fall back to that report. Redis never receives the report’s source path. The authenticated metrics route checks permissions before looking at the cache. The process exposes hit, miss and outage counts to the benchmark through its diagnostics function.

The small model metadata snapshot and system settings are cheap to produce locally. Dashboard aggregations and merchant velocity are freshness-sensitive, and the unchanged frontend expects the full authorized transaction list. Sessions, permissions, raw credentials, transaction data and scores stay out of the cache.

## Celery workers and broker lifecycle

Run the worker in the Linux Docker image on Windows. It defaults to one prefork child and supports one through four children per worker instance. There is one named queue per namespace, one reserved message per child, and JSON-only messages containing a job ID. PostgreSQL holds results. A task acknowledges after execution, can be redelivered after a child dies, and has a 75-second soft and 90-second hard deadline. Broker visibility is 180 seconds. The database can recover a job after a 120-second lease expires even if the broker loses a message. The Celery health command verifies PostgreSQL and a reply from the named local worker. Docker sends a graceful stop and allows 105 seconds before a forced stop. The dispatcher runs independently of the worker. [Celery Redis transport and visibility](https://docs.celeryq.dev/en/v5.5.0/getting-started/backends-and-brokers/redis.html)

Each worker child owns a fresh database connection pool after fork. The worker and dispatcher Compose defaults are pool size 2 with no overflow. Ordinary API defaults remain 5 pooled plus up to 5 overflow per process, with a five-second pool wait. For example, one API, two worker children and one dispatcher have a configured ceiling of 16 connections, plus short-lived health or maintenance connections. Size those totals against PostgreSQL's connection budget. The benchmark reports observed use separately.

## Durable jobs and publication

| Table | What it records |
| --- | --- |
| `background_jobs` | Job ID and type, service or user owner, digests of the idempotency key and request, status, timestamps, attempts, lease, counts, safe error, and pinned scoring configuration for transaction batches. |
| `background_job_items` | Original order, validated pending input or evidence source reference, item status and result reference. Successful transaction scores remain in the transaction table. Invalid inputs are never stored. Committed item inputs are cleared. |
| `background_outbox` | One publish intent per job, claim token and expiry, next attempt, last confirmed publication and consecutive publish failures. |

| From | Valid next states |
| --- | --- |
| `PENDING` | `RUNNING` after a worker claims it, or `FAILED` at the deadline. |
| `RUNNING` | `SUCCEEDED`, `PARTIALLY_SUCCEEDED`, `FAILED`, or `RETRYING`. |
| `RETRYING` | `RUNNING` once due, or `FAILED` at the deadline. |
| `FAILED` | One administrator-initiated retry for eligible recoverable failures after the underlying issue is corrected. |
| `SUCCEEDED`, `PARTIALLY_SUCCEEDED` | Terminal. |

The job, its items, the audit entry and the outbox row commit together. A dispatcher claims due outbox rows with short PostgreSQL locks and skips claims held by other dispatchers. It publishes outside the transaction, then records the result only if it still holds the same claim. A crash before commit leaves neither record. A crash after commit leaves a publish intent. A crash after send and before confirmation can send a duplicate. A job still waiting two minutes after confirmed publication is eligible for redelivery.

A worker claims the job with a conditional transition and a unique lease. It checks the lease again before each write, so an expired attempt cannot commit after a replacement claims the job. It commits each transaction and the matching job item together. A restart skips completed items. The original transaction ID uniqueness and input equality checks still apply, including submissions through synchronous routes. Messages are delivered at least once when dependencies recover within the configured job lifetime. Duplicate deliveries are expected and business writes use the stored result. The broker does not provide exactly-once delivery.

Generally allow four worker attempts per automatic run, with exponential backoff and jitter for database failures and interruptions. Dispatcher publication attempts also back off with jitter and continue until the 24-hour job deadline. A mismatched model release or unavailable model records a safe failure rather than rescoring under another release. Pinning includes the verified artifact hash, feature contract, effective thresholds, rule settings, shared scoring source digest and inference package versions. An authorized administrator can retry an eligible failed job once within retention. Invalid data, removed user permissions, revoked service credentials and changed evidence sources fail without automatic retries. A revoked credential stops queued work or any unfinished items at the next permission check. Already committed items remain authoritative.

Completed jobs are retained for seven days. The dispatcher removes expired records and their item/outbox rows in small batches. The database admits up to 1,000 retained jobs total, bounded by an admission lock, and each batch is limited to 256 KiB and a configured maximum of 1–100 items, default 10. The cap returns 503 once full and includes retained work. The idempotency guarantee lasts while the job is retained. Job IDs reveal no ownership information. Knowing an ID does not allow a different credential to retrieve it. This is job-specific ownership within Sentinel's existing single transaction namespace.

## API and evidence workflow

| Operation | Behavior |
| --- | --- |
| `POST /api/v1/ingestion/batch/async` | Requires a bearer key with `transactions:batch_ingest`, `Content-Type: application/json`, one `Idempotency-Key` header with 1–80 letters, digits or `._:-`, and a bounded `{"transactions":[...]}`. Returns 202, `{"job_id":"…","status_url":"/api/v1/jobs/…"}` and a matching `Location`. Reusing the key with the same ordered JSON returns the same ID. A changed request yields 409. The committed job remains queued through a transient broker outage. |
| `GET /api/v1/jobs/{job_id}` | Requires the same live service key and scope. Returns ISO timestamps, status, attempts, progress, model configuration, safe job error and ordered completed results. A completed item includes the stored score and duplicate flag or a safe error code. Unknown and other-owner IDs return 404. |

Malformed envelopes fail before acceptance. Valid envelopes may have invalid items, which appear as item-level 422 results. Conflicting transaction IDs appear as 409 items. Partial failures retain successful transactions in order. If a dependency prevents durable acceptance, the API returns 503. If the database has already committed a job, the status URL remains its reference while the dispatcher recovers publication.

Evidence is queued through the authenticated CLI. A reviewer with `evidence:generate` needs an existing disputed transaction. The job stores the transaction ID and a fingerprint of the source record. The worker reads and drafts outside any write lock, with a 12-second timeout per provider attempt and the existing deterministic fallback after two failures. It rechecks user permission and source before committing the grounded draft, link and completed item together. The result points to the case's current draft, which still requires human review and can be updated by a later authorized regeneration. The provider is off by default. Administrative inspection returns job metadata and the last recorded publication details.

## Database migrations and rollback

SQLite advances to **v7** and PostgreSQL to **`0004_jobs`**. Both migrations add job tables while retaining prior versions and data. An unconverted PostgreSQL schema reports unavailable until Alembic upgrades it. The SQLite-to-PostgreSQL utility accepts v4 through v7 and copies the established business records. Pending, retrying and completed jobs and their outbox rows are excluded. The tool reports excluded job records when present. For an actual cutover, close admissions and drain or explicitly reconcile queued work in the source environment first.

To roll back an operational change, disable background admission on the API, drain jobs with the worker and dispatcher, then stop those services. Shared quota and cache can be switched off independently. Leave the additive schema in place if job history needs to be retained. Alembic `downgrade 0003_ingestion` only accepts an empty job schema. SQLite requires no reverse migration for ordinary synchronous operation. The rollout and rollback commands below target a dedicated disposable environment.

**Working directory** `C:\Sentinel`. With the API and workers stopped and `SENTINEL_DATABASE_URL` pointing at an empty disposable rehearsal schema, use the following command to reverse the migration.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini downgrade 0003_ingestion
```

## PowerShell setup

**Working directory** `C:\Sentinel`. Use PowerShell 7 and Docker Desktop with Linux containers. Keep the dedicated passwords and namespace in this shell or a local secret manager. Use a fresh Compose project if the named project is already in use. The PostgreSQL container in this project is for rehearsal only.

The worker image needs the approved local model artifact and sidecar under `backend\artifacts`. Those two files are outside Git. Verify them against the checksums below before building a worker on a fresh checkout.

```powershell
$env:SENTINEL_DEV_POSTGRES_PASSWORD = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SENTINEL_DEV_QUOTA_PASSWORD = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SENTINEL_DEV_CACHE_PASSWORD = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SENTINEL_DEV_BROKER_PASSWORD = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SENTINEL_QUOTA_KEY_SECRET = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
$env:SENTINEL_INFRA_NAMESPACE = 'sentinel-p8-dev'
$env:SENTINEL_DEV_POSTGRES_PORT = '55443'
$env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel_dev:$($env:SENTINEL_DEV_POSTGRES_PASSWORD)@127.0.0.1:55443/sentinel_dev"
$env:SENTINEL_WORKER_DATABASE_URL = "postgresql+psycopg://sentinel_dev:$($env:SENTINEL_DEV_POSTGRES_PASSWORD)@postgres:5432/sentinel_dev"
$env:SENTINEL_QUOTA_REDIS_URL = "redis://:$($env:SENTINEL_DEV_QUOTA_PASSWORD)@127.0.0.1:56379/0"
$env:SENTINEL_CACHE_REDIS_URL = "redis://:$($env:SENTINEL_DEV_CACHE_PASSWORD)@127.0.0.1:56380/0"
$env:SENTINEL_BROKER_REDIS_URL = "redis://:$($env:SENTINEL_DEV_BROKER_PASSWORD)@127.0.0.1:56381/0"
$env:SENTINEL_STORAGE_BACKEND = 'postgresql'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_ENABLE_INGESTION = '1'
$env:SENTINEL_ENABLE_BACKGROUND_JOBS = '1'
$env:SENTINEL_ENABLE_REDIS_QUOTA = '1'
$env:SENTINEL_ENABLE_REDIS_CACHE = '0'
$env:SENTINEL_ENABLE_ANTHROPIC = 'false'
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-postgres.txt -r backend\requirements-background.txt -r backend\requirements-worker-model.txt
$composeFiles = @('-p','sentinel-phase8-dev','-f','compose.postgres.yml','-f','compose.redis.yml','-f','compose.worker.yml')
docker compose @composeFiles up -d --wait postgres redis-quota redis-cache redis-broker
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
docker compose @composeFiles build worker
docker compose @composeFiles up -d --wait worker dispatcher
docker compose @composeFiles exec worker python -m app.jobs.worker health
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000 --no-proxy-headers
```

**Working directory** `C:\Sentinel`. Use a second shell with the same API connection and feature settings for the CLI. Create a batch-scoped machine key and submit five fictional records. Create the operator only if this is a fresh disposable database.

```powershell
.\.venv\Scripts\python.exe backend\create_admin.py --username operator@example.invalid
.\.venv\Scripts\python.exe backend\manage_service_credentials.py --actor operator@example.invalid create --label 'Local batch' --scope transactions:batch_ingest
$key = Read-Host -MaskInput 'New batch service key'
$headers = @{ Authorization = "Bearer $key"; 'Idempotency-Key' = 'local-817-1' }
$fictional = .\.venv\Scripts\python.exe backend\scripts\simulate_transactions.py --seed 817 --count 5 | ConvertFrom-Json
$fictional.transactions[0].is_disputed = $true
$body = @{ transactions = $fictional.transactions } | ConvertTo-Json -Depth 8 -Compress
$accepted = Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/ingestion/batch/async' -Method Post -Headers $headers -ContentType 'application/json' -Body $body -MaximumRedirection 0
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/jobs/$($accepted.job_id)" -Headers $headers -MaximumRedirection 0
```

Once the batch succeeds, queue the evidence draft and inspect the result.

```powershell
.\.venv\Scripts\python.exe backend\manage_jobs.py --actor operator@example.invalid draft-evidence SYNTHETIC-817-0 --idempotency-key draft-1
$jobId = Read-Host 'Job ID'
.\.venv\Scripts\python.exe backend\manage_jobs.py --actor operator@example.invalid show-own $jobId
.\.venv\Scripts\python.exe backend\manage_jobs.py --actor operator@example.invalid inspect $jobId
```

To retry a recovered dependency failure, use the following command as an administrator with permission to manage service credentials.

```powershell
.\.venv\Scripts\python.exe backend\manage_jobs.py --actor operator@example.invalid retry-failed $jobId
```

**Working directory** `C:\Sentinel`. This uses the same disposable environment and asks the tests to create their own temporary databases inside its PostgreSQL server.

```powershell
$env:SENTINEL_POSTGRES_TEST_URL = $env:SENTINEL_DATABASE_URL
$env:SENTINEL_QUOTA_REDIS_TEST_URL = $env:SENTINEL_QUOTA_REDIS_URL
$env:SENTINEL_CACHE_REDIS_TEST_URL = $env:SENTINEL_CACHE_REDIS_URL
$env:SENTINEL_BROKER_REDIS_TEST_URL = $env:SENTINEL_BROKER_REDIS_URL
$env:SENTINEL_TEST_DOCKER_NETWORK = 'sentinel-phase8-dev_default'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_ENABLE_BACKGROUND_JOBS = '0'
$env:SENTINEL_ENABLE_REDIS_QUOTA = '0'
$env:SENTINEL_ENABLE_REDIS_CACHE = '0'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP ('sentinel-p8-' + [guid]::NewGuid() + '.sqlite3')
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend\tests
.\.venv\Scripts\python.exe backend\benchmarks\background_processing.py --jobs 24 --batch-size 5
```

Stop the API with Ctrl+C, then stop the rehearsal without removing containers or volumes.

```powershell
docker compose @composeFiles stop worker dispatcher redis-broker redis-cache redis-quota postgres
```

## Performance and verification

The benchmark compares equal model inputs and history patterns for fictional batches. It checks decisions, rule outputs and fraud probabilities against synchronous scoring. Acceptance measures how long the API takes to return 202. End-to-end measures until the caller observes database-backed completion. Redis cache timings are measured separately against local report serialization. No production load estimate is made from this sample.

The measured run used CPython 3.11.15 on Windows build 26200, Intel family 6 model 186, with 12 logical CPUs and a 7.58 GiB Linux Docker memory limit. PostgreSQL 16.16 and Redis 7.4.9 ran in isolated containers. The API ran in-process through FastAPI's test client, one Linux Celery child processed jobs, and the local benchmark dispatcher checked PostgreSQL every 250 ms. The script discarded one warm-up batch from the timing sample. Each of the 24 measured pairs contained five fictional transactions. The status poll interval was 50 ms.

| Measurement | Median | p95 | Samples |
| --- | ---: | ---: | ---: |
| Synchronous HTTP response after scoring | 372.45 ms | 463.48 ms | 24 |
| Asynchronous HTTP acceptance | 76.96 ms | 94.71 ms | 24 |
| Time waiting to begin work | 180.00 ms | 261.45 ms | 24 |
| Worker time | 304.50 ms | 401.25 ms | 24 |
| Asynchronous end-to-end completion | 590.22 ms | 730.74 ms | 24 |
| Local metrics report serialization | 0.20 ms | 0.48 ms | 200 |
| Redis cache-aside report serialization | 4.04 ms | 9.04 ms | 200 |
| Redis ping | 2.66 ms | 5.17 ms | 200 |
| Authenticated metrics HTTP with local report | 32.09 ms | 56.84 ms | 50 |
| Authenticated metrics HTTP with Redis cache | 37.59 ms | 47.04 ms | 50 |

The serial client observed 2.62 completed synchronous batches per second and 1.69 completed queued batches per second. The queued path returned an acceptance earlier, with later completion. The cache produced 199 hits and one miss in the dedicated cache sample, a 99.5% hit rate. Its median still increased, so it remains off by default. The dispatcher published 25 jobs including warm-up, with zero retries, execution failures or publication failures during the timing run. The host API and dispatcher checked out at most two connections at once. The sampled PostgreSQL session high was four including the monitor connection.

Two distinct Python processes sharing a Redis counter attempted 30 requests against a 20-request limit. Redis admitted 20 and rejected 10. A separate weighted test admitted three 100-item batches for one credential, rejected further work in the same window and admitted an independent credential. Real Redis was also used for counter expiry, cache invalidation, outage recovery and stale-authorization checks. The broker's live settings showed append-only persistence and `noeviction`.

Failure rehearsals covered an interrupted outbox claim, concurrent dispatchers, a real broker connection failure followed by successful publication, a killed Linux Celery child after the first committed item, a replacement worker, duplicate deliveries and an evidence draft generated by the replacement. Tests advanced the recorded lease and retry times for determinism. The database kept the original score and the worker resumed only unfinished items. Other tests checked bounded retries, an administrator retry, revoked credentials, source changes during drafting, and SQLite v7 to PostgreSQL job exclusions. Evidence tests use fictional records and deterministic fallback or simulated provider responses.

The final backend suite passed **177 tests in 139.49 seconds** with zero skips. All 159 baseline tests passed alongside 18 Phase 8 tests. A total of 44 cases used real PostgreSQL, 33 from earlier phases and 11 new ones. Nine Phase 8 cases used real Redis. The actual Linux worker recovery and evidence test also passed in an independent focused run. Compose resolved all six services, its Redis and PostgreSQL services reported healthy on loopback, and the documented dispatcher command ran successfully against a disposable schema.

The 28 original operation contracts and both original OpenAPI fingerprints are asserted separately from the three Phase 7 operations and two Phase 8 operations. Demo tests set all Phase 8 flags with Redis unavailable and verify the hosted application remains read-only, serves its isolated data and exposes no job records. The worker and admin CLI independently reject preview and demo contexts.

## Frontend and artifact integrity

Frontend Git status and diff were empty before, during and after implementation. The tree stayed `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54` and the combined SHA-256 across 39 frontend files stayed `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. All 12 frontend tests and the production build passed in a disposable copy. Vite retained its existing bundle-size warning. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

| File | SHA-256 before and after |
| --- | --- |
| Active model | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active sidecar | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy classifier | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source `data/creditcard.csv` | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| `docs/metrics.json` | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| `docs/metrics.md` | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

Git HEAD stayed at the original revision. The changes are in the workspace only. All migrations, scoring, drafts and failure rehearsals used disposable databases and fictional transactions.

## Remaining limits and Phase 9 plan

This is a single-host infrastructure rehearsal. A longer PostgreSQL outage delays all job progress. A broker outage delays dispatch, and the job deadline bounds recovery. Provider behavior is covered by deterministic and simulated failures rather than external service traffic. A merchant's full history still affects scoring time. Lock time, database connection limits, realistic traffic, backup and restoration, and alerting need separate production verification. The Compose passwords are for local development. Shared namespace names must be assigned consistently per database, and the local Redis topology has no failover.

Phase 9 can add investigation cases in a separate change. Start with a written permission matrix and allowed state transitions. Store assignment, decision reasons and case history in normalized PostgreSQL tables with atomic audit events. Define how existing evidence drafts attach to cases while preserving human approval. Add authorization and concurrent-update tests before exposing additive case endpoints or CLI commands. Preserve the frontend freeze. Phase 10 can cover metrics collection, alerting and repeatable production-like capacity tests.

## Phase 8 file map

| Files | Responsibility |
| --- | --- |
| [Redis infrastructure](../backend/app/infrastructure), [API entrypoint](../backend/app/main.py), [authentication](../backend/app/api/routes_auth.py), [metrics](../backend/app/api/routes_metrics.py), [ingestion](../backend/app/api/routes_ingestion.py) | Optional Redis, opt-in quotas, API lifecycle and static report cache. |
| [Job API](../backend/app/api/routes_jobs.py), [job package](../backend/app/jobs), [job operator CLI](../backend/manage_jobs.py) | Batch acceptance, ownership, outbox, dispatch and execution. |
| [Ingestion persistence](../backend/app/ingestion/processing.py), [evidence route](../backend/app/api/routes_evidence.py), [agent](../backend/app/evidence/agent.py), [drafting](../backend/app/evidence/drafting.py) | Shared scoring and grounded evidence routines. |
| [SQLite store](../backend/app/models/db.py), [PostgreSQL store and facade](../backend/app/storage), [shared job schema](../backend/app/job_schema.py), [Alembic migration](../backend/migrations/versions/0004_jobs.py), [database copy utility](../backend/migrate_sqlite_to_postgres.py) | Additive schema, worker pool boundaries and migration exclusions. |
| [Redis Compose](../compose.redis.yml), [worker Compose](../compose.worker.yml), [worker image](../Dockerfile.worker), [worker build context](../Dockerfile.worker.dockerignore), [optional dependencies](../backend/requirements-background.txt), [inference constraints](../backend/requirements-worker-model.txt) | Isolated local infrastructure and matching scoring dependencies. |
| [Phase 8 tests](../backend/tests/test_background_phase8.py), [compatibility](../backend/tests/test_api_compatibility.py), [ingestion tests](../backend/tests/test_ingestion_phase7.py), [scoring-history tests](../backend/tests/test_scoring_history.py), [benchmark](../backend/benchmarks/background_processing.py), [disposable worker harness](../backend/benchmarks/background_runtime.py) | Regression tests, worker interruption and measurements. |
