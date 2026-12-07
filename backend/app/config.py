"""Central configuration for thresholds, cost assumptions, and local paths."""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
ARTIFACT_DIR = Path(os.getenv("SENTINEL_ARTIFACT_DIR", str(BACKEND_DIR / "artifacts")))
MODEL_VERSION = os.getenv("SENTINEL_MODEL_VERSION", "sentinel-lgbm-ulb-v2")
MODEL_PATH = Path(os.getenv("SENTINEL_MODEL_PATH", str(ARTIFACT_DIR / f"{MODEL_VERSION}.pkl")))
MODEL_METADATA_PATH = Path(
    os.getenv("SENTINEL_MODEL_METADATA_PATH", str(ARTIFACT_DIR / f"{MODEL_VERSION}.metadata.json"))
)
METRICS_PATH = Path(os.getenv("SENTINEL_METRICS_PATH", str(PROJECT_DIR / "docs" / "metrics.json")))
METRICS_MARKDOWN_PATH = Path(os.getenv("SENTINEL_METRICS_MARKDOWN_PATH", str(PROJECT_DIR / "docs" / "metrics.md")))
LOCAL_PREVIEW = os.getenv("SENTINEL_LOCAL_PREVIEW") == "1"
PRODUCTION = os.getenv("SENTINEL_ENVIRONMENT", "").lower() == "production" or os.getenv("RENDER") == "true"
HOSTED_DEMO = os.getenv("SENTINEL_HOSTED_DEMO") == "1"
DEMO_DATA = HOSTED_DEMO or (LOCAL_PREVIEW and os.getenv("SENTINEL_DEMO_DATA") == "1")
STORAGE_BACKEND = os.getenv("SENTINEL_STORAGE_BACKEND", "sqlite")
DATABASE_URL = os.getenv("SENTINEL_DATABASE_URL", "")
INGESTION_ENABLED = not (DEMO_DATA or LOCAL_PREVIEW) and os.getenv("SENTINEL_ENABLE_INGESTION") == "1"
INVESTIGATIONS_ENABLED = not (DEMO_DATA or LOCAL_PREVIEW) and os.getenv("SENTINEL_ENABLE_INVESTIGATIONS") == "1"
INGESTION_MAX_BATCH = int(os.getenv("SENTINEL_INGESTION_MAX_BATCH", "10")) if INGESTION_ENABLED else 10
if not 1 <= INGESTION_MAX_BATCH <= 100:
    raise ValueError("SENTINEL_INGESTION_MAX_BATCH must be between 1 and 100")
WEBHOOK_SECRETS = os.getenv("SENTINEL_WEBHOOK_SECRETS", "{}")
DATABASE_PATH = (
    PROJECT_DIR / ("sentinel-hosted-demo.sqlite3" if HOSTED_DEMO else "sentinel-preview.sqlite3")
    if DEMO_DATA else Path(os.getenv("SENTINEL_DATABASE_PATH", str(PROJECT_DIR / "sentinel.sqlite3")))
)
DATA_PATH = Path(os.getenv("SENTINEL_DATA_PATH", str(PROJECT_DIR / "data" / "creditcard.csv")))
CACHE_RANDOM_SEED = int(os.getenv("SENTINEL_RANDOM_SEED", "7"))
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "SENTINEL_CORS_ORIGINS",
        "http://127.0.0.1:5174,http://localhost:5174",
    ).split(",")
    if origin.strip()
]

# Authentication is deliberately configured without secrets. The session token
# itself is generated at runtime and only its SHA-256 hash is persisted.
SESSION_COOKIE_NAME = os.getenv("SENTINEL_SESSION_COOKIE_NAME", "sentinel_session")
CSRF_COOKIE_NAME = os.getenv("SENTINEL_CSRF_COOKIE_NAME", "sentinel_csrf")
CSRF_HEADER_NAME = "X-CSRF-Token"
SESSION_COOKIE_PATH = os.getenv("SENTINEL_SESSION_COOKIE_PATH", "/api/v1")
SESSION_ABSOLUTE_SECONDS = int(os.getenv("SENTINEL_SESSION_ABSOLUTE_SECONDS", str(8 * 60 * 60)))
SESSION_IDLE_SECONDS = int(os.getenv("SENTINEL_SESSION_IDLE_SECONDS", str(30 * 60)))
COOKIE_SECURE = os.getenv("SENTINEL_COOKIE_SECURE", "false").strip().lower() in {"1", "true", "yes"}
COOKIE_SAMESITE = os.getenv("SENTINEL_COOKIE_SAMESITE", "lax").strip().lower()
if COOKIE_SAMESITE not in {"lax", "strict", "none"}:
    raise ValueError("SENTINEL_COOKIE_SAMESITE must be lax, strict, or none")
LOGIN_RATE_LIMIT_MAX_ATTEMPTS = int(os.getenv("SENTINEL_LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "5"))
LOGIN_RATE_LIMIT_WINDOW_SECONDS = int(os.getenv("SENTINEL_LOGIN_RATE_LIMIT_WINDOW_SECONDS", "300"))

# False negatives represent unrecovered fraud; false positives represent analyst review friction.
FALSE_NEGATIVE_COST = 25.0
FALSE_POSITIVE_COST = 1.0

# Rules are intentionally conservative: deterministic signals create REVIEW, never an automatic block.
VELOCITY_WINDOW_MINUTES = 10
VELOCITY_REVIEW_COUNT = 5
AMOUNT_ZSCORE_REVIEW_THRESHOLD = 3.0
MODEL_REVIEW_THRESHOLD = 0.30
DEFAULT_MODEL_THRESHOLD = 0.62
THRESHOLD_GRID_SIZE = 99
THRESHOLD_MIN = 0.01
THRESHOLD_MAX = 0.99
REVIEW_TARGET_RECALL = float(os.getenv("SENTINEL_REVIEW_TARGET_RECALL", "0.90"))

ANTHROPIC_MODEL = os.getenv("SENTINEL_ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")
ANTHROPIC_MAX_TOKENS = 1200


def ensure_artifact_dirs() -> None:
    """Create local artifact directories used by training and the API."""

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    METRICS_MARKDOWN_PATH.parent.mkdir(parents=True, exist_ok=True)
