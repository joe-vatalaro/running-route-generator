import argparse
import secrets

from app.config import DAILY_SEARCH_CAP, PUBLIC_BASE_URL
from app.db import connect, create_token, init_db, list_tokens, revoke_token


def main() -> None:
    parser = argparse.ArgumentParser(description="Create, list and revoke access tokens")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("name")
    create.add_argument("--cap", type=int, default=DAILY_SEARCH_CAP)
    sub.add_parser("list")
    revoke = sub.add_parser("revoke")
    revoke.add_argument("name")
    args = parser.parse_args()

    connection = connect()
    init_db(connection)
    if args.command == "create":
        token = secrets.token_urlsafe(32)
        create_token(connection, args.name, token, args.cap)
        print(f"{PUBLIC_BASE_URL}/#t={token}")
    elif args.command == "list":
        for row in list_tokens(connection):
            status = "revoked" if row["revoked_at"] else "active"
            print(f"{row['name']}\t{status}\tcap={row['daily_cap']}\tuses={row['use_count']}\tlast={row['last_used']}")
    elif args.command == "revoke":
        if revoke_token(connection, args.name):
            print(f"revoked {args.name}")
        else:
            raise SystemExit(f"no active token named {args.name}")


if __name__ == "__main__":
    main()
