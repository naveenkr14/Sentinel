"""Strictly grounded Anthropic evidence drafter with validation and fallback."""

from __future__ import annotations

import json
import os
from typing import Any

from app.config import ANTHROPIC_MAX_TOKENS, ANTHROPIC_MODEL
from app.evidence.templates import fallback_packet
from app.infrastructure import telemetry
from app.models.schemas import EvidencePacket

SYSTEM_PROMPT = """You draft chargeback evidence for a human analyst. Defense-only: never submit a dispute or take an account action.
Use ONLY facts and values present in the supplied transaction JSON. Do not infer identity, authorization, delivery, intent, dates, policy violations, or outcomes. Do not use outside knowledge. Every transaction_facts item must have field and value copied verbatim from an input field. Every timeline item must have source_field and event copied verbatim from an input field. source_fields_used must contain only input JSON keys. If a fact is absent, omit it. Return JSON only with keys matching the requested schema; set human_approval_required to true and grounding_passed to true only when every factual item is source-backed."""

LLM_ALLOWED_FIELDS = {
    "transaction_id",
    "merchant_id",
    "amount",
    "currency",
    "timestamp",
    "country",
    "merchant_country",
    "mcc",
    "is_disputed",
    "Time",
    *{f"V{i}" for i in range(1, 29)},
}


def _redact_for_llm(source: dict[str, Any]) -> dict[str, Any]:
    """Keep customer, card, and device identifiers out of external AI requests."""

    return {key: value for key, value in source.items() if key in LLM_ALLOWED_FIELDS}


def _validate_grounding(packet: EvidencePacket, source: dict[str, Any]) -> None:
    """Reject packets containing unknown source fields or mismatched factual values."""

    source_keys = set(source)
    if not packet.human_approval_required or not packet.grounding_passed:
        raise ValueError("packet must require human approval and assert grounding")
    if any(field not in source_keys for field in packet.source_fields_used):
        raise ValueError("packet cites a field absent from source")
    for fact in packet.transaction_facts:
        field = fact.get("field")
        if field not in source_keys or fact.get("value") != str(source[field]):
            raise ValueError("transaction fact is not an exact source value")
    for event in packet.timeline:
        field = event.get("source_field")
        if field not in source_keys or event.get("event") != str(source[field]):
            raise ValueError("timeline event is not an exact source value")
    cited = {fact["field"] for fact in packet.transaction_facts} | {event["source_field"] for event in packet.timeline}
    if not cited.issubset(set(packet.source_fields_used)):
        raise ValueError("source_fields_used omits a cited field")


class EvidenceAgent:
    """Generate a schema-validated packet, falling back after two failed attempts."""

    def __init__(self, client: Any = None, model: str = ANTHROPIC_MODEL, *, request_timeout: float | None = None):
        self.client = client
        self.model = model
        self.request_timeout = request_timeout

    def _client(self) -> Any:
        """Lazily construct the Anthropic client so API use is optional locally."""

        if self.client is not None:
            return self.client
        if os.getenv("SENTINEL_ENABLE_ANTHROPIC", "false").lower() != "true":
            return None
        try:
            from anthropic import Anthropic

            settings = {} if self.request_timeout is None else {"timeout": self.request_timeout, "max_retries": 0}
            self.client = Anthropic(**settings)
        except Exception:
            return None
        return self.client

    @telemetry.tracked("jobs", "evidence")
    def draft(self, source: dict[str, Any]) -> EvidencePacket:
        """Draft through Claude, retry malformed output once, then use deterministic fallback."""

        client = self._client()
        if client is None:
            return fallback_packet(source)
        llm_source = _redact_for_llm(source)
        request = json.dumps(llm_source, sort_keys=True, default=str)
        for _attempt in range(2):
            try:
                response = client.messages.create(
                    model=self.model,
                    max_tokens=ANTHROPIC_MAX_TOKENS,
                    system=SYSTEM_PROMPT,
                    messages=[{"role": "user", "content": f"Transaction JSON:\n{request}"}],
                )
                text = "".join(getattr(block, "text", "") for block in response.content).strip()
                packet = EvidencePacket.model_validate(json.loads(text))
                _validate_grounding(packet, llm_source)
                return packet
            except Exception:
                continue
        return fallback_packet(source)
