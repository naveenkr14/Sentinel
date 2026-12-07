"""Frozen SQL for SQLite migration 7 and Alembic revision 0004_jobs."""

CREATE_JOB_TABLES = (
    """CREATE TABLE background_jobs (
        id TEXT NOT NULL PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('BATCH', 'EVIDENCE')),
        service_id TEXT REFERENCES service_credentials(id),
        user_id BIGINT REFERENCES users(id),
        idempotency_key_hash TEXT NOT NULL,
        submission_hash TEXT NOT NULL,
        model_config TEXT,
        status TEXT NOT NULL CHECK (status IN
            ('PENDING', 'RUNNING', 'RETRYING', 'SUCCEEDED', 'PARTIALLY_SUCCEEDED', 'FAILED')),
        submitted_at BIGINT NOT NULL,
        started_at BIGINT,
        completed_at BIGINT,
        available_at BIGINT NOT NULL,
        deadline_at BIGINT NOT NULL,
        lease_token TEXT,
        lease_until BIGINT,
        attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
        manual_retries INTEGER NOT NULL DEFAULT 0 CHECK (manual_retries BETWEEN 0 AND 1),
        total INTEGER NOT NULL CHECK (total BETWEEN 1 AND 100),
        processed INTEGER NOT NULL DEFAULT 0 CHECK (processed BETWEEN 0 AND total),
        succeeded INTEGER NOT NULL DEFAULT 0 CHECK (succeeded BETWEEN 0 AND processed),
        error_code TEXT,
        CHECK ((kind = 'BATCH' AND service_id IS NOT NULL AND user_id IS NULL AND model_config IS NOT NULL)
            OR (kind = 'EVIDENCE' AND service_id IS NULL AND user_id IS NOT NULL AND model_config IS NULL)),
        CHECK ((status = 'RUNNING' AND lease_token IS NOT NULL AND lease_until IS NOT NULL)
            OR (status <> 'RUNNING' AND lease_token IS NULL AND lease_until IS NULL)),
        CHECK ((status IN ('SUCCEEDED', 'PARTIALLY_SUCCEEDED', 'FAILED') AND completed_at IS NOT NULL)
            OR (status IN ('PENDING', 'RUNNING', 'RETRYING') AND completed_at IS NULL)),
        UNIQUE (service_id, idempotency_key_hash),
        UNIQUE (user_id, idempotency_key_hash)
    )""",
    """CREATE TABLE background_job_items (
        job_id TEXT NOT NULL REFERENCES background_jobs(id) ON DELETE CASCADE,
        position INTEGER NOT NULL CHECK (position BETWEEN 0 AND 99),
        payload TEXT,
        status_code INTEGER CHECK (status_code IN (200, 404, 409, 422)),
        transaction_id TEXT REFERENCES transactions(transaction_id),
        evidence_case_id TEXT,
        duplicate INTEGER NOT NULL DEFAULT 0 CHECK (duplicate IN (0, 1)),
        error_code TEXT,
        PRIMARY KEY (job_id, position)
    )""",
    """CREATE TABLE background_outbox (
        job_id TEXT NOT NULL PRIMARY KEY REFERENCES background_jobs(id) ON DELETE CASCADE,
        available_at BIGINT NOT NULL,
        claim_token TEXT,
        claim_until BIGINT,
        published_at BIGINT,
        failures INTEGER NOT NULL DEFAULT 0 CHECK (failures >= 0)
    )""",
    "CREATE INDEX idx_background_outbox_due ON background_outbox(available_at, job_id)",
    "CREATE INDEX idx_background_jobs_lease ON background_jobs(status, lease_until, id)",
    "CREATE INDEX idx_background_jobs_deadline ON background_jobs(status, deadline_at, id)",
    "CREATE INDEX idx_background_jobs_cleanup ON background_jobs(completed_at, id)",
)
