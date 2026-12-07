"""Chargeback evidence generation from persisted backend transactions."""

from fastapi import APIRouter, Depends, HTTPException

from app.evidence.agent import EvidenceAgent
from app.evidence.drafting import draft_evidence
from app.config import DEMO_DATA
from app.storage import DatabaseError, get_evidence, get_transaction, save_evidence
from app.models.schemas import EvidenceRequest, StoredEvidence
from app.security.csrf import require_csrf
from app.security.dependencies import require_permission
from app.security.policy import EVIDENCE_GENERATE, EVIDENCE_READ

router = APIRouter(tags=["evidence"])
agent = EvidenceAgent()


@router.post("/evidence", response_model=StoredEvidence,
             dependencies=[Depends(require_permission(EVIDENCE_GENERATE)), Depends(require_csrf)])
def create_evidence(request: EvidenceRequest) -> StoredEvidence:
    """Generate evidence only from the persisted transaction identified by the request."""

    try:
        record = get_transaction(request.transaction_id)
        if record is None:
            raise HTTPException(status_code=404, detail="transaction not found")
        if not record.transaction.is_disputed:
            raise HTTPException(status_code=409, detail="evidence requires a disputed transaction")
        return save_evidence(draft_evidence(record, agent, demo=DEMO_DATA), source=record)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/evidence/{case_id}", response_model=StoredEvidence, dependencies=[Depends(require_permission(EVIDENCE_READ))])
def read_evidence(case_id: str) -> StoredEvidence:
    """Retrieve one evidence packet from SQLite."""

    try:
        packet = get_evidence(case_id)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if packet is None:
        raise HTTPException(status_code=404, detail="Evidence draft not found")
    return packet
