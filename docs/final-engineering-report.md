# Sentinel final engineering report

## Scope and outcome

The repository contains an authenticated fraud-review backend, a dashboard and a separate hosted read-only demo. The backend supports verified scoring, synchronous and asynchronous ingestion, evidence drafting, independent investigation approval, operational telemetry and reproducible local recovery tests. The final frontend security update changed the two dependency files and preserved the dashboard and API behavior. [Release-readiness report](final-release-readiness.md)

| Engineering area | What is in the repository |
| --- | --- |
| Data and model | Atomic scoring and evidence, indexed merchant lookups, validated model release and preserved evaluation artifacts. |
| Persistence | SQLite v8, PostgreSQL `0005_cases`, verified copies, and separate disposable backup/restore rehearsal. |
| Security | Opaque sessions, CSRF, five roles, scoped machine keys, HMAC and replay protection, rate limits and environment isolation. |
| Background work | Persistent jobs, transactional outbox, one result per item, bounded retries and restart recovery. |
| Investigations | Per-case permissions, immutable evidence snapshots, independent review, version conflicts and atomic business audit. |
| Operations | Private metrics and readiness, structured logs, optional tracing and a separate Grafana deployment. |

## Deployment assessment

The controlled private staging rehearsal verified failure recovery and database restoration using fictional data. Production approval still depends on the chosen images, infrastructure access controls, longer representative load tests, measured recovery objectives, backup ownership, alerting and live evidence-provider validation. SQLite has a single writer. A full local Compose deployment is one failure domain. PostgreSQL remains authoritative if Redis is unavailable, and its own outage stops durable writes. Transaction history and asynchronous backlog can increase latency.

## Git handoff

Review the accumulated working tree before staging. Existing Phase 5–9 changes remain mixed into the working tree. Stage coherent groups after reviewing the diff. Storage and migrations, authentication and ingestion, background jobs, investigation cases, and observability and operations are sensible boundaries. Preserve the earlier API regressions with their corresponding code. Keep generated model fixtures, local databases, monitor secrets, load credentials and measurement scratch files outside Git.

**Working directory** `C:\Sentinel`. The following commands inspect the handoff.

```powershell
git status --porcelain=v1 --untracked-files=all
git diff --check
git diff HEAD -- frontend render.yaml docs/metrics.json docs/metrics.md
```

The repository review records the exact release inventory and GitHub promotion checks. The runbook covers a future manual rollout. The Phase 10 report has the local measurements. [Repository review](final-repository-review.md) · [Runbook](production-runbook.md) · [Phase 10 report](phase-10-production-infrastructure.md)
