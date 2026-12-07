"""Human-authenticated investigation endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app import config, storage
from app.investigations import access, records, workflow
from app.investigations.schemas import (
    CaseAction, CaseAuditPage, CaseCreate, CaseEvidenceRecord, CaseIdentifier, CasePage, CasePriority,
    CaseRecord, CaseReviewRecord, CaseStatus,
)
from app.security.csrf import require_csrf
from app.security.dependencies import require_session_user
from app.security.sessions import hash_session_token

router = APIRouter(prefix="/cases", tags=["investigations"])


def case_principal(request: Request, response: Response):
    access.require_enabled()
    try:
        user = require_session_user(request)
    except storage.DatabaseError:
        raise HTTPException(503, "Investigation authentication unavailable") from None
    response.headers["Cache-Control"] = "no-store"
    return access.CasePrincipal(user.id, session_hash=hash_session_token(request.cookies[config.SESSION_COOKIE_NAME]))


Human = Annotated[access.CasePrincipal, Depends(case_principal)]
PageSize = Annotated[int, Query(ge=1, le=100)]


@router.post("", status_code=201, response_model=CaseRecord, dependencies=[Depends(require_csrf)])
def create_case(body: CaseCreate, request: Request, response: Response, human: Human):
    result = workflow.create_case(human, body, request_id=request.state.security_request_id)
    response.headers["Location"] = f"/api/v1/cases/{result.id}"
    return result


@router.get("", response_model=CasePage)
def list_cases(human: Human, limit: PageSize = 30, after_id: CaseIdentifier | None = None,
               status: CaseStatus | None = None, priority: CasePriority | None = None,
               assigned_to: Annotated[int | None, Query(ge=1, le=9_223_372_036_854_775_807)] = None):
    return records.list_cases(human, limit=limit, after_id=after_id, status=status,
                              priority=priority, assigned_to=assigned_to)


@router.get("/{case_id}", response_model=CaseRecord)
def get_case(case_id: CaseIdentifier, human: Human):
    return records.get_case(human, case_id)


@router.post("/{case_id}/actions", response_model=CaseRecord, dependencies=[Depends(require_csrf)])
def apply_action(case_id: CaseIdentifier, command: CaseAction, request: Request, human: Human):
    return workflow.execute_action(human, case_id, command, request_id=request.state.security_request_id)


@router.get("/{case_id}/audit", response_model=CaseAuditPage)
def get_case_audit(case_id: CaseIdentifier, human: Human, limit: PageSize = 30,
                   after_version: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0):
    return records.get_audit(human, case_id, limit=limit, after_version=after_version)


@router.get("/{case_id}/evidence/{evidence_id}", response_model=CaseEvidenceRecord)
def get_case_evidence(case_id: CaseIdentifier, evidence_id: CaseIdentifier, human: Human):
    return records.get_evidence(human, case_id, evidence_id)


@router.get("/{case_id}/reviews/{submitted_version}", response_model=CaseReviewRecord)
def get_case_review(case_id: CaseIdentifier, submitted_version: int, human: Human):
    if not 2 <= submitted_version <= 2_147_483_647:
        raise HTTPException(404, "Investigation review not found")
    return records.get_review(human, case_id, submitted_version)
