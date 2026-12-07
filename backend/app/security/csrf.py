"""Double-submit CSRF protection for cookie-authenticated mutations."""

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request, Response

from app import config
from app.security.dependencies import is_local_preview


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def issue_csrf_token(response: Response) -> str:
    """Set and return a frontend-readable CSRF token; it is not a session secret."""

    token = secrets.token_urlsafe(32)
    response.set_cookie(
        key=config.CSRF_COOKIE_NAME,
        value=token,
        max_age=config.SESSION_ABSOLUTE_SECONDS,
        httponly=False,
        secure=config.COOKIE_SECURE,
        samesite=config.COOKIE_SAMESITE,
        path=config.SESSION_COOKIE_PATH,
    )
    return token


def clear_csrf_cookie(response: Response) -> None:
    response.delete_cookie(config.CSRF_COOKIE_NAME, path=config.SESSION_COOKIE_PATH)


def require_csrf(request: Request) -> None:
    """Validate the CSRF header for sessions and local preview mutations."""

    if request.method.upper() in SAFE_METHODS:
        return
    # Login and cookie-less logout do not have an authenticated browser session.
    if not request.cookies.get(config.SESSION_COOKIE_NAME) and not is_local_preview(request):
        return
    cookie_token = request.cookies.get(config.CSRF_COOKIE_NAME)
    header_token = request.headers.get(config.CSRF_HEADER_NAME)
    if not cookie_token or not header_token or not secrets.compare_digest(
        cookie_token.encode("utf-8"), header_token.encode("utf-8"),
    ):
        raise HTTPException(status_code=403, detail="CSRF validation failed")
