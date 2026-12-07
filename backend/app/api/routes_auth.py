"""Authentication, session, and CSRF endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app import config
from app import storage as db
from app.infrastructure import quotas, telemetry
from app.models.schemas import AuthLogin, AuthLoginResponse, PublicUser
from app.security.audit import record_rejection
from app.security.csrf import clear_csrf_cookie, issue_csrf_token, require_csrf
from app.security.dependencies import AuthenticatedUser, require_authenticated_user, require_session_user
from app.security.passwords import DUMMY_PASSWORD_HASH, verify_password
from app.security.rate_limit import LoginRateLimiter
from app.security.sessions import clear_session_cookie, issue_login_session, revoke_cookie_session, rotate_cookie_session, set_session_cookie


router = APIRouter(prefix="/auth", tags=["auth"])
login_limiter = LoginRateLimiter(config.LOGIN_RATE_LIMIT_MAX_ATTEMPTS, config.LOGIN_RATE_LIMIT_WINDOW_SECONDS)


def _public_user(user: dict[str, object] | AuthenticatedUser) -> PublicUser:
    if isinstance(user, AuthenticatedUser):
        return PublicUser(id=user.id, username=user.username, role=user.role, status=user.status, preview=user.preview, demo=config.DEMO_DATA, read_only=config.HOSTED_DEMO)
    return PublicUser(id=int(user["id"]), username=str(user["username"]), role=user["role"], status=user["status"])


@router.get("/csrf")
def csrf(response: Response) -> dict[str, str]:
    """Issue the non-HttpOnly double-submit token used by frontend mutations."""

    return {"csrf_token": issue_csrf_token(response)}


@router.post("/login", response_model=AuthLoginResponse, response_model_exclude_defaults=True, dependencies=[Depends(require_csrf)])
def login(payload: AuthLogin, request: Request, response: Response) -> AuthLoginResponse:
    username = payload.username.strip().lower()
    address = request.client.host if request.client else "unknown"
    request_id = getattr(request.state, "security_request_id", None)
    shared_quota = quotas.enabled()
    reserve = quotas.reserve_login if shared_quota else login_limiter.reserve
    finish = quotas.finish_login if shared_quota else login_limiter.finish
    attempt = reserve(address, username)
    if attempt is None:
        record_rejection("LOGIN_THROTTLED", request_id=request_id)
        raise HTTPException(
            status_code=429,
            detail="Too many authentication attempts",
            headers={"Retry-After": str(config.LOGIN_RATE_LIMIT_WINDOW_SECONDS)},
        )

    user = db.get_user_by_username(username)
    encoded_hash = user["password_hash"] if user is not None and user["status"] == "ACTIVE" else DUMMY_PASSWORD_HASH
    with telemetry.operation("auth", "login"):
        valid = verify_password(payload.password, str(encoded_hash))
    issued = None
    if user is not None and user["status"] == "ACTIVE" and valid:
        issued = issue_login_session(user["id"], encoded_hash, request.cookies.get(config.SESSION_COOKIE_NAME), request_id)
    try:
        finish(attempt, success=issued is not None)
    except HTTPException:
        # Admission already succeeded. The reservation remains counted until expiry.
        if not shared_quota or issued is None:
            raise
    if issued is None:
        record_rejection("LOGIN_FAILED", request_id=request_id)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    token, user = issued
    set_session_cookie(response, token)
    return AuthLoginResponse(user=_public_user(user))


@router.post("/logout", dependencies=[Depends(require_csrf)])
def logout(request: Request, response: Response) -> dict[str, bool]:
    """Revoke the current session when present; repeated logout is harmless."""

    revoke_cookie_session(request.cookies.get(config.SESSION_COOKIE_NAME),
                          getattr(request.state, "security_request_id", None))
    clear_session_cookie(response)
    clear_csrf_cookie(response)
    return {"logged_out": True}


@router.get("/me", response_model=PublicUser, response_model_exclude_defaults=True)
def me(user: AuthenticatedUser = Depends(require_authenticated_user)) -> PublicUser:
    return _public_user(user)


@router.post("/rotate-session", response_model=AuthLoginResponse, response_model_exclude_defaults=True, dependencies=[Depends(require_csrf)])
def rotate_session(request: Request, response: Response, user: AuthenticatedUser = Depends(require_session_user)) -> AuthLoginResponse:
    token = rotate_cookie_session(request.cookies.get(config.SESSION_COOKIE_NAME), user.id)
    if token is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    set_session_cookie(response, token)
    return AuthLoginResponse(user=_public_user(user))
