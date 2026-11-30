"""Reset the password for an existing Sentinel admin account."""

from __future__ import annotations

import argparse
import getpass
import sys

from app.models.db import DatabaseError, get_user_by_username, init_db
from app.security.passwords import hash_password
from app.config import DATABASE_PATH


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

    init_db()

    try:
        user = get_user_by_username(args.username)

        if user is None:
            print(f"User not found: {args.username}", file=sys.stderr)
            return 1

        if user["role"] != "ADMIN":
            print("The specified user is not an ADMIN.", file=sys.stderr)
            return 1

        from app.models.db import _connect

        with _connect(DATABASE_PATH) as connection:
            connection.execute(
                """
                UPDATE users
                SET password_hash = ?, updated_at = datetime('now')
                WHERE id = ?
                """,
                (hash_password(password), user["id"]),
            )

        # Revoke existing sessions so the password reset takes effect
        # cleanly across existing browser sessions.
        with _connect(DATABASE_PATH) as connection:
            connection.execute(
                """
                UPDATE sessions
                SET revoked_at = datetime('now')
                WHERE user_id = ? AND revoked_at IS NULL
                """,
                (user["id"],),
            )

        print(f"Password reset successfully for {user['username']}.")
        print("Existing sessions were revoked.")
        return 0

    except DatabaseError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())