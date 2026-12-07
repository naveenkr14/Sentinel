"""Run the full investigation workflow with fictional data in disposable local SQLite."""

import json
import os
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory


def fictional_transaction(identifier):
    return {
        "transaction_id": identifier, "merchant_id": "FICTIONAL-MERCHANT",
        "amount": 42.50, "currency": "USD", "timestamp": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
        "is_disputed": True, "Time": 10., **{f"V{feature}": 0. for feature in range(1, 29)},
    }


def walkthrough():
    from fastapi.testclient import TestClient

    from app import storage
    from app.main import app
    from app.security import admin
    from app.security.passwords import hash_password

    accounts = {}
    for label in ("analyst", "supervisor", "approver"):
        accounts[label] = (f"{label}@example.invalid", token_urlsafe(24))
    operator = storage.create_user("bootstrap@example.invalid", hash_password(token_urlsafe(24)), "ADMIN")
    provisioner = admin.Operator(operator["id"], operator["password_hash"])
    analyst_name, analyst_password = accounts["analyst"]
    analyst_user = admin.create_user(provisioner, analyst_name, analyst_password, "FRAUD_ANALYST")
    for label in ("supervisor", "approver"):
        username, password = accounts[label]
        admin.create_user(provisioner, username, password, "SUPERVISOR")

    with ExitStack() as stack:
        def sign_in(label):
            username, password = accounts[label]
            client = stack.enter_context(TestClient(app))
            client.post("/api/v1/auth/login", json={"username": username, "password": password}).raise_for_status()
            client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/csrf").json()["csrf_token"]
            return client

        analyst, supervisor, approver = (sign_in(label) for label in ("analyst", "supervisor", "approver"))
        path = "/api/v1"
        transaction = fictional_transaction("FICTIONAL-INVESTIGATION-001")
        score = analyst.post(path + "/transactions/score", json=transaction).raise_for_status().json()
        case = analyst.post(path + "/cases", json={
            "primary_transaction_id": transaction["transaction_id"], "title": "Fictional investigation",
            "reason": "Review this disputed example", "priority": "HIGH",
        }).raise_for_status().json()
        location = f"{path}/cases/{case['id']}"
        states = [case["status"]]

        def act(client, name, **fields):
            nonlocal case
            case = client.post(location + "/actions", json={
                "action": name, "expected_version": case["version"], **fields,
            }).raise_for_status().json()
            if case["status"] != states[-1]:
                states.append(case["status"])
            return case

        act(supervisor, "assign", analyst_id=analyst_user["id"], rationale="Assign the fictional review.")
        act(analyst, "start", rationale="Review the stored transaction and supporting facts.")
        act(analyst, "add_note", content="The transaction record and timestamp were verified.")
        analyst.post(path + "/evidence", json={"transaction_id": transaction["transaction_id"]}).raise_for_status()
        act(analyst, "link_evidence", draft_id=transaction["transaction_id"],
            rationale="Preserve the existing grounded draft.")
        audit = analyst.get(location + "/audit").raise_for_status().json()
        evidence_id = audit["items"][-1]["metadata"]["evidence_id"]
        first = act(analyst, "submit_review", findings="The stored record supports a review.",
                    evidence_ids=[evidence_id], proposed_resolution="INSUFFICIENT_EVIDENCE",
                    rationale="The initial findings did not explain which facts were absent.")["version"]
        act(supervisor, "review", submitted_version=first, decision="REQUEST_CHANGES",
            rationale="Describe which evidence is absent.")
        act(analyst, "add_note", content="The record has no information about delivery or authorization.")
        final_submission = act(analyst, "submit_review", findings="The historical record cannot establish authorization.",
                               evidence_ids=[evidence_id], proposed_resolution="INSUFFICIENT_EVIDENCE",
                               rationale="The fictional source lacks independent authorization evidence.")["version"]
        act(approver, "review", submitted_version=final_submission, decision="APPROVE",
            rationale="The evidence and findings support the proposed internal outcome.")
        act(approver, "resolve", submitted_version=final_submission, rationale="Record the approved internal outcome.")
        audit = approver.get(location + "/audit").raise_for_status().json()["items"]
        review = approver.get(f"{location}/reviews/{final_submission}").raise_for_status().json()
        snapshot = approver.get(f"{location}/evidence/{evidence_id}").raise_for_status().json()
        stored = approver.get(f"{path}/transactions/{transaction['transaction_id']}").raise_for_status().json()
        assert stored["score"] == score and review["submitted_by"] != review["reviewer_id"]
        assert snapshot["packet"]["human_approval_required"] is True
        assert [event["version"] for event in audit] == list(range(1, case["version"] + 1))
        return {
            "case_id": case["id"], "states": states, "resolution": case["resolution"],
            "audit_events": [event["event_type"] for event in audit],
            "human_approval_required": snapshot["packet"]["human_approval_required"],
            "evidence_sha256": snapshot["snapshot_sha256"], "stored_score_preserved": True,
        }


def main():
    with TemporaryDirectory(prefix="sentinel-investigation-") as scratch:
        os.environ.update(SENTINEL_STORAGE_BACKEND="sqlite",
                          SENTINEL_DATABASE_PATH=str(Path(scratch) / "fictional.sqlite3"),
                          SENTINEL_HOSTED_DEMO="0", SENTINEL_LOCAL_PREVIEW="0", SENTINEL_ENVIRONMENT="development",
                          SENTINEL_COOKIE_SECURE="false", SENTINEL_ENABLE_INVESTIGATIONS="1",
                          SENTINEL_ENABLE_ANTHROPIC="false", SENTINEL_ENABLE_INGESTION="0",
                          SENTINEL_ENABLE_REDIS_QUOTA="0", SENTINEL_ENABLE_REDIS_CACHE="0",
                          SENTINEL_ENABLE_BACKGROUND_JOBS="0")
        result = walkthrough()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
