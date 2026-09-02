"""Central configuration for thresholds, cost assumptions, and local paths."""

from __future__ import annotations

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
ARTIFACT_DIR = BACKEND_DIR / "artifacts"
MODEL_PATH = ARTIFACT_DIR / "sentinel_model.pkl"
METRICS_PATH = PROJECT_DIR / "docs" / "metrics.json"
METRICS_MARKDOWN_PATH = PROJECT_DIR / "docs" / "metrics.md"
DATABASE_PATH = PROJECT_DIR / "sentinel.sqlite3"
DATA_PATH = BACKEND_DIR / "training" / "data" / "creditcard.csv"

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

ANTHROPIC_MODEL = os.getenv("SENTINEL_ANTHROPIC_MODEL", "claude-3-5-sonnet-latest")
ANTHROPIC_MAX_TOKENS = 1200


def ensure_artifact_dirs() -> None:
    """Create local artifact directories used by training and the API."""

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    METRICS_MARKDOWN_PATH.parent.mkdir(parents=True, exist_ok=True)
