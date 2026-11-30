"""Service health and dependency readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app import config, demo
from app.api import routes_score
from app.models.db import DatabaseError, init_db
from app.models.schemas import ModelMetadataResponse
from app.security.dependencies import AuthenticatedUser, require_authenticated_user

router = APIRouter(tags=["system"])
model_router = APIRouter(tags=["model"], dependencies=[Depends(require_authenticated_user)])
settings_router = APIRouter(tags=["system"])


def _health_payload() -> dict[str, object]:
    return {"status": "ok", "human_review_required": True}


@router.get("/health")
def health() -> dict[str, object]:
    """Return liveness without pretending dependencies are ready."""

    return _health_payload()


@router.get("/readiness")
def readiness() -> JSONResponse:
    """Check the database and compatible model before accepting scoring traffic."""

    checks: dict[str, object] = {}
    try:
        init_db()
        checks["database"] = {"status": "ok"}
    except DatabaseError:
        checks["database"] = {"status": "unavailable"}
    if config.DEMO_DATA:
        checks["model"] = {"status": "ok", "model_version": demo.MODEL_NAME}
    elif routes_score.classifier.is_trained:
        checks["model"] = {"status": "ok", "model_version": routes_score.classifier.model_version}
    else:
        checks["model"] = {"status": "unavailable", "message": "compatible trained model is required"}
    ready = all(check.get("status") == "ok" for check in checks.values() if isinstance(check, dict))
    payload = {"status": "ready" if ready else "not_ready", "checks": checks}
    return JSONResponse(status_code=200 if ready else 503, content=payload)


def _model_metadata() -> ModelMetadataResponse:
    if config.DEMO_DATA:
        return ModelMetadataResponse(status="demo", model_version=demo.MODEL_NAME, decision_thresholds=demo.THRESHOLDS)
    classifier = routes_score.classifier
    if not classifier.is_trained:
        return ModelMetadataResponse(status="unavailable")
    metadata = classifier.metadata
    test_metrics = metadata.get("test_metrics", {})
    raw_thresholds = metadata.get("decision_thresholds", {})
    thresholds = {
        key: float(value)
        for key, value in raw_thresholds.items()
        if isinstance(raw_thresholds, dict) and isinstance(value, (int, float)) and not isinstance(value, bool)
    } if isinstance(raw_thresholds, dict) else {}
    summary = {
        key: test_metrics[key]
        for key in ("roc_auc", "pr_auc", "precision", "recall", "f1", "confusion_matrix")
        if key in test_metrics
    }
    return ModelMetadataResponse(
        status="trained",
        model_version=classifier.model_version,
        feature_contract_version=metadata.get("feature_contract_version"),
        training_timestamp=metadata.get("training_timestamp"),
        decision_thresholds=thresholds,
        evaluation_summary=summary,
    )


@model_router.get("/model", response_model=ModelMetadataResponse)
@model_router.get("/model/metadata", response_model=ModelMetadataResponse)
def model_metadata() -> ModelMetadataResponse:
    """Expose non-sensitive metadata for the active validated model."""

    return _model_metadata()


@settings_router.get("/settings")
def settings(user: AuthenticatedUser = Depends(require_authenticated_user)) -> dict[str, object]:
    """Expose effective console settings without credentials or storage paths."""
    return {
        "workspace": "synthetic" if config.DEMO_DATA else "live",
        "preview": user.preview,
        "read_only": config.HOSTED_DEMO,
        "role": user.role,
        "security": {
            "absolute_timeout_seconds": config.SESSION_ABSOLUTE_SECONDS,
            "idle_timeout_seconds": config.SESSION_IDLE_SECONDS,
            "maximum_login_attempts": config.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
            "login_window_seconds": config.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
            "secure_cookies": config.COOKIE_SECURE,
            "allowed_origin_count": len(config.CORS_ORIGINS),
        },
        "rules": {
            "velocity_window_minutes": config.VELOCITY_WINDOW_MINUTES,
            "velocity_review_count": config.VELOCITY_REVIEW_COUNT,
            "amount_z_score_threshold": config.AMOUNT_ZSCORE_REVIEW_THRESHOLD,
        },
    }
