"""Create the first local Sentinel administrator without exposing a password."""

from __future__ import annotations

import argparse
import getpass
import sys

from app.storage import DatabaseError
from app.security.admin import create_admin_as_database_operator


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a Sentinel ADMIN account")
    parser.add_argument("--username", required=True, help="Admin username or email")
    args = parser.parse_args()
    password = getpass.getpass("Admin password: ")
    confirmation = getpass.getpass("Confirm admin password: ")
    if not password or password != confirmation:
        print("Passwords did not match.", file=sys.stderr)
        return 2
    try:
        user = create_admin_as_database_operator(args.username, password)
    except DatabaseError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Created ADMIN user {user['username']} (id={user['id']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
