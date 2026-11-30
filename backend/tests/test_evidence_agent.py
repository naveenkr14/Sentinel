"""Tests for exact-source grounding and retry fallback behavior."""

from app.evidence.agent import EvidenceAgent, _redact_for_llm
from app.evidence.templates import fallback_packet


SOURCE = {
    "transaction_id": "txn-test",
    "merchant_id": "mrc-test",
    "amount": 19.5,
    "currency": "USD",
    "timestamp": "2026-01-01T12:00:00Z",
    "is_disputed": True,
}


class BrokenClient:
    """Fake Anthropic client that always returns malformed JSON."""

    class messages:
        """Messages namespace matching the SDK shape."""

        @staticmethod
        def create(**_kwargs):
            """Return malformed content to exercise both retries."""

            return type("Response", (), {"content": [type("Block", (), {"text": "not-json"})()]})()


def test_fallback_copies_only_source_fields() -> None:
    """Fallback facts and citations are subsets of the input JSON."""

    packet = fallback_packet(SOURCE)
    assert packet.generated_by == "deterministic_fallback"
    assert packet.grounding_passed is True
    assert set(packet.source_fields_used).issubset(SOURCE)


def test_agent_falls_back_after_two_malformed_responses() -> None:
    """Two malformed model responses never crash the evidence endpoint."""

    packet = EvidenceAgent(client=BrokenClient()).draft(SOURCE)
    assert packet.generated_by == "deterministic_fallback"
    assert packet.case_id == SOURCE["transaction_id"]
    assert packet.human_approval_required is True


def test_fallback_fact_values_match_source_exactly() -> None:
    """The fallback's factual values are copied rather than inferred."""

    packet = fallback_packet(SOURCE)
    facts = {item["field"]: item["value"] for item in packet.transaction_facts}
    assert facts["amount"] == str(SOURCE["amount"])
    assert facts["merchant_id"] == SOURCE["merchant_id"]
    assert facts["is_disputed"] == str(SOURCE["is_disputed"])


def test_external_ai_source_redacts_direct_identifiers() -> None:
    source = {**SOURCE, "customer_id": "cus-private", "card_id": "card-private", "device_id": "dev-private"}
    redacted = _redact_for_llm(source)
    assert "customer_id" not in redacted
    assert "card_id" not in redacted
    assert "device_id" not in redacted
    assert redacted["transaction_id"] == SOURCE["transaction_id"]
