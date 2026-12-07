# Sentinel repository release review

Reviewed 7 December 2026. The candidate is ready for a GitHub review branch. Promotion to `main` should wait for remote checks and confirmation that merging will preserve the existing Render deployment.

## Git baseline

- Local `main` is at `d52626a8369d78fd7065a2e2dee256ad966887a8` (`sentinel-phase-4`). GitHub reported `5b45dcdbd8293d05e40e3cc19fb40edf0839c8aa` for `refs/heads/main`, which matches local `origin/main`.
- Local `main` is three commits ahead and zero behind. The repository audit found 25 modified and 100 untracked paths before preparation, with zero staged or deleted paths.
- The preparation adds the API guide and this review, strengthens `.gitignore`, and corrects the README, architecture, engineering report and runbook. The accepted application, dependency locks, releases of the model and data artifacts, and Render configuration retain their reviewed contents. No assets were removed.

## Phase and documentation index

| Phase | Main changes | Record |
| --- | --- | --- |
| 1 | Architecture, risks and the original API contract | [Backend architecture audit](backend-audit.md), included in `54c85ea` |
| 2 | Atomic scoring and evidence writes, concurrency protection and API regression tests | [Backend integrity](phase-2-backend-integrity.md), `54c85ea` |
| 3 | Chronological training partitions, leakage checks and evaluation integrity | [ML correctness](phase-3-ml-correctness.md), `147dd74` |
| 4 | Indexed scoring queries, benchmarks and runtime model consistency | [Backend performance](phase-4-backend-performance.md), `d52626a` |
| 5 | PostgreSQL adapter, Alembic and migration rehearsal | [PostgreSQL integration](phase-5-postgresql.md) |
| 6 | Roles, sessions, privileged operations and security audit events | [Backend security](phase-6-backend-security.md) |
| 7 | Scoped ingestion, batches, signed webhooks and replay handling | [Transaction ingestion](phase-7-transaction-ingestion.md) |
| 8 | Redis quotas and caching, Celery, durable jobs and outbox | [Redis and background processing](phase-8-redis-background-processing.md) |
| 9 | Case workflows, independent review, evidence and investigation audit | [Investigation management](phase-9-investigation-management.md) |
| 10 | Private operations, monitoring, recovery drills and CI | [Production infrastructure](phase-10-production-infrastructure.md) |
| Final security | Python packaging patches, the two frontend dependency updates and private validation | [Final release readiness](final-release-readiness.md) |

The phase reports describe their own checkpoints, so their test counts, database versions and API counts are historical. The [README](../README.md), [architecture](architecture.md), [API guide](api.md), [final engineering report](final-engineering-report.md), [production runbook](production-runbook.md) and [backend interview guide](backend-interview-guide.md) cover the current checkout. The API guide was checked against the generated OpenAPI document and preserves all 40 application operations. The private operations routes stay outside the public schema.

## Proposed contents and exclusions

The release includes application code, tests, migration scripts, public configuration templates, requirements, Compose and Docker build definitions, monitoring dashboards and sanitised benchmark summaries. The benchmark summaries contain aggregate timing and plan data. The tracked notebook has zero cells and zero saved outputs, and is preserved as an existing asset.

The candidate excludes local environment overrides, secrets and credential exports, private databases and backup archives, raw datasets, all model binaries and candidate sidecars, local Docker credentials and overrides, generated browser assets, licensed preview fonts, Node modules, Python environments and caches, and runtime logs. The tracked `.env.example` files use public configuration defaults. Git ignores the corresponding local working paths. The repository keeps published model evaluation summaries, while authenticated infrastructure requires the approved inference files through separate provisioning. GitHub Actions generates a synthetic model fixture only in its clean checkout.

The candidate inventory has 222 files and passed a separate path check for exclusion types. The three unpublished commits also passed a path check for prohibited artifacts. Configuration validation parsed 11 YAML files, resolved the combined Compose configuration, found all seven backend dependency groups, and confirmed a linear five-revision migration chain ending at `0005_cases`. `pip check` passed. The documentation review found all 20 Markdown entry points and no broken relative links.

Gitleaks 8.30.1 reported zero findings in the 222-file candidate and the three unpublished commits in `origin/main..HEAD`. The verified scanner ran locally with redacted output. An intermediate command split the report-path argument and scanned from the repository root. That command was stopped and rerun against the explicit candidate snapshot. The reported results use the scoped runs. [Gitleaks release](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.1)

## Release checks

- Run GitHub Actions on the review branch. Previous local validation covered 202 backend tests, 12 frontend tests, all 40 API operations, visual regression, and the private rehearsal. This repository review checks packaging and configuration without repeating the accepted operational rehearsal.
- Keep the production-dependency audit at zero findings and record the two existing moderate Vitest development-tooling findings. The final security report records the affected versions and the same-major remediation. [Final release readiness](final-release-readiness.md)
- Verify the Render service's linked branch, auto-deploy setting and PR preview settings before publishing or merging to a linked branch. The checked-in Blueprint does not establish the live service setting. Prefer a review branch while those settings are unverified. [Render auto-deploy documentation](https://render.com/docs/deploys#configuring-auto-deploys)
- Review shared files as whole changes. Several files cross phases, including `backend/app/main.py`, `backend/app/models/db.py` and `backend/app/storage/postgres.py`. Storage and migrations, security and service ingestion, jobs, case management, infrastructure, and the final dependency and documentation changes are sensible review groups. Keep the migration chain intact.

No release branch was created. The Git index and commits are unchanged. GitHub, Render, and all existing databases received no writes from this review.

## Complete path inventory

The final workspace has **26 modified**, **102 untracked**, **zero staged** and **zero deleted** paths. Including the proposed untracked files, the candidate differs from GitHub `main` by **114 additions** and **29 modifications**. Each path is listed once under its principal group. Shared changes may span neighboring phases.

In each row the first status is for the working tree against local HEAD. The second status describes the proposed file against GitHub `main`. `??` means untracked, `M` means modified, and `A` means added.

<details>
<summary>Final dependency security (5 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `??` | `A` | `backend/requirements-bootstrap.txt` |
| `M` | `M` | `backend/requirements.txt` |
| `??` | `A` | `docs/final-release-readiness.md` |
| `M` | `M` | `frontend/package-lock.json` |
| `M` | `M` | `frontend/package.json` |

</details>

<details>
<summary>Phase 10 · Infrastructure, telemetry and rehearsal (30 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `??` | `A` | `.github/workflows/ci.yml` |
| `??` | `A` | `Dockerfile.worker` |
| `??` | `A` | `Dockerfile.worker.dockerignore` |
| `??` | `A` | `backend/app/api/routes_operations.py` |
| `??` | `A` | `backend/app/infrastructure/telemetry.py` |
| `M` | `M` | `backend/app/risk/classifier.py` |
| `M` | `M` | `backend/app/risk/rules.py` |
| `??` | `A` | `backend/requirements-load.txt` |
| `??` | `A` | `backend/requirements-observability.txt` |
| `??` | `A` | `backend/scripts/create_ci_model_fixture.py` |
| `??` | `A` | `backend/scripts/load_rehearsal.py` |
| `??` | `A` | `backend/scripts/rehearse_backups.py` |
| `??` | `A` | `backend/scripts/rehearse_failures.py` |
| `??` | `A` | `backend/scripts/seed_load_rehearsal.py` |
| `??` | `A` | `backend/tests/test_operations_phase10.py` |
| `??` | `A` | `compose.observability.yml` |
| `??` | `A` | `docs/phase-10-production-infrastructure.md` |
| `??` | `A` | `infra/New-SentinelRehearsal.ps1` |
| `??` | `A` | `infra/grafana/dashboards/api.json` |
| `??` | `A` | `infra/grafana/dashboards/celery.json` |
| `??` | `A` | `infra/grafana/dashboards/database.json` |
| `??` | `A` | `infra/grafana/dashboards/infrastructure.json` |
| `??` | `A` | `infra/grafana/dashboards/investigations.json` |
| `??` | `A` | `infra/grafana/dashboards/redis.json` |
| `??` | `A` | `infra/grafana/dashboards/scoring.json` |
| `??` | `A` | `infra/grafana/provisioning/dashboards/sentinel.yml` |
| `??` | `A` | `infra/grafana/provisioning/datasources/sentinel.yml` |
| `??` | `A` | `infra/otel-collector.yml` |
| `??` | `A` | `infra/prometheus.yml` |
| `??` | `A` | `infra/tempo.yml` |

</details>

<details>
<summary>Phase 5 · PostgreSQL and migrations (12 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `??` | `A` | `backend/alembic.ini` |
| `??` | `A` | `backend/benchmarks/pg_rehearsal.py` |
| `??` | `A` | `backend/benchmarks/storage_comparison.py` |
| `??` | `A` | `backend/migrate_sqlite_to_postgres.py` |
| `??` | `A` | `backend/migrations/env.py` |
| `??` | `A` | `backend/migrations/script.py.mako` |
| `??` | `A` | `backend/migrations/versions/0001_initial.py` |
| `??` | `A` | `backend/requirements-postgres.txt` |
| `??` | `A` | `backend/tests/test_postgres_storage.py` |
| `??` | `A` | `compose.postgres.yml` |
| `??` | `A` | `docs/phase-5-benchmark-results.json` |
| `??` | `A` | `docs/phase-5-postgresql.md` |

</details>

<details>
<summary>Phase 6 · Sessions, roles and security audit (13 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `M` | `M` | `backend/app/api/routes_auth.py` |
| `??` | `A` | `backend/app/security/admin.py` |
| `??` | `A` | `backend/app/security/audit.py` |
| `M` | `M` | `backend/app/security/csrf.py` |
| `??` | `A` | `backend/app/security/persistence.py` |
| `??` | `A` | `backend/app/security/policy.py` |
| `M` | `M` | `backend/app/security/sessions.py` |
| `M` | `M` | `backend/create_admin.py` |
| `??` | `A` | `backend/manage_security.py` |
| `??` | `A` | `backend/migrations/versions/0002_security.py` |
| `M` | `M` | `backend/reset_admin_password.py` |
| `??` | `A` | `backend/tests/test_security_phase6.py` |
| `??` | `A` | `docs/phase-6-backend-security.md` |

</details>

<details>
<summary>Phase 7 · Service ingestion and webhooks (10 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `??` | `A` | `backend/app/api/routes_ingestion.py` |
| `??` | `A` | `backend/app/ingestion/__init__.py` |
| `??` | `A` | `backend/app/ingestion/credentials.py` |
| `??` | `A` | `backend/app/ingestion/processing.py` |
| `??` | `A` | `backend/app/ingestion/webhook.py` |
| `??` | `A` | `backend/manage_service_credentials.py` |
| `??` | `A` | `backend/migrations/versions/0003_ingestion.py` |
| `??` | `A` | `backend/scripts/simulate_transactions.py` |
| `??` | `A` | `backend/tests/test_ingestion_phase7.py` |
| `??` | `A` | `docs/phase-7-transaction-ingestion.md` |

</details>

<details>
<summary>Phase 8 · Redis, Celery and durable jobs (24 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `??` | `A` | `backend/app/api/routes_jobs.py` |
| `??` | `A` | `backend/app/evidence/drafting.py` |
| `??` | `A` | `backend/app/infrastructure/__init__.py` |
| `??` | `A` | `backend/app/infrastructure/quotas.py` |
| `??` | `A` | `backend/app/infrastructure/redis_support.py` |
| `??` | `A` | `backend/app/infrastructure/report_cache.py` |
| `??` | `A` | `backend/app/job_schema.py` |
| `??` | `A` | `backend/app/jobs/__init__.py` |
| `??` | `A` | `backend/app/jobs/outbox.py` |
| `??` | `A` | `backend/app/jobs/store.py` |
| `??` | `A` | `backend/app/jobs/work.py` |
| `??` | `A` | `backend/app/jobs/worker.py` |
| `M` | `M` | `backend/app/ml/features.py` |
| `M` | `M` | `backend/app/security/rate_limit.py` |
| `??` | `A` | `backend/benchmarks/background_processing.py` |
| `??` | `A` | `backend/benchmarks/background_runtime.py` |
| `??` | `A` | `backend/manage_jobs.py` |
| `??` | `A` | `backend/migrations/versions/0004_jobs.py` |
| `??` | `A` | `backend/requirements-background.txt` |
| `??` | `A` | `backend/requirements-worker-model.txt` |
| `??` | `A` | `backend/tests/test_background_phase8.py` |
| `??` | `A` | `compose.redis.yml` |
| `??` | `A` | `compose.worker.yml` |
| `??` | `A` | `docs/phase-8-redis-background-processing.md` |

</details>

<details>
<summary>Phase 9 · Investigations and review (13 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `??` | `A` | `backend/app/api/routes_cases.py` |
| `??` | `A` | `backend/app/investigation_schema.py` |
| `??` | `A` | `backend/app/investigations/__init__.py` |
| `??` | `A` | `backend/app/investigations/access.py` |
| `??` | `A` | `backend/app/investigations/records.py` |
| `??` | `A` | `backend/app/investigations/schemas.py` |
| `??` | `A` | `backend/app/investigations/workflow.py` |
| `??` | `A` | `backend/benchmarks/investigation_queries.py` |
| `??` | `A` | `backend/manage_cases.py` |
| `??` | `A` | `backend/migrations/versions/0005_cases.py` |
| `??` | `A` | `backend/scripts/simulate_investigation.py` |
| `??` | `A` | `backend/tests/test_investigations_phase9.py` |
| `??` | `A` | `docs/phase-9-investigation-management.md` |

</details>

<details>
<summary>Release documentation and protection (8 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `M` | `M` | `.gitignore` |
| `M` | `M` | `README.md` |
| `??` | `A` | `docs/api.md` |
| `M` | `M` | `docs/architecture.md` |
| `??` | `A` | `docs/backend-interview-guide.md` |
| `??` | `A` | `docs/final-engineering-report.md` |
| `??` | `A` | `docs/final-repository-review.md` |
| `??` | `A` | `docs/production-runbook.md` |

</details>

<details>
<summary>Shared application and regression checks · Phases 5–10 (13 paths)</summary>

| Local | GitHub | Path |
| --- | --- | --- |
| `M` | `M` | `backend/app/api/routes_evidence.py` |
| `M` | `M` | `backend/app/api/routes_metrics.py` |
| `M` | `M` | `backend/app/api/routes_score.py` |
| `M` | `M` | `backend/app/api/routes_system.py` |
| `M` | `M` | `backend/app/config.py` |
| `M` | `M` | `backend/app/evidence/agent.py` |
| `M` | `M` | `backend/app/main.py` |
| `M` | `M` | `backend/app/models/db.py` |
| `M` | `M` | `backend/app/security/dependencies.py` |
| `??` | `A` | `backend/app/storage/__init__.py` |
| `??` | `A` | `backend/app/storage/postgres.py` |
| `M` | `A` | `backend/tests/test_api_compatibility.py` |
| `M` | `A` | `backend/tests/test_scoring_history.py` |

</details>

### Unpublished committed paths with no additional local edits (15)

| GitHub | Path |
| --- | --- |
| `M` | `backend/app/demo.py` |
| `A` | `backend/app/risk/runtime.py` |
| `A` | `backend/benchmarks/scoring.py` |
| `M` | `backend/tests/test_api.py` |
| `A` | `backend/tests/test_ml_integrity.py` |
| `A` | `backend/tests/test_runtime_model.py` |
| `A` | `backend/tests/test_write_integrity.py` |
| `M` | `backend/training/splitting.py` |
| `M` | `backend/training/train.py` |
| `M` | `backend/training/validation.py` |
| `A` | `docs/backend-audit.md` |
| `A` | `docs/phase-2-backend-integrity.md` |
| `A` | `docs/phase-3-ml-correctness.md` |
| `A` | `docs/phase-4-backend-performance.md` |
| `A` | `docs/phase-4-benchmark-results.json` |
