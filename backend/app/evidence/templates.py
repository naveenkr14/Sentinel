"""Deterministic, source-only evidence packet fallback."""

from __future__ import annotations

from typing import Any

from app.models.schemas import EvidencePacket


def fallback_packet(source: dict[str, Any]) -> EvidencePacket:
    """Create a packet whose factual values are copied directly from source JSON."""

    case_id = str(source.get("transaction_id", "unidentified-case"))
    allowed_fields = [
        field
        for field in ("transaction_id", "merchant_id", "amount", "currency", "timestamp", "customer_id", "card_id", "device_id", "country", "merchant_country", "mcc", "is_disputed", "Time", *[f"V{i}" for i in range(1, 29)])
        if field in source
    ]
    facts = [{"field": field, "value": str(source[field])} for field in allowed_fields]
    timeline = [{"source_field": "timestamp", "event": str(source["timestamp"])}] if "timestamp" in source else []
    return EvidencePacket(
        case_id=case_id,
        disposition="needs_human_review",
        executive_summary=f"Disputed transaction {case_id} is documented from the supplied transaction fields only.",
        transaction_facts=facts,
        timeline=timeline,
        controls_and_checks=["Source fields copied without enrichment.", "Human approval is required before any submission."],
        recommended_action="Human analyst review required before submission.",
        source_fields_used=allowed_fields,
        grounding_passed=True,
        generated_by="deterministic_fallback",
        human_approval_required=True,
    )
