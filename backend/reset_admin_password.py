"""Reset the password for an existing Sentinel admin account."""

from __future__ import annotations

import argparse
import getpass
import sys

from app.storage import DatabaseError
from app.security.admin import reset_admin_as_database_operator


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Reset the password for an existing Sentinel user"
    )
    parser.add_argument(
        "--username",
        required=True,
        help="Existing Sentinel username or email",
    )
    args = parser.parse_args()

    password = getpass.getpass("New admin password: ")
    confirmation = getpass.getpass("Confirm new admin password: ")

    if not password or password != confirmation:
        print("Passwords did not match.", file=sys.stderr)
        return 2

    try:
        user = reset_admin_as_database_operator(args.username, password)

        print(f"Password reset successfully for {user['username']}.")
        print("Existing sessions were revoked.")
        return 0

    except DatabaseError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
