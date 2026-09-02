"""Small SQLite persistence layer with no external database service."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.config import DATABASE_PATH
from app.models.schemas import EvidencePacket, StoredEvidence


def init_db(path: Path = DATABASE_PATH) -> None:
    """Create the evidence table if it does not exist."""

    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS evidence_drafts (
                case_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )


def save_evidence(packet: EvidencePacket, path: Path = DATABASE_PATH) -> StoredEvidence:
    """Upsert a packet and return the stored representation."""

    init_db(path)
    created_at = datetime.now(UTC)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT OR REPLACE INTO evidence_drafts(case_id, payload, created_at) VALUES (?, ?, ?)",
            (packet.case_id, packet.model_dump_json(), created_at.isoformat()),
        )
    return StoredEvidence(packet=packet, created_at=created_at)


def get_evidence(case_id: str, path: Path = DATABASE_PATH) -> StoredEvidence | None:
    """Retrieve one evidence packet by case ID."""

    init_db(path)
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT payload, created_at FROM evidence_drafts WHERE case_id = ?", (case_id,)
        ).fetchone()
    if row is None:
        return None
    return StoredEvidence(
        packet=EvidencePacket.model_validate(json.loads(row[0])),
        created_at=datetime.fromisoformat(row[1]),
    )
