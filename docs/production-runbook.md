# Sentinel operations and deployment runbook

## Full local infrastructure

Run these commands from the repository root in PowerShell 7 with Docker Desktop set to Linux containers. Minimal SQLite mode needs no Docker services. The full configuration needs an approved `sentinel-lgbm-ulb-v2.pkl` and `sentinel-lgbm-ulb-v2.metadata.json` in `backend\artifacts`. Provide that pair separately from the Git checkout. CI builds its own synthetic fixture in a clean checkout. The rehearsal setup creates a fresh project and stores generated passwords and tokens in a private temporary directory.

```powershell
. .\infra\New-SentinelRehearsal.ps1
$env:PYTHONPATH = Join-Path (Get-Location) 'backend'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
.\.venv\Scripts\python.exe -m pip --isolated --disable-pip-version-check install --only-binary=:all: --require-hashes --no-deps -r backend\requirements-bootstrap.txt
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt -r backend\requirements-postgres.txt -r backend\requirements-background.txt -r backend\requirements-observability.txt -r backend\requirements-load.txt -c backend\requirements-worker-model.txt
docker compose @SentinelCompose build api
docker compose @SentinelCompose up -d --no-build --wait --wait-timeout 90
docker compose @SentinelCompose ps
$ops = @{ Authorization = "Bearer $($env:SENTINEL_OPS_TOKEN)" }
Invoke-RestMethod 'http://127.0.0.1:18000/ops/readiness' -Headers $ops
```

API liveness uses `/api/v1/system/health`. Existing scoring readiness uses `/api/v1/system/readiness`. The protected `/ops/readiness` includes configured Redis and worker checks. Prometheus scrapes `/ops/metrics`. Prometheus is available on [localhost port 19090](http://127.0.0.1:19090/) and Grafana on [localhost port 13000](http://127.0.0.1:13000/). Use the private generated file for the Grafana password. Collector and Tempo ports are internal.

## Fictional load, recovery and restore

**Working directory** `C:\Sentinel` in the same rehearsal shell. Seed before using the database. The generated load fixture contains temporary credentials. Keep it out of Git and away from production systems.

```powershell
$env:SENTINEL_STORAGE_BACKEND = 'postgresql'
$env:SENTINEL_ENABLE_INVESTIGATIONS = '1'
$env:SENTINEL_HOSTED_DEMO = '0'
$env:SENTINEL_LOCAL_PREVIEW = '0'
$fixtures = Join-Path $SentinelRehearsalPath 'load-fixtures.json'
.\.venv\Scripts\python.exe backend\scripts\seed_load_rehearsal.py --users 26 --output $fixtures
foreach ($users in 1,10,25) {
    .\.venv\Scripts\python.exe backend\scripts\load_rehearsal.py --fixtures $fixtures --users $users --warmup 8 --seconds 20 --workload mixed --compose-project $SentinelProject
    if ($LASTEXITCODE) { throw "Load rehearsal reported failures at $users users" }
}
.\.venv\Scripts\python.exe backend\scripts\rehearse_failures.py --fixtures $fixtures --compose-project $SentinelProject --grafana-password-file $env:SENTINEL_GRAFANA_PASSWORD_PATH
$env:SENTINEL_POSTGRES_TEST_URL = $env:SENTINEL_DATABASE_URL
.\.venv\Scripts\python.exe backend\scripts\rehearse_backups.py --postgres-container "$SentinelProject-postgres-1"
.\.venv\Scripts\python.exe backend\benchmarks\storage_comparison.py --sizes 1000 10000 100000 --samples 12 --parallel 6
```

The backup rehearsal uses SQLite's online backup API against a WAL database, checks integrity and foreign keys, and compares source and restored rows. PostgreSQL uses a version-matched `pg_dump` and `pg_restore` in separate disposable databases. For real backups, encrypt archives, follow the approved retention policy, and verify a separate restore before relying on an archive.

**Working directory** `C:\Sentinel`. If an administrator has created separate libpq services for the authorized source and an empty restore target, the native commands below keep credentials out of the arguments. Configure the libpq password file with the platform's secret management and file permissions.

```powershell
$env:PGSERVICEFILE = Read-Host 'Path to the private libpq service configuration'
$archive = Join-Path $SentinelRehearsalPath 'authorized-backup.dump'
pg_dump --dbname 'service=sentinel_backup_source' --format custom --no-owner --no-privileges --file $archive
if ($LASTEXITCODE) { throw 'Backup failed' }
pg_restore --dbname 'service=sentinel_disposable_restore' --exit-on-error --single-transaction --no-owner --no-privileges $archive
if ($LASTEXITCODE) { throw 'Restore failed' }
psql --dbname 'service=sentinel_disposable_restore' -c 'TABLE public.sentinel_alembic_version;'
```

## Reproduce automated checks

**Working directory** `C:\Sentinel`. Use the running rehearsal stack and an approved local model artifact. Hosted CI uses a synthetic fixture in its ephemeral checkout.

```powershell
docker build -t sentinel-background:phase8 -f Dockerfile.worker .
$env:SENTINEL_POSTGRES_TEST_URL = $env:SENTINEL_DATABASE_URL
$env:SENTINEL_QUOTA_REDIS_TEST_URL = "redis://:$($env:SENTINEL_DEV_QUOTA_PASSWORD)@127.0.0.1:57379/0"
$env:SENTINEL_CACHE_REDIS_TEST_URL = "redis://:$($env:SENTINEL_DEV_CACHE_PASSWORD)@127.0.0.1:57380/0"
$env:SENTINEL_BROKER_REDIS_TEST_URL = "redis://:$($env:SENTINEL_DEV_BROKER_PASSWORD)@127.0.0.1:57381/0"
$env:SENTINEL_TEST_DOCKER_NETWORK = "$($SentinelProject)_default"
$env:SENTINEL_STORAGE_BACKEND = 'sqlite'
$env:SENTINEL_ENABLE_OBSERVABILITY = '0'
$env:SENTINEL_ENABLE_INVESTIGATIONS = '0'
$env:SENTINEL_DATABASE_PATH = Join-Path $SentinelRehearsalPath 'pytest.sqlite3'
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q backend\tests
$frontendCopy = Join-Path $SentinelRehearsalPath 'frontend-check'
git ls-files -- frontend | ForEach-Object {
    $relativePath = $_ -replace '^frontend/', ''
    $destination = Join-Path $frontendCopy $relativePath
    $null = New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force
    Copy-Item -LiteralPath $_ -Destination $destination
}
Push-Location $frontendCopy
try {
    npm ci
    if ($LASTEXITCODE) { throw 'Frontend installation failed' }
    npm test
    if ($LASTEXITCODE) { throw 'Frontend tests failed' }
    npm run build
    if ($LASTEXITCODE) { throw 'Frontend build failed' }
} finally {
    Pop-Location
}
docker compose @SentinelCompose stop
```

## Future authenticated deployment

1. Review dependency and image advisories. Pin approved builds and provision the same verified inference release in the API and worker. Review the public demo's linked branch and Render auto-deploy settings before publishing changes to GitHub. [Render deploy settings](https://render.com/docs/deploys#configuring-auto-deploys)
2. Give PostgreSQL, the Redis quota server, and the persistent non-evicting Redis broker private endpoints. Keep the full stack out of the hosted demo environment. Use TLS for external connections, secure session cookies, reviewed CORS origins, and explicit trusted proxies.
3. Store database credentials, service keys, HMAC secrets, Redis quota salt, monitoring tokens and Grafana passwords in a secret manager. Block public access to `/ops`, Grafana, Prometheus, and trace receivers at the proxy.
4. Back up the database and run a test restore. Use a dedicated migration role to apply the approved schema, currently `0005_cases`. Start the API, then the worker and dispatcher. Enable `SENTINEL_ENABLE_OBSERVABILITY=1` and optionally `SENTINEL_ENABLE_TRACING=1` with a private `SENTINEL_OTLP_TRACES_ENDPOINT`. Configure the monitoring credential using `SENTINEL_OPS_TOKEN_FILE`.
5. Check liveness, readiness, aged pending jobs and a fictional end-to-end workflow. Establish backup schedules, alert ownership and a rollback rehearsal before enabling real traffic.

Each API process and worker child owns a connection pool. The local overlay allows up to six connections per API process and two per worker child or dispatcher. Reserve room for PostgreSQL maintenance and backups. For horizontal scaling, isolate multiprocess files per monitoring target, scrape each target separately, and aggregate counters in Prometheus. Use one authoritative backlog gauge per database.

For rollback, close admissions and drain accepted work while the compatible worker release is available. Retain PostgreSQL job and outbox state. Stop the isolated overlay with `docker compose @SentinelCompose stop`. The volumes stay available. A database change requires a separately authorized plan and a validated restore to another database.
