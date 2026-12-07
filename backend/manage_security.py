"""Administer Sentinel accounts from a trusted backend shell."""

import argparse
import getpass
import json

from app.security import admin, policy
from app.storage import DatabaseError


def _new_password():
    entered = getpass.getpass("New password: ")
    if not entered or len(entered) > 1024 or entered != getpass.getpass("Confirm new password: "):
        raise DatabaseError("Enter a matching, non-empty password of at most 1024 characters")
    return entered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True, help="Existing operator username")
    commands = parser.add_subparsers(dest="action", required=True)
    listing = commands.add_parser("list-users")
    listing.add_argument("--after-id", type=int, default=0)
    commands.add_parser("list-events")
    for action in ("create-user", "assign-role", "disable-user", "enable-user", "reset-password", "revoke-sessions"):
        command = commands.add_parser(action)
        command.add_argument("username")
        if action in {"create-user", "assign-role"}:
            command.add_argument("--role", required=True, choices=sorted(policy.ROLE_PERMISSIONS))
    args = parser.parse_args()
    try:
        actor = admin.authenticate_operator(args.actor, getpass.getpass("Operator password: "))
        match args.action:
            case "list-users":
                result = admin.list_users(actor, args.after_id)
            case "list-events":
                result = admin.list_events(actor)
            case "create-user":
                result = admin.create_user(actor, args.username, _new_password(), args.role)
            case "assign-role":
                result = admin.change_user(actor, args.username, role=args.role)
            case "disable-user" | "enable-user":
                result = admin.change_user(actor, args.username,
                                           status="DISABLED" if args.action == "disable-user" else "ACTIVE")
            case "reset-password":
                result = admin.reset_password(actor, args.username, _new_password())
            case "revoke-sessions":
                result = admin.revoke_sessions(actor, args.username)
    except DatabaseError as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, default=str, indent=2))


if __name__ == "__main__":
    main()
