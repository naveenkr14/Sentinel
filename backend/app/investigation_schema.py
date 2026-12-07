"""Frozen table definitions shared by SQLite v8 and PostgreSQL 0005_cases."""

CASE_TABLES = (
    "investigation_cases", "investigation_transactions", "investigation_notes",
    "investigation_evidence", "investigation_reviews", "investigation_review_evidence", "investigation_events",
)

CREATE_CASE_TABLES = (
    """CREATE TABLE investigation_cases (
        id TEXT NOT NULL PRIMARY KEY,
        primary_transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
        title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 160),
        reason TEXT NOT NULL CHECK (length(reason) BETWEEN 1 AND 2000),
        priority TEXT NOT NULL CHECK (priority IN ('LOW', 'NORMAL', 'HIGH', 'URGENT')),
        status TEXT NOT NULL CHECK (status IN ('OPEN', 'ASSIGNED', 'IN_PROGRESS', 'PENDING_REVIEW', 'APPROVED', 'RESOLVED')),
        created_by BIGINT NOT NULL REFERENCES users(id),
        assigned_to BIGINT REFERENCES users(id),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 1),
        resolved_at TEXT,
        resolution TEXT CHECK (resolution IN ('CONFIRMED_FRAUD', 'FALSE_POSITIVE', 'INSUFFICIENT_EVIDENCE')),
        resolution_rationale TEXT,
        resolved_by BIGINT REFERENCES users(id),
        resolution_review_version INTEGER,
        CHECK ((status = 'OPEN') = (assigned_to IS NULL)),
        CHECK ((status = 'RESOLVED' AND resolved_at IS NOT NULL AND resolution IS NOT NULL
                    AND resolution_rationale IS NOT NULL AND resolved_by IS NOT NULL AND resolution_review_version IS NOT NULL)
            OR (status <> 'RESOLVED' AND resolved_at IS NULL AND resolution IS NULL
                    AND resolution_rationale IS NULL AND resolved_by IS NULL AND resolution_review_version IS NULL))
    )""",
    """CREATE UNIQUE INDEX uq_investigation_active_primary ON investigation_cases(primary_transaction_id)
        WHERE status <> 'RESOLVED'""",
    "CREATE INDEX idx_investigations_primary ON investigation_cases(primary_transaction_id, id)",
    "CREATE INDEX idx_investigations_created ON investigation_cases(created_at DESC, id DESC)",
    "CREATE INDEX idx_investigations_status ON investigation_cases(status, created_at DESC, id DESC)",
    "CREATE INDEX idx_investigations_creator ON investigation_cases(created_by, created_at DESC, id DESC)",
    "CREATE INDEX idx_investigations_assignee ON investigation_cases(assigned_to, created_at DESC, id DESC)",
    """CREATE TABLE investigation_transactions (
        case_id TEXT NOT NULL REFERENCES investigation_cases(id),
        transaction_id TEXT NOT NULL REFERENCES transactions(transaction_id),
        PRIMARY KEY (case_id, transaction_id)
    )""",
    """CREATE TABLE investigation_notes (
        id TEXT NOT NULL PRIMARY KEY,
        case_id TEXT NOT NULL REFERENCES investigation_cases(id),
        author_id BIGINT NOT NULL REFERENCES users(id),
        created_at TEXT NOT NULL,
        content TEXT NOT NULL CHECK (length(content) BETWEEN 1 AND 4000)
    )""",
    """CREATE TABLE investigation_evidence (
        id TEXT NOT NULL PRIMARY KEY,
        case_id TEXT NOT NULL,
        transaction_id TEXT NOT NULL,
        source_draft_id TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        linked_at TEXT NOT NULL,
        linked_by BIGINT NOT NULL REFERENCES users(id),
        snapshot_sha256 TEXT NOT NULL CHECK (length(snapshot_sha256) = 64),
        packet TEXT NOT NULL,
        FOREIGN KEY (case_id, transaction_id) REFERENCES investigation_transactions(case_id, transaction_id),
        UNIQUE (case_id, id),
        UNIQUE (case_id, source_draft_id, generated_at, snapshot_sha256)
    )""",
    """CREATE TABLE investigation_reviews (
        case_id TEXT NOT NULL REFERENCES investigation_cases(id),
        submitted_version INTEGER NOT NULL CHECK (submitted_version >= 2),
        submitted_by BIGINT NOT NULL REFERENCES users(id),
        submitted_at TEXT NOT NULL,
        findings TEXT NOT NULL CHECK (length(findings) BETWEEN 1 AND 4000),
        rationale TEXT NOT NULL CHECK (length(rationale) BETWEEN 1 AND 2000),
        proposed_resolution TEXT NOT NULL CHECK
            (proposed_resolution IN ('CONFIRMED_FRAUD', 'FALSE_POSITIVE', 'INSUFFICIENT_EVIDENCE')),
        reviewer_id BIGINT REFERENCES users(id),
        reviewed_at TEXT,
        review_decision TEXT CHECK (review_decision IN ('APPROVE', 'REQUEST_CHANGES')),
        review_rationale TEXT,
        decision_version INTEGER,
        PRIMARY KEY (case_id, submitted_version),
        CHECK (reviewer_id IS NULL OR reviewer_id <> submitted_by),
        CHECK ((review_decision IS NULL AND reviewer_id IS NULL AND reviewed_at IS NULL
                    AND review_rationale IS NULL AND decision_version IS NULL)
            OR (review_decision IS NOT NULL AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL
                    AND review_rationale IS NOT NULL AND decision_version = submitted_version + 1
                    AND decision_version IS NOT NULL))
    )""",
    """CREATE TABLE investigation_review_evidence (
        case_id TEXT NOT NULL,
        submitted_version INTEGER NOT NULL,
        evidence_id TEXT NOT NULL,
        PRIMARY KEY (case_id, submitted_version, evidence_id),
        FOREIGN KEY (case_id, submitted_version) REFERENCES investigation_reviews(case_id, submitted_version),
        FOREIGN KEY (case_id, evidence_id) REFERENCES investigation_evidence(case_id, id)
    )""",
    """CREATE TABLE investigation_events (
        id TEXT NOT NULL PRIMARY KEY,
        case_id TEXT NOT NULL REFERENCES investigation_cases(id),
        version INTEGER NOT NULL CHECK (version >= 1),
        event_type TEXT NOT NULL,
        actor_id BIGINT NOT NULL REFERENCES users(id),
        actor_role TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        previous_status TEXT,
        new_status TEXT NOT NULL,
        request_id TEXT NOT NULL,
        rationale TEXT,
        metadata TEXT NOT NULL,
        note_id TEXT REFERENCES investigation_notes(id),
        UNIQUE (case_id, version)
    )""",
)

APPEND_ONLY_TABLES = ("investigation_notes", "investigation_evidence",
                      "investigation_review_evidence", "investigation_events")

REVIEW_CAN_BE_DECIDED = """OLD.review_decision IS NULL AND NEW.review_decision IS NOT NULL
    AND OLD.case_id = NEW.case_id AND OLD.submitted_version = NEW.submitted_version
    AND OLD.submitted_by = NEW.submitted_by AND OLD.submitted_at = NEW.submitted_at
    AND OLD.findings = NEW.findings AND OLD.rationale = NEW.rationale
    AND OLD.proposed_resolution = NEW.proposed_resolution"""
