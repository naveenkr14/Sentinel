"""Perform authorized investigation operations from a backend shell."""

import argparse
import getpass
import re
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError

from app import storage
from app.investigations import access, records, workflow
from app.investigations.schemas import CaseAction, CaseCreate
from app.security.admin import authenticate_operator


def _case_id(value):
    if re.fullmatch(r"[a-f0-9]{32}", value) is None:
        raise argparse.ArgumentTypeError("Use a 32-character investigation identifier")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    creation = actions.add_parser("create")
    creation.add_argument("json_file", type=Path)
    mutation = actions.add_parser("act")
    mutation.add_argument("case_id", type=_case_id)
    mutation.add_argument("json_file", type=Path)
    listing = actions.add_parser("list")
    listing.add_argument("--after-id", type=_case_id)
    for name in ("show", "audit", "evidence", "review"):
        command = actions.add_parser(name)
        command.add_argument("case_id", type=_case_id)
        if name == "audit":
            command.add_argument("--after-version", type=int, default=0)
        elif name == "evidence":
            command.add_argument("evidence_id", type=_case_id)
        elif name == "review":
            command.add_argument("submitted_version", type=int)
    args = parser.parse_args()
    try:
        access.require_enabled()
        user = authenticate_operator(args.actor, getpass.getpass("Operator password: "))
        actor = access.CasePrincipal(user.user_id, verified_password_hash=user.verified_hash)
        request_id = str(uuid4())
        match args.action:
            case "create":
                result = workflow.create_case(actor, CaseCreate.model_validate_json(args.json_file.read_bytes()),
                                              request_id=request_id)
            case "act":
                command = TypeAdapter(CaseAction).validate_json(args.json_file.read_bytes())
                result = workflow.execute_action(actor, args.case_id, command, request_id=request_id)
            case "list":
                result = records.list_cases(actor, after_id=args.after_id)
            case "show":
                result = records.get_case(actor, args.case_id)
            case "audit":
                if not 0 <= args.after_version <= 2_147_483_647:
                    parser.error("Invalid audit cursor")
                result = records.get_audit(actor, args.case_id, after_version=args.after_version)
            case "evidence":
                result = records.get_evidence(actor, args.case_id, args.evidence_id)
            case "review":
                if not 2 <= args.submitted_version <= 2_147_483_647:
                    parser.error("Invalid submitted version")
                result = records.get_review(actor, args.case_id, args.submitted_version)
    except HTTPException as error:
        parser.exit(1, f"{error.detail}\n")
    except (ValidationError, OSError):
        parser.exit(1, "Could not read a valid investigation request from the JSON file\n")
    except storage.DatabaseError as error:
        parser.exit(1, f"{error}\n")
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
