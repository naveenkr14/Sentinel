# Sentinel Phase 10 · Production infrastructure and engineering validation

## Verified starting point

The Phase 9 baseline passed **192 backend tests in 344.36 seconds** in a disposable copy, including 52 real PostgreSQL cases, nine real Redis cases and the Linux worker crash rehearsal. It contained 40 application API operations. SQLite was v8 and PostgreSQL was at `0005_cases`. No Phase 10 schema expansion was needed.

Git HEAD was `d52626a8369d78fd7065a2e2dee256ad966887a8`. The approved working tree contained 87 modified or untracked files with a sorted status-and-file checksum of `473E34DCD2403EBB3BDFEEFEE15650105F9CA4AB1A0E5B656718B4BB9D2BDCA7`. The previous changes stayed in place. [Phase 9 report](phase-9-investigation-management.md)

## Infrastructure

Minimal mode runs Python, SQLite and the app. Authenticated scoring needs the compatible model. Full mode adds PostgreSQL 16.16, Redis 7.4.9, Celery 5.5.3, a dedicated outbox dispatcher, Prometheus 3.5.1, Grafana 12.3.6, OpenTelemetry Collector 0.140.0 and Tempo 2.9.0. The API and worker share one approved inference release. The overlay reuses the existing Compose services and creates a separate monitoring network and named volumes. Local administrative ports bind to loopback. The API and worker run without root. A short initializer prepares access to the metrics directory.

The previous API health and readiness bodies remain compatible. The new private `/ops/readiness` checks the selected database and schema, the active model, enabled quota and broker endpoints, and recent worker heartbeats. Its dependency check has a 2.5-second response budget. A connection attempt may finish in the worker thread after the HTTP response, bounded by the underlying pool and socket settings. The optional metrics cache and trace exporter do not decide application readiness. Hosted and local preview modes never expose the private operations routes.

## Logging, metrics and tracing

The JSON formatter emits timestamp, severity, service, fixed event type, generated request and correlation IDs, normalized route, response code and duration. Job events carry the opaque job ID across submission, dispatch and execution. Application diagnostics and audit tables remain separate. The formatter ignores arbitrary library messages and exception text when observability is enabled. Uvicorn raw access logging is disabled in this mode.

The protected Prometheus endpoint publishes bounded dimensions. It covers HTTP in-flight traffic and latency, query timings and failures, pool use and timeouts, scoring and rules, Redis operation timing and memory, quotas, job attempts and latency, queue age, outbox size, worker heartbeat, case events and conflicts. Advisory score outcomes are operational counts. They cannot establish fraud-detection accuracy without verified labels.

The Compose deployment shares a Linux PID namespace and a fresh metrics directory across the API, Celery child and dispatcher. Prometheus combines histogram and counter files; live gauges exclude exited processes. An authenticated scrape obtains one authoritative PostgreSQL job snapshot, counts retained jobs by state and reports pending outbox events and the oldest queued job. In a scaled deployment, use separate directories and aggregate per-target counters with PromQL. Choose one database snapshot exporter or de-duplicate its gauges. [Prometheus multiprocess client guidance](https://prometheus.github.io/client_python/multiprocess/)

Seven provisioned Grafana dashboards cover API, database, Redis, Celery, scoring, investigations and infrastructure. Prometheus and Tempo have version-controlled datasources. Grafana is an independent operator interface. [Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/)

The tracing SDK batches export with a bounded in-memory queue and a one-second exporter deadline. Only a validated W3C trace parent is persisted with the existing job submission event. The dispatcher loads it by event ID and forwards a parent in the Celery header. Worker spans can join the submission trace after API or dispatcher restart. Earlier jobs without context start a new trace. No baggage, authorization headers, SQL text, transaction contents or evidence are attached to spans. Parent-based sampling supports cross-process continuity. Strip untrusted trace headers at an external boundary if that traffic is allowed. Exporter outage can lose traces. It does not change the job transaction or disable scoring. [OpenTelemetry exporter specification](https://opentelemetry.io/docs/specs/otel/protocol/exporter/)

## Rehearsal and test methodology

The Locust runner exposes transaction retrieval, individual scoring, synchronous batches, asynchronous submission, status polling, signed webhooks, case reads and case actions. It preserves cookies, CSRF tokens, service scopes, signatures and request quotas. Its strict loopback preflight uses an operator token and a distinct rehearsal identifier. Redirects and environment proxies are disabled. The seed utility accepts an empty disposable database. Workload order in mixed mode uses relative weights of 26, 16, 10, 10, 10, 8, 14 and 6. Expected quota rejections and intentional version/input conflicts have separate counts. Acceptance latency and observed job completion use separate series. [Locust configuration](https://docs.locust.io/en/latest/configuration.html)

### Live mixed load

The tested stack used the approved model, one API process, one Celery child and a dispatcher polling every 500 ms. Each workload used an 8-second warm-up and a 20-second measurement window. The Windows host had 12 logical CPUs and the Linux Docker engine had a 7.58 GiB memory limit. Background completion includes polling delay and some jobs accepted during warm-up. Latency percentiles use Locust's buckets. The observed maximum is listed separately.

| Concurrent users | HTTP requests/s | Transactions completed/s | HTTP median | HTTP p95 | HTTP p99 | Max HTTP | Expected 409 / 429 | Unexpected HTTP errors |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3.20 | 1.75 | 34 ms | 110 ms | 220 ms | 216 ms | 1 / 0 | 0 of 64 |
| 10 | 26.90 | 15.95 | 71 ms | 300 ms | 420 ms | 570 ms | 6 / 0 | 0 of 538 |
| 25 | 33.05 | 19.90 | 450 ms | 1.00 s | 1.30 s | 1.72 s | 9 / 5 | 0 of 661 |

At 25 users, 67 accepted batches had 470 ms median and 810 ms p95 acceptance. Sixty-five observed job completions had 2.90 s median, 10.0 s p95 and 19.0 s p99 latency after acceptance. The longest observed completion took 19.31 s. Given the tail latency on one worker, 25 was the highest tested concurrency. The candidate levels of 50 and 100 remain unmeasured. The Windows Locust process printed a shutdown warning after emitting valid JSON and returned success.

Four steady-window resource samples at 25 users showed API use up to about 128% of one CPU core and 178 MiB at that sample. The worker reached about 527% of one core and 226 MiB at that sample. The sampled queue had up to one pending job and one unpublished event, with the oldest pending job at 0.35 s. Redis reported about 1.45 MB for quotas and 1.91 MB for the broker. The load sampler observed up to two checked-out connections at 25 users and the longer Prometheus observation reached five. Short polling samples can miss transient resource peaks. The queue wait seen by a client also includes how often that client polls. These results characterize this rehearsal workload only.

The Prometheus one-minute window ending with the 25-user measurement estimated **29 ms p95 for quota Redis operations**, **926 ms p95 for wait before a worker claim**, and **242 ms p95 for task execution**. These are histogram estimates from service-side observations. The caller's observed completion includes its own polling schedule.

The storage comparison seeded 1,000, 10,000 and 100,000 rows in each engine, using a constant fixture model to focus on storage and service overhead. It took 12 serial and six two-worker samples at each size. Both engines used the indexed merchant-history path. PostgreSQL combined bitmap index and heap scans, then sorted matching records. Matching rows grew from 30 to 120 and 1,020. Two concurrent scoring writers checked out at most two connections and returned both. Host contention and loopback overhead influence these numbers.

| Stored rows | SQLite merchant read median | PostgreSQL merchant read median | SQLite score median | PostgreSQL score median |
| --- | ---: | ---: | ---: | ---: |
| 1,000 | 20.75 ms | 35.21 ms | 85.06 ms | 124.13 ms |
| 10,000 | 27.69 ms | 19.48 ms | 92.60 ms | 61.18 ms |
| 100,000 | 104.40 ms | 98.80 ms | 149.33 ms | 170.30 ms |

At 100,000 rows, scoring p95 was 286.81 ms on SQLite and 576.40 ms on PostgreSQL. The result supports the earlier indexed lookup and shows how large per-merchant histories still affect response time. These are local timings, separate from live-model HTTP load tests. Earlier investigation plans are described in the [Phase 9 report](phase-9-investigation-management.md).

On the idle fictional load database, the server-side investigation audit page took 0.412 ms, the indexed job lookup 0.135 ms, and the outbox due check 0.089 ms. The last plan filtered through the job-deadline index and returned no pending rows. It does not establish the cost of dispatching a saturated queue.
### Backup and restore

SQLite online backup took **0.138 s**, and a second copy restored the resulting snapshot in **0.063 s**. It preserved committed WAL state while excluding an uncommitted change. PostgreSQL's 59,596-byte custom archive took **0.468 s** to create and **0.771 s** to restore into a different disposable database. Both restorations verified schema and row identities, including one transaction, its draft, the case, snapshot, two reviews and eleven audit events. The rehearsal does not establish production recovery objectives. [SQLite online backup API](https://www.sqlite.org/backup.html) · [PostgreSQL backup tools](https://www.postgresql.org/docs/16/backup-dump.html)

## Engineering validation and rollout

**202 backend tests passed in 164.38 seconds**, including all 192 previous tests and ten new tests, with zero skips. Fifty-four tests used real PostgreSQL and nine used real Redis. The suite exercised a real Linux Celery child crash, redelivery, restart and case evidence linking. The new tests cover the protected scrape, stable labels, structured log redaction, bounded readiness, optional Redis and collector failure, multiprocess metrics, pool exhaustion, trace context across the outbox, provider timeout fallback, and WAL-consistent SQLite restore.

All 40 application operations stayed compatible. The running Linux container reproduced the original route fingerprint `bc2e353527340f947ab5d70606a855d856a1e2740a318bb9f0fab1aa8c104436`. The regression suite also preserved the original component fingerprint and the Phase 7 and 8 route fingerprints. The two new private operations endpoints stay outside the public OpenAPI document.

The full Docker project came up with migration and metric-directory initialization complete. Its live rehearsal stopped the worker and dispatcher, accepted a durable batch, restarted the API, and completed the same job after both services returned. Replaying the transaction returned its committed score. Prometheus scraped successfully, Grafana showed all seven provisioned dashboards, and Tempo returned a single trace containing HTTP, publication and worker spans. The rehearsal also verified webhook replay, PostgreSQL loss with healthy liveness and failed readiness, Redis quota outage with a controlled 503, and successful scoring during an actual collector stop.

GitHub Actions defines Python checks with isolated PostgreSQL and Redis, Linux worker coverage with a synthetic CI-only model, advisory audits and frontend verification in a copied directory. The workflow and its generated test artifact were checked locally. GitHub did not execute the new workflow remotely during this task. No workflow deploys.

### Security review

The regression suite exercises session revocation, scoped key rotation, webhook signing and replay, idempotent scores, Celery recovery, per-case access, independent review, immutable evidence and demo isolation. Private operations probes require an independent token. Telemetry tests use synthetic private markers served as input so the emitted logs, metrics and spans can be checked for leakage.

| Finding | Severity or impact | Status |
| --- | --- | --- |
| Frozen frontend dependency tree | npm marked `source-map-js` and `vite` high. | The copied frontend was audited. Assess which code is shipped or exposed and obtain separate approval for dependency updates. [source-map-js advisory](https://github.com/advisories/GHSA-68fv-2mgg-jv7q) · [Vite development-server advisories](https://github.com/vitejs/vite/security/advisories) |
| Installed local Python environment | pip-audit found nine advisories across `certifi 2026.7.22`, `pip 24.0` and `setuptools 79.0.1`. | Review patch levels in the selected release image. The scan describes the local dependency inventory. Registry and operating-system image scanning remain deployment gates. |
| Single infrastructure host | Moderate availability risk. | Backups and restarts were tested on disposable data. Production capacity and recovery objectives remain unverified. |
| Trace and log retention | Moderate operational exposure if monitoring is shared beyond its intended operators. | Loopback/admin controls are in place for the rehearsal. Production still needs network isolation, approved retention and TLS. |
| Live evidence provider and stricter score thresholds | Release limits. | Provider timeouts used a controlled stub and grounded fallback. The active threshold policy was preserved. |

The [runbook](production-runbook.md) covers empty rehearsal setup, load, backups, rollout sequencing, secrets and rollback. The [engineering report](final-engineering-report.md) records overall readiness and staging guidance.

### Frontend, model and deployment integrity

Frontend Git status and diff stayed empty at the baseline and milestone checks. The frontend tree stayed `1e94ab577dbd9ffac22c798e94d8d6f5447c0c54`. The combined SHA-256 across 39 tracked files stayed `E11BFB77EBC48B81310194C1C5E045D0A70A5E9E52E2FCF7956AB0972CB268DD`. All 12 existing tests and the production build passed in a disposable copy. Vite reported the existing bundle-size warning.

| File | Before and after SHA-256 |
| --- | --- |
| Active model | `0928AC7020511B7661D7A1D8E32AA9CAECC112D568805F80D08CFE5D7592A348` |
| Active metadata | `92E66E3867C8373EDD3A5DE7F437392C3D7581075FDDC32F66ED0CEC4D4B50B7` |
| Legacy model | `9A787D7D6BC0FD7DCFF1027A71DEDB8A71096113BF87A39EC65F746BE42E2A02` |
| Source dataset | `76274B691B16A6C49D3F159C883398E03CCD6D1EE12D9D8EE38F4B4B98551A89` |
| Published metrics JSON | `BA39157398682CCA7179E98716E23AAAE5BD609295E0E9162FB3D8ADBA83EE77` |
| Published metrics Markdown | `A96EBBFEE40786160BCC4E02172CF87EDD5E2CF489C006EBE329E1061BA761A1` |
| Render configuration | `E6341A602624ECC5D62472E406752812E4BCF055C8532907F98B944E2A9F64BD` |

Git HEAD stayed at the starting commit. The workspace changes were left uncommitted and the public Render deployment and existing databases were outside the rehearsal.

## File map

Phase 10 added 29 files and edited 24 existing files, including files already modified in earlier phases.

| Area | Phase 10 additions and changes |
| --- | --- |
| Application | [Telemetry](../backend/app/infrastructure/telemetry.py), [private operations routes](../backend/app/api/routes_operations.py), [API lifecycle](../backend/app/main.py), existing database, scoring, authentication, ingestion, investigation and worker instrumentation |
| Infrastructure | [Compose overlay](../compose.observability.yml), [worker image](../Dockerfile.worker), [provisioning and dashboards](../infra/grafana), [Prometheus](../infra/prometheus.yml), [Collector](../infra/otel-collector.yml), [Tempo](../infra/tempo.yml) |
| Rehearsals | [Load runner](../backend/scripts/load_rehearsal.py), [seeder](../backend/scripts/seed_load_rehearsal.py), [failure drills](../backend/scripts/rehearse_failures.py), [backup and restore](../backend/scripts/rehearse_backups.py) |
| Validation | [Operational tests](../backend/tests/test_operations_phase10.py), [CI fixture](../backend/scripts/create_ci_model_fixture.py), [CI](../.github/workflows/ci.yml), [observability packages](../backend/requirements-observability.txt), [load packages](../backend/requirements-load.txt) |
| Existing paths edited for instrumentation | `backend/app/main.py`, `backend/app/api/routes_auth.py`, `backend/app/api/routes_score.py`, `backend/app/evidence/agent.py`, `backend/app/infrastructure/quotas.py`, `backend/app/infrastructure/redis_support.py`, `backend/app/infrastructure/report_cache.py`, `backend/app/ingestion/credentials.py`, `backend/app/ingestion/webhook.py`, `backend/app/investigations/workflow.py`, `backend/app/jobs/outbox.py`, `backend/app/jobs/store.py`, `backend/app/jobs/worker.py`, `backend/app/models/db.py`, `backend/app/risk/classifier.py`, `backend/app/risk/rules.py`, `backend/app/security/dependencies.py`, `backend/app/security/persistence.py`, `backend/app/storage/postgres.py` |
| Other existing paths edited | `README.md`, `docs/architecture.md`, `Dockerfile.worker`, `Dockerfile.worker.dockerignore`, `backend/tests/test_api_compatibility.py` |
