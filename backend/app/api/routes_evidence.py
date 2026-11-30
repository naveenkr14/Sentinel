"""Chargeback evidence generation from persisted backend transactions."""

from fastapi import APIRouter, Depends, HTTPException

from app.evidence.agent import EvidenceAgent
from app.evidence.templates import fallback_packet
from app.config import DEMO_DATA
from app.models.db import DatabaseError, get_evidence, get_transaction, link_evidence, save_evidence
from app.models.schemas import EvidenceRequest, StoredEvidence, transaction_dict
from app.security.csrf import require_csrf
from app.security.dependencies import require_authenticated_user

router = APIRouter(
    tags=["evidence"],
    dependencies=[Depends(require_authenticated_user), Depends(require_csrf)],
)
agent = EvidenceAgent()


@router.post("/evidence", response_model=StoredEvidence)
def create_evidence(request: EvidenceRequest) -> StoredEvidence:
    """Generate evidence only from the persisted transaction identified by the request."""

    try:
        record = get_transaction(request.transaction_id)
        if record is None:
            raise HTTPException(status_code=404, detail="transaction not found")
        if not record.transaction.is_disputed:
            raise HTTPException(status_code=409, detail="evidence requires a disputed transaction")
        source = transaction_dict(record.transaction)
        draft = fallback_packet(source) if DEMO_DATA else agent.draft(source)
        packet = draft.model_copy(
            update={
                "case_id": record.transaction.transaction_id,
                "disposition": "disputed_transaction",
                "decision": record.score.decision,
                "model_probability": record.score.model_probability,
                "risk_score": record.score.risk_score,
                "rule_results": record.score.rules,
                "model_factors": record.score.top_features,
                "model_version": record.score.model_version,
            }
        )
        stored = save_evidence(packet)
        link_evidence(record.transaction.transaction_id, packet.case_id)
        return stored
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/evidence/{case_id}", response_model=StoredEvidence)
def read_evidence(case_id: str) -> StoredEvidence:
    """Retrieve one evidence packet from SQLite."""

    try:
        packet = get_evidence(case_id)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if packet is None:
        raise HTTPException(status_code=404, detail="Evidence draft not found")
    return packet
