"""Chargeback evidence generation and SQLite retrieval endpoints."""

from fastapi import APIRouter, HTTPException

from app.evidence.agent import EvidenceAgent
from app.models.db import get_evidence, save_evidence
from app.models.schemas import EvidenceRequest, StoredEvidence

router = APIRouter(tags=["evidence"])
agent = EvidenceAgent()


@router.post("/evidence", response_model=StoredEvidence)
def create_evidence(request: EvidenceRequest) -> StoredEvidence:
    """Generate and persist a grounded packet; a human must approve any later submission."""

    packet = agent.draft(request.transaction.model_dump(mode="json", exclude_none=True))
    return save_evidence(packet)


@router.get("/evidence/{case_id}", response_model=StoredEvidence)
def read_evidence(case_id: str) -> StoredEvidence:
    """Retrieve one evidence packet from SQLite."""

    packet = get_evidence(case_id)
    if packet is None:
        raise HTTPException(status_code=404, detail="Evidence draft not found")
    return packet
