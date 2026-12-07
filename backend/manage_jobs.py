"""Operate Sentinel background jobs from an authenticated backend shell."""

import argparse
import getpass
import json

from fastapi import HTTPException

from app.jobs import store, work
from app.security import admin, policy
from app.storage import DatabaseError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    submit = actions.add_parser("draft-evidence")
    submit.add_argument("transaction_id")
    submit.add_argument("--idempotency-key", required=True)
    for name in ("show-own", "inspect", "retry-failed"):
        actions.add_parser(name).add_argument("job_id")
    args = parser.parse_args()
    try:
        store.require_enabled()
        actor = admin.authenticate_operator(args.actor, getpass.getpass("Operator password: "))
        match args.action:
            case "draft-evidence":
                result = {"job_id": work.submit_evidence(actor, args.transaction_id, args.idempotency_key)}
            case "show-own":
                result = admin._administer(actor, policy.EVIDENCE_GENERATE,
                                           lambda tx: store.owned(tx, args.job_id, user_id=actor.user_id), write=False)
            case "inspect":
                result = store.inspect(actor, args.job_id)
            case "retry-failed":
                result = store.retry_failed(actor, args.job_id)
    except HTTPException as exc:
        parser.exit(1, f"{exc.detail}\n")
    except DatabaseError as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
