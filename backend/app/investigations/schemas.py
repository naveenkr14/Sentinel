"""The investigation API's validated commands and public records."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.schemas import EvidencePacket

CasePriority = Literal["LOW", "NORMAL", "HIGH", "URGENT"]
CaseStatus = Literal["OPEN", "ASSIGNED", "IN_PROGRESS", "PENDING_REVIEW", "APPROVED", "RESOLVED"]
CaseResolution = Literal["CONFIRMED_FRAUD", "FALSE_POSITIVE", "INSUFFICIENT_EVIDENCE"]
CaseReviewDecision = Literal["APPROVE", "REQUEST_CHANGES"]
CaseIdentifier = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
CaseVersion = Annotated[int, Field(strict=True, ge=1, le=2_147_483_646)]
UserIdentifier = Annotated[int, Field(strict=True, ge=1, le=9_223_372_036_854_775_807)]

_CARD_PATTERN = re.compile(r"(?<!\d)(?:[0-9][ -]?){12,18}[0-9](?![ -]?[0-9])")
_SECRET_PATTERN = re.compile(r"\b(?:cvv2?|cvc2?|card security code)\s*[:=]\s*[0-9]{3,4}\b"
                             r"|\bsnt_[0-9a-f]{32}\.[A-Za-z0-9_-]{43}\b", re.IGNORECASE)


def _safe_unicode(value):
    if any(ord(char) < 32 and char not in "\n\t" for char in value):
        raise ValueError("Control characters are not supported")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Text must be valid Unicode") from None
    return value


def _payment_card_like(value):
    digits = [int(char) for char in reversed(value) if char.isascii() and char.isdigit()]
    doubled = [(digit * 2 - 9 if digit >= 5 else digit * 2) for digit in digits[1::2]]
    return (sum(digits[::2]) + sum(doubled)) % 10 == 0


def _review_text(value):
    _safe_unicode(value)
    if _SECRET_PATTERN.search(value) or any(_payment_card_like(match[0]) for match in _CARD_PATTERN.finditer(value)):
        raise ValueError("Use transaction references instead of payment credentials or service keys")
    return value


TransactionIdentifier = Annotated[str, StringConstraints(min_length=1, max_length=2048), AfterValidator(_safe_unicode)]
CaseTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160),
                      AfterValidator(_review_text)]
CaseRationale = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
                          AfterValidator(_review_text)]
CaseLongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
                          AfterValidator(_review_text)]


class CaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    primary_transaction_id: TransactionIdentifier
    title: CaseTitle
    reason: CaseRationale
    priority: CasePriority = "NORMAL"


class _VersionedCaseAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: CaseVersion


class CaseAssign(_VersionedCaseAction):
    action: Literal["assign"]
    analyst_id: UserIdentifier
    rationale: CaseRationale


class CaseStart(_VersionedCaseAction):
    action: Literal["start"]
    rationale: CaseRationale


class CaseAddNote(_VersionedCaseAction):
    action: Literal["add_note"]
    content: CaseLongText


class CaseLinkTransaction(_VersionedCaseAction):
    action: Literal["link_transaction"]
    transaction_id: TransactionIdentifier
    rationale: CaseRationale


class CaseLinkEvidence(_VersionedCaseAction):
    action: Literal["link_evidence"]
    draft_id: TransactionIdentifier
    rationale: CaseRationale


class CaseSubmitReview(_VersionedCaseAction):
    action: Literal["submit_review"]
    findings: CaseLongText
    rationale: CaseRationale
    proposed_resolution: CaseResolution
    evidence_ids: list[CaseIdentifier] = Field(max_length=20)

    @model_validator(mode="after")
    def validate_evidence(self):
        if self.proposed_resolution == "CONFIRMED_FRAUD" and not self.evidence_ids:
            raise ValueError("Confirmed fraud requires a supporting evidence version")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Evidence version IDs must be distinct")
        return self


class CaseReview(_VersionedCaseAction):
    action: Literal["review"]
    submitted_version: CaseVersion
    decision: CaseReviewDecision
    rationale: CaseRationale


class CaseResolve(_VersionedCaseAction):
    action: Literal["resolve"]
    submitted_version: CaseVersion
    rationale: CaseRationale


CaseAction = Annotated[
    CaseAssign | CaseStart | CaseAddNote | CaseLinkTransaction | CaseLinkEvidence | CaseSubmitReview | CaseReview | CaseResolve,
    Field(discriminator="action"),
]


class CaseRecord(BaseModel):
    id: CaseIdentifier
    primary_transaction_id: str
    title: str
    reason: str
    priority: CasePriority
    status: CaseStatus
    created_by: int
    assigned_to: int | None
    created_at: datetime
    updated_at: datetime
    version: int
    resolved_at: datetime | None
    resolution: CaseResolution | None
    resolution_rationale: str | None
    resolved_by: int | None
    resolution_review_version: int | None


class CasePage(BaseModel):
    items: list[CaseRecord]
    next_after_id: CaseIdentifier | None


class CaseNoteRecord(BaseModel):
    id: CaseIdentifier
    author_id: int
    created_at: datetime
    content: str


class CaseEventRecord(BaseModel):
    id: CaseIdentifier
    case_id: CaseIdentifier
    version: int
    event_type: str
    actor_id: int
    actor_role: str
    occurred_at: datetime
    previous_status: CaseStatus | None
    new_status: CaseStatus
    request_id: str
    rationale: str | None
    metadata: dict[str, str | int | None]
    note: CaseNoteRecord | None


class CaseAuditPage(BaseModel):
    items: list[CaseEventRecord]
    next_after_version: int | None


class CaseEvidenceRecord(BaseModel):
    id: CaseIdentifier
    case_id: CaseIdentifier
    transaction_id: str
    source_draft_id: str
    generated_at: datetime
    linked_at: datetime
    linked_by: int
    snapshot_sha256: str
    packet: EvidencePacket


class CaseReviewRecord(BaseModel):
    case_id: CaseIdentifier
    submitted_version: int
    submitted_by: int
    submitted_at: datetime
    findings: str
    rationale: str
    proposed_resolution: CaseResolution
    evidence_ids: list[CaseIdentifier]
    reviewer_id: int | None
    reviewed_at: datetime | None
    review_decision: CaseReviewDecision | None
    review_rationale: str | None
    decision_version: int | None
