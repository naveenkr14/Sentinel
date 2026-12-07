param(
    [ValidatePattern('^sentinel-p10-[a-z0-9-]{1,32}$')]
    [string]$ProjectName = ('sentinel-p10-' + [guid]::NewGuid().ToString('N').Substring(0,12)),
    [ValidateRange(1024,65535)]
    [int]$PostgresPort = 55444
)

$SentinelRehearsalPath = Join-Path $env:TEMP $ProjectName
if (Test-Path -LiteralPath $SentinelRehearsalPath) {
    throw 'Use a fresh project name to avoid changing a previous rehearsal.'
}
$null = New-Item -ItemType Directory -Path $SentinelRehearsalPath

function New-SentinelSecret {
    [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
}

$env:SENTINEL_DEV_POSTGRES_PORT = [string]$PostgresPort
$env:SENTINEL_DEV_QUOTA_PORT = '57379'
$env:SENTINEL_DEV_CACHE_PORT = '57380'
$env:SENTINEL_DEV_BROKER_PORT = '57381'
$env:SENTINEL_DEV_POSTGRES_PASSWORD = New-SentinelSecret
$env:SENTINEL_DEV_QUOTA_PASSWORD = New-SentinelSecret
$env:SENTINEL_DEV_CACHE_PASSWORD = New-SentinelSecret
$env:SENTINEL_DEV_BROKER_PASSWORD = New-SentinelSecret
$env:SENTINEL_QUOTA_KEY_SECRET = New-SentinelSecret
$env:SENTINEL_WEBHOOK_SECRETS = @{ fictional = (New-SentinelSecret) } | ConvertTo-Json -Compress
$env:SENTINEL_INFRA_NAMESPACE = $ProjectName
$env:SENTINEL_REHEARSAL_ID = [guid]::NewGuid().ToString('N')
$env:SENTINEL_METRICS_RUN = 'run-' + $env:SENTINEL_REHEARSAL_ID
$env:SENTINEL_WORKER_DATABASE_URL = "postgresql+psycopg://sentinel_dev:$($env:SENTINEL_DEV_POSTGRES_PASSWORD)@postgres:5432/sentinel_dev"
$env:SENTINEL_DATABASE_URL = "postgresql+psycopg://sentinel_dev:$($env:SENTINEL_DEV_POSTGRES_PASSWORD)@127.0.0.1:${PostgresPort}/sentinel_dev"
$env:SENTINEL_OPS_TOKEN_PATH = Join-Path $SentinelRehearsalPath 'ops.secret'
$env:SENTINEL_GRAFANA_PASSWORD_PATH = Join-Path $SentinelRehearsalPath 'grafana.secret'
$env:SENTINEL_OPS_TOKEN = New-SentinelSecret
[IO.File]::WriteAllText($env:SENTINEL_OPS_TOKEN_PATH, $env:SENTINEL_OPS_TOKEN)
[IO.File]::WriteAllText($env:SENTINEL_GRAFANA_PASSWORD_PATH, (New-SentinelSecret))

$SentinelProject = $ProjectName
$SentinelCompose = @('-p', $SentinelProject, '-f', 'compose.postgres.yml', '-f', 'compose.redis.yml',
                     '-f', 'compose.worker.yml', '-f', 'compose.observability.yml')
Write-Output "Prepared an isolated rehearsal named $SentinelProject. Keep its temporary secret files private."
