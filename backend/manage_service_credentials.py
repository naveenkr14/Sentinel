"""Create, inspect, rotate or revoke service credentials from a trusted backend shell."""

import argparse
import getpass
import json

from app.ingestion import credentials
from app.security.admin import authenticate_operator
from app.storage import DatabaseError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    creation = commands.add_parser("create")
    creation.add_argument("--label", required=True)
    creation.add_argument("--scope", action="append", choices=sorted(credentials.SCOPES), required=True)
    creation.add_argument("--days", type=int, default=30)
    listing = commands.add_parser("list")
    listing.add_argument("--after-id", default="")
    rotation = commands.add_parser("rotate")
    rotation.add_argument("identifier")
    rotation.add_argument("--days", type=int, default=30)
    revocation = commands.add_parser("revoke")
    revocation.add_argument("identifier")
    args = parser.parse_args()
    try:
        actor = authenticate_operator(args.actor, getpass.getpass("Operator password: "))
        match args.action:
            case "create":
                result = credentials.create(actor, args.label, args.scope, args.days)
            case "list":
                result = credentials.list_credentials(actor, args.after_id)
            case "rotate":
                result = credentials.rotate(actor, args.identifier, args.days)
            case "revoke":
                result = credentials.revoke(actor, args.identifier)
    except DatabaseError as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
