"""Provision synthetic load identities only in an empty, verified local rehearsal."""

import argparse
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app import config, storage
from app.ingestion import credentials
from app.investigations import access, workflow
from app.investigations.schemas import CaseAssign, CaseCreate
from app.models.schemas import RuleResult, ScoreResponse, Transaction
from app.security.admin import Operator
from app.security.passwords import hash_password
from app.security.persistence import security_write
from scripts.simulate_investigation import fictional_transaction


def verify_target(host, token, run):
    parts = urlsplit(host)
    if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port
            or parts.path or parts.query or parts.fragment or parts.username or parts.password):
        raise ValueError("Use a literal loopback rehearsal origin with an explicit port")
    if len(token) < 32 or len(run) != 32:
        raise ValueError("A private monitoring token and unique rehearsal ID are required")
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=4) as client:
        result = client.get(host + "/ops/readiness", headers={"Authorization": "Bearer " + token})
        result.raise_for_status()
        if result.json().get("rehearsal") != run:
            raise ValueError("This API does not confirm the configured rehearsal identity")


def seed(count):
    mode = urlsplit(config.DATABASE_URL)
    if (config.STORAGE_BACKEND != "postgresql" or mode.hostname != "127.0.0.1"
            or mode.port != int(os.environ["SENTINEL_DEV_POSTGRES_PORT"]) or mode.path != "/sentinel_dev"
            or not config.INVESTIGATIONS_ENABLED or config.LOCAL_PREVIEW or config.DEMO_DATA):
        raise ValueError("Use the disposable authenticated Compose database")
    storage.init_db()
    with security_write(read_only=True) as tx:
        if any(tx.execute(f"SELECT EXISTS (SELECT 1 FROM {table})").scalar_one()
               for table in ("users", "transactions", "service_credentials", "investigation_cases")):
            raise ValueError("This load fixture requires an empty database")
    password = token_urlsafe(32)
    encoded = hash_password(password)
    administrator = storage.create_user("load-supervisor@example.invalid", encoded, "ADMIN")
    operator = Operator(administrator["id"], encoded)
    manager = access.CasePrincipal(operator.user_id, verified_password_hash=encoded)
    users = []
    for index in range(count):
        suffix = uuid4().hex
        name = f"load-{index}@example.invalid"
        user = storage.create_user(name, encoded, "ANALYST")
        key = credentials.create(operator, f"Fictional load user {index}", [credentials.INGEST, credentials.BATCH], 1)
        tx = Transaction.model_validate(fictional_transaction(f"FIXTURE-{suffix}"))
        score = ScoreResponse(transaction_id=tx.transaction_id, merchant_id=tx.merchant_id, amount=tx.amount,
                              timestamp=tx.timestamp, currency=tx.currency, is_disputed=True, model_probability=.2,
                              risk_score=20, threshold=.5, decision="REVIEW", reason="Fictional fixture", rules=RuleResult())
        storage.save_transaction(tx, score)
        case = workflow.create_case(manager, CaseCreate(primary_transaction_id=tx.transaction_id,
                                        title="Fictional load case", reason="Exercise isolated investigation workload"),
                                    request_id=uuid4().hex)
        case = workflow.execute_action(manager, case.id, CaseAssign(action="assign", expected_version=1,
                                       analyst_id=user["id"], rationale="Assign the fictional fixture"), request_id=uuid4().hex)
        users.append({"username": name, "password": password, "key": key["key"], "transaction_id": tx.transaction_id,
                      "case_id": case.id})
    return users


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="http://127.0.0.1:18000")
    parser.add_argument("--users", type=int, default=25, choices=range(1, 101), metavar="1–100")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    token, run = os.environ["SENTINEL_OPS_TOKEN"], os.environ["SENTINEL_REHEARSAL_ID"]
    if args.output.exists():
        parser.error("Choose a new private fixture file")
    verify_target(args.host, token, run)
    signing = json.loads(os.environ["SENTINEL_WEBHOOK_SECRETS"])["fictional"]
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump({"host": args.host, "rehearsal": run, "ops_token": token, "webhook_secret": signing,
                   "users": seed(args.users)}, handle)
    print(f"Created {args.users} disposable test identities. The private fixture file contains temporary credentials.")


if __name__ == "__main__":
    main()
