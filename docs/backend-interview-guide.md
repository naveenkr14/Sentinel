# Sentinel backend interview guide

## Tell the story

Sentinel helps a person investigate potentially fraudulent payments. A score is an advisory estimate. A case outcome is a separate decision made by people, with evidence, independent approval and a durable history.

| Technology or pattern | Problem it solves | Trade-off and code |
| --- | --- | --- |
| FastAPI and Pydantic | Typed request contracts and reusable validation. | Validation is separate from authorization and durable writes. [API entry point](../backend/app/main.py) · [Schemas](../backend/app/models/schemas.py) |
| SQLite | Simple local operation without a database server. | One writer, so contention rises under write-heavy workloads. [SQLite adapter](../backend/app/models/db.py) |
| PostgreSQL, SQLAlchemy and Alembic | Row-level concurrency, explicit schema versions and bounded connections. | Adding processes multiplies the connection budget. [PostgreSQL adapter](../backend/app/storage/postgres.py) · [Migrations](../backend/migrations) |
| Idempotent insert | A retry must preserve the original result for one transaction ID. | A different input with that ID is a 409. [Scoring route](../backend/app/api/routes_score.py) |
| LightGBM, feature contract and rules | Combine a bounded model interface with explainable risk signals. | Historical model metrics come from held-out evaluation. Request outcome counts answer a different question. [Classifier](../backend/app/risk/classifier.py) · [Rules](../backend/app/risk/rules.py) |
| Opaque sessions, roles and CSRF | Limit human actions and prevent another page from using a signed-in browser for privileged writes. | Recheck active identity where the privileged write takes place. [Session handling](../backend/app/security/sessions.py) · [Policy](../backend/app/security/policy.py) |
| Scoped API keys and webhook HMAC | Authorize machines and verify signed request bodies. | Keys can be revoked. Timestamps and receipts protect against repeated event processing. [Credentials](../backend/app/ingestion/credentials.py) · [Webhook verification](../backend/app/ingestion/webhook.py) |
| Redis quotas | A per-process limiter cannot enforce a common limit across replicas. | Shared checks fail closed when enabled and Redis is unavailable. [Quota implementation](../backend/app/infrastructure/quotas.py) |
| Redis broker, Celery and outbox | Accept a batch durably, then process it independently. | Delivery can repeat. Unique IDs, a database lease and per-item commits protect business outcomes. [Dispatcher](../backend/app/jobs/outbox.py) · [Worker](../backend/app/jobs/worker.py) |
| Immutable evidence and case versions | A review must remain reconstructable, and concurrent reviewers need one winning update. | New evidence requires a new submission. The mutation and audit append share a commit. [Case workflow](../backend/app/investigations/workflow.py) |
| Prometheus and Grafana | Counters, gauges and histograms show aggregate behavior; dashboards make it readable. | Keep labels bounded and distinguish durable database backlog from transient worker events. [Telemetry](../backend/app/infrastructure/telemetry.py) · [Dashboards](../infra/grafana/dashboards) |
| OpenTelemetry and Tempo | Follow one request through publication and worker execution. | Sampling and export protect the hot path. Traces may be discarded under exporter failure. [Private probes](../backend/app/api/routes_operations.py) |
| Locust and recovery rehearsals | Measure response time and completion independently, and confirm known failure behavior. | Short synthetic tests describe a local workload. [Load runner](../backend/scripts/load_rehearsal.py) · [Recovery drills](../backend/scripts/rehearse_failures.py) |
| GitHub Actions and Docker Compose | Keep dependencies, services and test execution reproducible. | Local workflow validation differs from a remote third-party run. [Workflow](../.github/workflows/ci.yml) · [Compose](../compose.observability.yml) |

## Questions worth practicing

- **Why did HTTP 202 help?** The client can stop waiting once the job commits. Completion still includes queue wait and worker time.
- **What happens after commit and before publish?** The dispatcher reads the durable outbox. If publication repeats, the worker checks the job's lease and processed items.
- **Why keep evidence bytes as well as their hash?** The hash verifies integrity. The bytes let an auditor recover what a reviewer saw.
- **Why do liveness and readiness differ?** An API can still answer while its database, active model or required broker is unavailable.
- **How do you know a backup works?** Restore it into an independent database and verify schema, exact records and relationships.
- **How would you ship a new release?** Verify dependencies and the artifact, rehearse backup and migration, drain work, check readiness and roll out manually under approval.

For executable examples, use the PowerShell commands in the [runbook](production-runbook.md).
