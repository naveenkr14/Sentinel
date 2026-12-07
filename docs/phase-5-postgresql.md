# Sentinel Phase 5 PostgreSQL integration

## Executive summary

Sentinel can use PostgreSQL through SQLAlchemy while SQLite remains the default. A synchronous storage facade selects the adapter. The hosted read-only demo and synthetic preview keep their isolated SQLite databases. Alembic manages PostgreSQL schema changes separately from SQLite migrations. The copy utility checks a read-only SQLite v4 snapshot, requires an empty upgraded destination, and copies records only with `--apply`. The Phase 5 work used disposable databases and did not access the existing application database or Render deployment.

## Storage architecture and inventory

SQLite owns its original four migrations and still uses short `sqlite3` connections with foreign keys enabled and a five-second busy timeout. It stores timestamps and JSON as text. It uses a primary-key conflict check for transaction writes, an expression index for merchant history, and `BEGIN IMMEDIATE` for evidence writes. The runtime metrics and thresholds still come from the existing model snapshot. They do not read from either database.

| Operations | Callers and responsibility |
| --- | --- |
| Initialize/check schema | FastAPI lifespan and readiness. SQLite applies v1–v4 as needed. PostgreSQL checks connectivity and Alembic revision. |
| Read by transaction ID and save once | Score route, transaction detail, demo seeding, and evidence source lookup. |
| List stored transactions | Queue, dashboard, and evidence data through the existing full-array API. |
| Read merchant history | Score route, for velocity and amount rules. The SQLite full-history helper remains a test and benchmark reference. |
| Save or retrieve a draft and link it to a transaction | Evidence routes and SQLite demo seeding. Both writes share a transaction in each adapter. |
| Create user, find user by username or ID, update last login, reset admin password | Login and administrator commands. Password reset and session revocation share a commit. |
| Create, resolve, touch, rotate and revoke sessions | Session issuance and cookie helpers, authentication guard, sign-out, and rotation endpoint. |
| List SQLite migration versions and access raw SQLite connections | SQLite diagnostics and test fixtures. The copy tool opens its own read-only source snapshot. |

The [storage facade](../backend/app/storage/__init__.py) dispatches those operations. The existing routes still own scoring, identity, and response rules. The shared evidence source check compares the authoritative score, original input, and creation time inside the write transaction. SQLite continues to serve unchanged stored scores, and the PostgreSQL adapter uses the same API models. [SQLite implementation](../backend/app/models/db.py) · [PostgreSQL implementation](../backend/app/storage/postgres.py)

## PostgreSQL schema and indexes

```mermaid
erDiagram
    USERS ||--o{ SESSIONS : "user_id foreign key"
    TRANSACTIONS ||..o| EVIDENCE_DRAFTS : "linked by application transaction"
    USERS {
        bigint id PK
        text username UK
        text password_hash
        text role
        text status
    }
    SESSIONS {
        text id PK
        text token_hash UK
        bigint user_id FK
        timestamptz expires_at
        timestamptz last_seen_at
        timestamptz revoked_at
    }
    TRANSACTIONS {
        text transaction_id PK
        text transaction_payload
        text merchant_id "generated from payload"
        double_precision model_probability
        double_precision risk_score
        text score_payload
        text evidence_case_id
        timestamptz created_at
        timestamptz updated_at
    }
    EVIDENCE_DRAFTS {
        text case_id PK
        text transaction_id
        text payload
        timestamptz created_at
    }
```

PostgreSQL keeps identifier strings, double-precision score columns, original JSON text, and UTC-aware timestamps. Keeping JSON text preserves each serialized value and supports content verification against SQLite. A stored generated merchant column reads just the merchant ID from the transaction JSON. A composite index on merchant, creation time descending, and transaction ID serves merchant history without changing its tie order. A separate index serves the full queue. Usernames retain case-insensitive uniqueness, and existing session and evidence indexes have PostgreSQL equivalents. Evidence links remain application-enforced because legacy null links and orphan records are representable in SQLite. The migration reports those relationships and preserves them. [Initial Alembic revision](../backend/migrations/versions/0001_initial.py)

The history query projects the transaction ID, event timestamp, and original amount token. The same Python decoding and stable event-time ordering preserve the Phase 4 rule arithmetic. No precomputed variance or window truncation changes decisions. PostgreSQL text cannot contain a literal NUL, so snapshots with unsupported text fail the rehearsal instead of silently rewriting identifiers.

## Engine lifecycle and concurrency

Each configured API process uses one SQLAlchemy engine. Sync FastAPI routes and dependencies run database calls in worker threads. The asynchronous lifespan offloads startup and shutdown database work. Each operation checks out a connection, uses one `engine.begin()` transaction, and returns the connection after commit or rollback. Parameters stay bound. The pool keeps up to five connections, permits five temporary overflow connections, waits up to five seconds for a slot, checks idle connections on checkout, and recycles them after 1,800 seconds. Connection and lock limits are five seconds and the statement limit is 30 seconds. Pool limits multiply with the number of app processes. PostgreSQL reads run at READ COMMITTED. [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html)

- **Scoring.** The primary key and `ON CONFLICT DO NOTHING` pick one persisted score. A later statement in the transaction sees the winning record and the route returns that score or the existing 409. Neither classifier inference nor evidence generation holds a database lock.
- **Evidence.** A row lock on the source serializes draft attempts for the same payment. The store checks the source again before it writes the draft and its link. An exception or rejected association rolls back both steps.
- **Sessions.** Rotation uses a conditional revocation and replacement insert in one transaction. Two requests using the same token cannot both rotate it. PostgreSQL session activity updates are monotonic, and password reset and revocation share a transaction. Authentication already authorized in flight and the separate login credential check and session issuance remain separate concerns.

## Local setup and Alembic

Run these commands in PowerShell 7 from `C:\Sentinel`. Docker Desktop must be running with the Linux engine. The Compose project uses a PostgreSQL 16 image, the dedicated `sentinel_dev` database and user, a named volume, and a health check. The PostgreSQL port is bound to localhost. Use the same development password when reusing the volume. The development image’s bootstrap user owns its database. Use separate migration and least-privilege application roles when preparing a production environment. [Compose configuration](../compose.postgres.yml) · [Docker environment variables](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/)

```powershell
docker version
wsl --status
$env:SENTINEL_DEV_POSTGRES_PASSWORD = Read-Host -MaskInput 'Dedicated development password'
docker compose -f compose.postgres.yml config --quiet
docker compose -f compose.postgres.yml up -d --wait
docker compose -f compose.postgres.yml ps
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-postgres.txt
$uriPassword = [Uri]::EscapeDataString($env:SENTINEL_DEV_POSTGRES_PASSWORD)
$env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel_dev:${uriPassword}@127.0.0.1:55432/sentinel_dev"
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini current
$env:SENTINEL_STORAGE_BACKEND = 'postgresql'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Keep the PostgreSQL connection URL out of source control and terminal output. Use `SENTINEL_DEV_POSTGRES_PORT` and the matching URL port if 55432 is occupied. Remove any synthetic-demo flags for an authenticated PostgreSQL test. Setting `SENTINEL_STORAGE_BACKEND` to `sqlite`, or leaving it unset, uses the original SQLite configuration. An invalid PostgreSQL URL, missing schema, or unavailable database fails rather than switching to SQLite. The demo selects SQLite even when PostgreSQL variables are set.

PostgreSQL revision `0001_initial` and SQLite version 4 describe equivalent business tables. The versions belong to independent histories. Alembic records PostgreSQL history in `public.sentinel_alembic_version`. It applies schema changes only when invoked explicitly. Initial creation fails if existing tables collide and rolls back the whole revision. Never stamp an unknown schema as current. [Alembic transaction integration](https://alembic.sqlalchemy.org/en/latest/cookbook.html)

Run the following in `C:\Sentinel` when stopping the local Compose service. It retains the development volume.

```powershell
docker compose -f compose.postgres.yml stop
```

For a disposable database only, with the destination explicitly verified, the schema rollback command is below. **Downgrading to base drops the Sentinel tables and their data.** It is unnecessary when rolling the application back to SQLite.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini downgrade base
```

## Data copy rehearsal and eventual cutover

Create a consistent SQLite snapshot using SQLite’s backup facility while controlling writes. Copy only an authorized snapshot. Stop destination writers, upgrade an empty PostgreSQL destination through Alembic, and set `SENTINEL_DATABASE_URL` to that separate database. Run the following in `C:\Sentinel`. The snapshot path is an example for a disposable copy.

```powershell
$snapshot = Join-Path $env:TEMP 'sentinel-fictional-v4.sqlite3'
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $snapshot
.\.venv\Scripts\python.exe backend\migrate_sqlite_to_postgres.py --source $snapshot --apply
```

The first command is a dry run. The tool opens the snapshot read-only and checks SQLite integrity, declared foreign keys, migration versions, and payload structure. The write run locks the destination tables against competing writes, checks that all four tables are empty, copies transactions, drafts, and users, and verifies counts and canonical content digests before commit. It advances the user identity sequence without reusing existing IDs. Password hashes move as stored. Session rows are excluded so users sign in again after a cutover. Output contains counts and relationship diagnostics without record contents.

Any failed validation, insert, or verification rolls back the complete destination copy. Keep the verified SQLite backup. Roll back the app by selecting SQLite while the original store is still authoritative. If PostgreSQL has accepted newer writes, reconcile those writes or fix forward before switching back. Never overwrite either database as part of rollback. A production cutover requires its own approval.

## Performance and execution plans

The comparison reused the Phase 4 fixture and scoring handler on Windows build 26200, Python 3.11.15, and an Intel Core i5-13420H with 12 logical processors. SQLite 3.53.1 ran locally, and PostgreSQL 16.16 ran in Docker over the localhost port. Both databases started with the same logical fictional workload spread across 100 merchants. The harness warms each store, measures 12 sequential and six two-worker scores at each size, and separately times history SQL plus fetch. It uses a deterministic model fixture. It does not include HTTP authentication, provision databases during the timed portion, or make production throughput claims.

| Seed rows | Measurement | SQLite median / p95, ms | PostgreSQL median / p95, ms |
| ---: | --- | ---: | ---: |
+| 1,000 | Scoring handler | 40.56 / 49.13 | 29.04 / 51.82 |
| 1,000 | History helper | 6.67 / 9.34 | 7.51 / 12.16 |
| 1,000 | SQL execute + fetch | 0.60 / 1.56 | 3.51 / 20.30 |
| 1,000 | Two-worker scoring | 78.55 / 91.70 | 50.79 / 59.40 |
| 10,000 | Scoring handler | 46.57 / 50.48 | 32.23 / 64.65 |
| 10,000 | History helper | 12.85 / 14.47 | 11.42 / 19.54 |
| 10,000 | SQL execute + fetch | 1.78 / 2.12 | 5.25 / 18.82 |
| 10,000 | Two-worker scoring | 78.34 / 93.36 | 62.69 / 83.90 |
| 100,000 | Scoring handler | 115.49 / 228.19 | 102.31 / 278.89 |
| 100,000 | History helper | 76.29 / 192.33 | 62.55 / 243.54 |
| 100,000 | SQL execute + fetch | 42.02 / 56.36 | 25.67 / 44.15 |
| 100,000 | Two-worker scoring | 184.55 / 204.62 | 139.97 / 141.18 |

The final history selects returned 30, 120, and 1,020 rows from each database. SQLite used an indexed `SEARCH` with no extra database sort. PostgreSQL used a bitmap index scan on `idx_transactions_merchant_history`, a bitmap heap scan for matching rows, and a quicksort for their tie order. Its two-worker workload checked out at most two pool connections and returned both. SQLite traced 15 statements per score including transaction boundaries and pragmas. PostgreSQL issued four application SQL statements per score, excluding driver transaction boundaries and ping, so the counters describe different levels of work. The raw plans and pool measurements are available with the benchmark. [Raw measurements](phase-5-benchmark-results.json) · [Benchmark harness](../backend/benchmarks/storage_comparison.py)

In this run PostgreSQL lowered the serial median at all three sizes, and its serial p95 was higher at all three. Local network and Docker overhead, database caching, sample size, and workload shape affect these figures. PostgreSQL is useful here because independent writes can proceed without SQLite’s single-writer limit. The benchmark is too small to size a production pool or claim a universal latency gain.

To run integration tests and the benchmark, run these commands in `C:\Sentinel` after preparing the disposable development database as above. The test and benchmark harnesses create uniquely named databases on the configured loopback server and drop only those databases when finished.

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'backend')
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:SENTINEL_POSTGRES_TEST_URL = $env:SENTINEL_DATABASE_URL
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_ENABLE_ANTHROPIC = 'false'
$env:SENTINEL_DATABASE_PATH = Join-Path $env:TEMP ('sentinel-test-' + [guid]::NewGuid() + '.sqlite3')
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider backend\tests
.\.venv\Scripts\python.exe backend\benchmarks\storage_comparison.py
```

## Verification

The final backend run passed **114 tests in 97.65 seconds**. It included all 100 previous tests with their assertions intact, 13 tests using real PostgreSQL, and one new storage configuration test. The existing suite verified all 28 API method/path pairs and both OpenAPI fingerprints, Phase 2 atomic writes and rollback, Phase 3 training integrity, and Phase 4 scoring parity. It also exercised authentication, local preview, and the hosted read-only entry point in isolated processes.

PostgreSQL integration checked the following behaviors.

- An unmigrated database remains unavailable. Alembic upgrades, repeat upgrades, downgrades, and upgrades again on disposable databases. An unmanaged table collision leaves the original table and row intact.
- Identical concurrent scores replay the same committed result. Different payloads for the same ID receive the existing conflict. Different IDs complete concurrently. Evidence rollback, stale-source rejection, successful linked drafts, and concurrent regeneration preserve valid records.
- Login, session cookie rotation, logout, duplicate rotation, bounded row lock waits, and pool cleanup passed. Versioned and legacy preview routes passed against PostgreSQL. The synthetic demo storage selection stayed on SQLite.
- The SQLite migration rehearsal copied two fictional transactions, one linked draft, and one user. It preserved the IDs, content, normalized timestamps, password hash, and source bytes, and intentionally excluded one session. A repeat copy refused a populated target. An invalid draft exercised full rollback after the transaction rows had been inserted. A separate command-line smoke test ran the documented dry-run and apply commands on four fictional transactions.

Docker CLI and Linux engine 29.8.0 and Compose 5.5.1 were available after starting Docker Desktop. The container reported healthy on `127.0.0.1:55442`, with its own project and named volume. The native, checksum-verified PostgreSQL 16.16 fallback also passed an Alembic upgrade check before the main verification switched to Docker. Both rehearsal servers were stopped when verification finished. The Compose container and volume were retained. [EDB PostgreSQL binaries](https://www.enterprisedb.com/download-postgresql-binaries?lang=en)

## Frontend and artifact integrity

The frontend Git diff and status were empty at the initial, intermediate, and final checks. The frontend tree stayed `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54`. The checksum across all 39 tracked frontend files stayed `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. All 12 frontend tests and the production build passed in a disposable copy. Vite retained its bundle-size warning. [Checksum procedure](backend-audit.md#15-frontend-freeze-verification)

| File | SHA-256 before and after |
| --- | --- |
| Active `sentinel-lgbm-ulb-v2.pkl` | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active `sentinel-lgbm-ulb-v2.metadata.json` | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy `sentinel_model.pkl` | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source `data/creditcard.csv` | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| Published `docs/metrics.json` | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published `docs/metrics.md` | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |

The Phase 3 candidate remains inactive. There was no commit, push, deployment, production migration, or live demo traffic.

## Files changed

| Files | Responsibility |
| --- | --- |
| [app/storage/__init__.py](../backend/app/storage/__init__.py), [app/storage/postgres.py](../backend/app/storage/postgres.py) | Storage selection, PostgreSQL pooling, queries, and transaction boundaries. |
| [app/config.py](../backend/app/config.py), [app/main.py](../backend/app/main.py), [app/models/db.py](../backend/app/models/db.py) | Backend settings, lifespan offload, shared evidence checks, and SQLite session transactions. |
| [routes_auth.py](../backend/app/api/routes_auth.py), [routes_evidence.py](../backend/app/api/routes_evidence.py), [routes_score.py](../backend/app/api/routes_score.py), [routes_system.py](../backend/app/api/routes_system.py) | Use the selected adapter. |
| [security/dependencies.py](../backend/app/security/dependencies.py), [security/sessions.py](../backend/app/security/sessions.py), [create_admin.py](../backend/create_admin.py), [reset_admin_password.py](../backend/reset_admin_password.py) | Session persistence and administrator commands. |
| [compose.postgres.yml](../compose.postgres.yml), [requirements-postgres.txt](../backend/requirements-postgres.txt), [alembic.ini](../backend/alembic.ini) | Local PostgreSQL service and optional database dependencies. |
| [migrations/env.py](../backend/migrations/env.py), [script.py.mako](../backend/migrations/script.py.mako), [0001_initial.py](../backend/migrations/versions/0001_initial.py) | Versioned PostgreSQL schema tooling and revision. |
| [migrate_sqlite_to_postgres.py](../backend/migrate_sqlite_to_postgres.py), [test_postgres_storage.py](../backend/tests/test_postgres_storage.py) | Explicit copy utility and integration cases. |
| [pg_rehearsal.py](../backend/benchmarks/pg_rehearsal.py), [storage_comparison.py](../backend/benchmarks/storage_comparison.py), [raw benchmark results](phase-5-benchmark-results.json) | Disposable database setup and measured comparison. |

## Limitations and recommended Phase 6

Production is still on the existing deployment. Before a cutover, plan use of dedicated migration and application roles, encrypted connections and backups, and a tested restoration and reconciliation procedure. Rehearse on a sanitized snapshot with representative data and concurrency before enabling authenticated PostgreSQL in any hosted environment. Measure pool saturation, statement and lock timeouts, and capacity under realistic traffic. Add proactive operational metrics before increasing traffic. Evidence links still allow legacy inconsistencies, so inventory and resolve them separately with approval. PostgreSQL delivers row-level write concurrency, while model inference, synchronous evidence drafting, and full per-merchant history can still dominate latency.
