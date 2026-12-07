"""Phase 2A baseline captured before changing persistence."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app.api import routes_evidence, routes_metrics, routes_score
from app.evidence.templates import fallback_packet
from app.main import app
from app.models import db
from app.security.passwords import hash_password
from test_api import configure_test_runtime, transaction_payload


VERSIONED = "/api/v1"
SCORES = ("/transactions/score", "/score", "/api/v1/transactions/score", "/api/v1/score")
HEALTH = ("/health", "/api/v1/system/health")
READINESS = ("/readiness", "/api/v1/system/readiness")
MODEL = ("/model", "/model/metadata", "/api/v1/model", "/api/v1/model/metadata")
PREVIEW_ORIGIN = "http://127.0.0.1:5174"
REQUEST_ID = {"X-Request-ID": "phase2-test"}


@pytest.fixture
def isolated_api(monkeypatch, tmp_path):
    configure_test_runtime(monkeypatch, tmp_path)
    for flag in ("LOCAL_PREVIEW", "HOSTED_DEMO"):
        monkeypatch.setattr(config, flag, False)
    for module in (routes_score, routes_evidence, routes_metrics):
        monkeypatch.setattr(module, "DEMO_DATA", False)
    monkeypatch.setattr(routes_evidence.agent, "draft", fallback_packet)


def test_openapi_business_contract():
    spec = app.openapi()
    expected = {
        "get": (*HEALTH, *READINESS, *MODEL, "/api/v1/system/settings", "/api/v1/auth/me", "/api/v1/auth/csrf"),
        "post": (*SCORES, "/api/v1/auth/login", "/api/v1/auth/logout", "/api/v1/auth/rotate-session"),
    }
    operations = {(method, path) for method, paths in expected.items() for path in paths}
    for prefix in ("", VERSIONED):
        operations.update(("get", prefix + path) for path in (
            "/transactions", "/transactions/{transaction_id}", "/metrics", "/evidence/{case_id}",
        ))
        operations.add(("post", prefix + "/evidence"))
    added = {("post", f"/api/v1/{path}") for path in ("ingestion/transactions", "ingestion/batch", "webhooks/transactions")}
    jobs = {("post", "/api/v1/ingestion/batch/async"), ("get", "/api/v1/jobs/{job_id}")}
    base = "/api/v1/cases"
    cases = {("post", base), ("get", base), ("post", base + "/{case_id}/actions")}
    cases.update(("get", base + suffix) for suffix in (
        "/{case_id}", "/{case_id}/audit", "/{case_id}/evidence/{evidence_id}", "/{case_id}/reviews/{submitted_version}",
    ))
    assert {(method, path) for path, methods in spec["paths"].items() for method in methods} == operations | added | jobs | cases
    assert len(operations) == 28

    # Phase 9 is additive. Keep separate exact path fingerprints for every preceding group.
    additions = {path for _, path in added | jobs | cases}
    paths = {path: methods for path, methods in spec["paths"].items() if path not in additions}
    components = dict(spec["components"])
    components["schemas"] = {name: schema for name, schema in components["schemas"].items()
                             if not name.startswith("Case")}
    assert components.pop("securitySchemes") == {"ServiceBearer": {"type": "http", "scheme": "bearer"}}
    for data, baseline in (
        (paths, "bc2e353527340f947ab5d70606a855d856a1e2740a318bb9f0fab1aa8c104436"),
        (components, "993e42c59e4644f74b0b1e639b9d5e662e12b27cb938528271674ba481f910fd"),
        ({path: spec["paths"][path] for _, path in added}, "51ce9c7054f4444c5ce550e9009095bc9895758b6b283d97a0eebe90d9b1b8c6"),
        ({path: spec["paths"][path] for _, path in jobs}, "3ab0847cf697a438ae441913a56669c5d430f8b1b5c9ee4b8178ffab275cd3a7"),
    ):
        encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(encoded).hexdigest() == baseline


def test_auth_session_cookie_csrf_rotation_and_logout(isolated_api):
    db.create_user("analyst@example.invalid", hash_password("fixture-password"), "ANALYST")
    with TestClient(app, headers=REQUEST_ID) as client:
        response = client.get(VERSIONED + "/auth/me")
        assert response.status_code == 401
        assert response.json() == {"error": {
            "code": "authentication_required", "message": "Authentication required", "request_id": "phase2-test",
        }}
        assert response.headers["X-Request-ID"] == "phase2-test"
        csrf = client.get(VERSIONED + "/auth/csrf")
        token = csrf.json()["csrf_token"]
        assert client.cookies.get(config.CSRF_COOKIE_NAME) == token
        assert "httponly" not in csrf.headers["set-cookie"].lower()
        login = client.post(VERSIONED + "/auth/login", json={
            "username": " ANALYST@example.invalid ", "password": "fixture-password",
        })
        assert login.status_code == 200
        cookie = login.headers["set-cookie"].lower()
        assert all(attribute in cookie for attribute in ("httponly", "path=/api/v1", "samesite=lax"))
        user = login.json()["user"]
        assert {"id", "username", "role", "status"} == user.keys()
        assert client.get(VERSIONED + "/auth/me").json() == user
        assert client.get("/transactions").status_code == 401  # Browser cookie path excludes aliases.
        assert client.get(VERSIONED + "/transactions").json() == []
        rejected = client.post(VERSIONED + "/auth/rotate-session")
        assert rejected.status_code == 403
        assert rejected.json()["error"]["code"] == "csrf_failed"
        old_session = client.cookies.get(config.SESSION_COOKIE_NAME)
        headers = {config.CSRF_HEADER_NAME: token}
        rotation = client.post(VERSIONED + "/auth/rotate-session", headers=headers)
        assert rotation.status_code == 200
        assert rotation.json() == {"user": user}
        assert client.cookies.get(config.SESSION_COOKIE_NAME) != old_session
        assert client.post(VERSIONED + "/auth/logout", headers=headers).json() == {"logged_out": True}
        assert client.get(VERSIONED + "/auth/me").status_code == 401


def test_preview_success_errors_and_legacy_aliases(isolated_api, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_PREVIEW", True)
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50100), headers=REQUEST_ID,
    ) as client:
        assert client.get(VERSIONED + "/auth/me").status_code == 401
        client.headers["origin"] = PREVIEW_ORIGIN
        assert client.get(VERSIONED + "/auth/me").json()["preview"] is True
        assert client.post(VERSIONED + "/auth/rotate-session").status_code == 403
        assert client.post(SCORES[0], json=transaction_payload()).status_code == 403
        csrf = client.get(VERSIONED + "/auth/csrf").json()["csrf_token"]
        # Explicit cookie header exercises legacy mutation aliases without changing cookie scope.
        client.headers.update({"Cookie": f"{config.CSRF_COOKIE_NAME}={csrf}", config.CSRF_HEADER_NAME: csrf})
        assert client.post(VERSIONED + "/auth/rotate-session").status_code == 401
        responses = [client.post(path, json=transaction_payload()) for path in SCORES]
        assert all(response.status_code == 200 for response in responses)
        score = responses[0].json()
        assert all(response.json() == score for response in responses)
        assert score["human_review_required"] is True
        conflict = client.post(SCORES[-1], json={**transaction_payload(), "amount": 91})
        assert conflict.status_code == 409
        assert conflict.json() == {"error": {
            "code": "request_failed", "message": "transaction_id already exists with different data",
            "request_id": "phase2-test",
        }}
        validation = client.post(SCORES[-1], json={"transaction_id": "incomplete"})
        assert validation.status_code == 422
        assert validation.json()["error"]["code"] == "invalid_request"
        assert validation.json()["error"]["fields"]

        for prefix in ("", VERSIONED):
            assert client.get(prefix + "/transactions").json() == [score]
            assert client.get(prefix + "/transactions/missing").status_code == 404
            assert client.get(prefix + "/evidence/missing").status_code == 404
            assert client.post(prefix + "/evidence", json={"transaction_id": "missing"}).status_code == 404
            assert client.get(prefix + "/metrics").json()["status"] == "not_trained"
            stored = client.get(prefix + "/transactions/txn-api").json()
            assert stored["score"] == score
            draft = client.post(prefix + "/evidence", json={"transaction_id": "txn-api"})
            assert draft.status_code == 200
            assert client.get(prefix + "/evidence/txn-api").json() == draft.json()
            packet = draft.json()["packet"]
            assert packet["case_id"] == "txn-api"
            assert packet["human_approval_required"] is True
            assert client.get(prefix + "/transactions/txn-api").json()["evidence_reference"] == "txn-api"
        for path in HEALTH:
            assert client.get(path).json() == {"status": "ok", "human_review_required": True}
        for path in READINESS:
            response = client.get(path)
            assert response.status_code == 200
            assert response.json()["status"] == "ready"
        for path in MODEL:
            assert client.get(path).json()["status"] == "trained"
        settings = client.get(VERSIONED + "/system/settings").json()
        assert set(settings) == {"workspace", "preview", "read_only", "role", "security", "rules"}
        assert settings["preview"] is True and settings["read_only"] is False


def test_hosted_entry_point_is_read_only_and_seeds_isolated_data(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    script = """
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from app import config

scratch = Path(sys.argv[1])
config.PROJECT_DIR = scratch
config.DATABASE_PATH = scratch / "hosted.sqlite3"
dist = scratch / "frontend" / "dist"
dist.mkdir(parents=True)
(dist / "index.html").write_text("<main>demo fixture</main>", encoding="utf8")
from app.hosted import app

with TestClient(app) as client:
    assert "demo fixture" in client.get("/").text
    assert client.get("/api/v1/system/readiness").json()["status"] == "ready"
    assert client.get("/api/v1/system/settings").json()["read_only"] is True
    assert client.get("/api/v1/metrics").json()["status"] == "demo"
    rows = client.get("/api/v1/transactions").json()
    assert rows and all(row["transaction_id"].startswith("DEMO-") for row in rows)
    for path in ("/score", "/api/v1/transactions/score", "/evidence", "/api/v1/evidence", "/api/v1/auth/login"):
        response = client.post(path, json={})
        assert response.status_code == 403
        assert response.json() == {"error": {"message": "The hosted demo is read-only."}}
    jobs = "/api/v1/jobs/" + "0" * 32
    assert client.get(jobs).status_code == 404
    assert client.get("/ops/metrics", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 404
    assert client.get("/ops/readiness", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 404
    assert client.post("/api/v1/ingestion/batch/async", json={}).status_code == 403
    cases = "/api/v1/cases"
    case_id = cases + "/" + "0" * 32
    for private in (cases, case_id, case_id + "/audit", case_id + "/reviews/2", case_id + "/evidence/" + "0" * 32):
        assert client.get(private).status_code == 404
    for path in (cases, case_id + "/actions"):
        assert client.post(path, json={}).status_code == 403
    assert client.get("/transactions").json() == rows
assert config.DATABASE_PATH.is_file()
"""
    env = {
        **os.environ,
        "PYTHONPATH": str(backend),
        "PYTHONDONTWRITEBYTECODE": "1",
        "SENTINEL_HOSTED_DEMO": "1",
        "SENTINEL_LOCAL_PREVIEW": "0",
        "SENTINEL_ENABLE_BACKGROUND_JOBS": "1",
        "SENTINEL_ENABLE_OBSERVABILITY": "1",
        "SENTINEL_ENABLE_INVESTIGATIONS": "1",
        "SENTINEL_ENABLE_REDIS_QUOTA": "1",
        "SENTINEL_ENABLE_REDIS_CACHE": "1",
        "SENTINEL_INFRA_NAMESPACE": "",
        "SENTINEL_MODEL_PATH": str(tmp_path / "absent-model.pkl"),
        "SENTINEL_MODEL_METADATA_PATH": str(tmp_path / "absent-model.json"),
    }
    completed = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
