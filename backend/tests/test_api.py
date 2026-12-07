"""API-level tests for the authoritative Phase B scoring flow."""

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.api import routes_score, routes_system
from app.main import app
from app.ml.features import FEATURE_COLUMNS
from app.models import db
from app.risk.classifier import Classifier
from app.risk.runtime import RuntimeModel
from app.security.passwords import hash_password


class TestModel:
    def predict_proba(self, frame):
        assert list(frame.columns) == FEATURE_COLUMNS
        return [[0.1, 0.9]]


def transaction_payload(transaction_id: str = "txn-api") -> dict[str, object]:
    payload: dict[str, object] = {
        "transaction_id": transaction_id,
        "merchant_id": "mrc-api",
        "amount": 90,
        "timestamp": datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat(),
        "currency": "USD",
        "is_disputed": True,
        "Time": 100.0,
    }
    payload.update({f"V{i}": 0.0 for i in range(1, 29)})
    return payload


def configure_test_runtime(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(db, "DATABASE_PATH", tmp_path / "sentinel.sqlite3")
    test_classifier = Classifier(model=TestModel(), feature_columns=FEATURE_COLUMNS, model_version="test-model")
    monkeypatch.setattr(routes_score, "runtime_model", RuntimeModel.from_sources(
        test_classifier, {"decision_thresholds": {"review": 0.01, "block": 0.62}},
    ))


def login(client) -> None:
    csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
    response = client.post(
        "/api/v1/auth/login",
        json={"username": "admin@example.com", "password": "correct-password"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200


def test_health_readiness_and_authoritative_persistence(monkeypatch, tmp_path) -> None:
    configure_test_runtime(monkeypatch, tmp_path)
    db.create_user("admin@example.com", hash_password("correct-password"), "ADMIN")
    with TestClient(app) as client:
        assert client.get("/api/v1/system/health").status_code == 200
        assert client.get("/api/v1/system/readiness").status_code == 200
        assert client.get("/api/v1/model/metadata").status_code == 401
        csrf = client.get("/api/v1/auth/csrf").json()["csrf_token"]
        assert client.post("/api/v1/auth/login", json={"username": "admin@example.com", "password": "correct-password"}, headers={"X-CSRF-Token": csrf}).status_code == 200
        assert client.get("/api/v1/model/metadata").json()["status"] == "trained"

        response = client.post("/api/v1/transactions/score", json=transaction_payload(), headers={"X-CSRF-Token": csrf})
        assert response.status_code == 200
        body = response.json()
        assert body["decision"] == "BLOCK"
        assert body["timestamp"].endswith("Z")

        detail = client.get("/api/v1/transactions/txn-api")
        assert detail.status_code == 200
        assert detail.json()["transaction"]["transaction_id"] == "txn-api"
        assert client.get("/api/v1/transactions").json()[0]["transaction_id"] == "txn-api"

        evidence = client.post("/api/v1/evidence", json={"transaction_id": "txn-api"}, headers={"X-CSRF-Token": csrf})
        assert evidence.status_code == 200
        assert evidence.json()["packet"]["case_id"] == "txn-api"
        assert client.get("/api/v1/evidence/txn-api").status_code == 200


def test_invalid_transaction_has_structured_error(monkeypatch, tmp_path) -> None:
    configure_test_runtime(monkeypatch, tmp_path)
    db.create_user("admin@example.com", hash_password("correct-password"), "ADMIN")
    with TestClient(app) as client:
        login(client)
        response = client.post("/api/v1/transactions/score", json={"transaction_id": "missing"}, headers={"X-CSRF-Token": client.cookies.get("sentinel_csrf")})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_request"
