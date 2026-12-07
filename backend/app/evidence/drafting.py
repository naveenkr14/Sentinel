"""Enrich a grounded draft with the authoritative persisted score."""

from app.evidence.templates import fallback_packet
from app.models.schemas import transaction_dict


def draft_evidence(record, agent, *, demo=False):
    source = transaction_dict(record.transaction)
    draft = fallback_packet(source) if demo else agent.draft(source)
    return draft.model_copy(update={
        "case_id": record.transaction.transaction_id,
        "disposition": "disputed_transaction",
        "decision": record.score.decision,
        "model_probability": record.score.model_probability,
        "risk_score": record.score.risk_score,
        "rule_results": record.score.rules,
        "model_factors": record.score.top_features,
        "model_version": record.score.model_version,
    })
