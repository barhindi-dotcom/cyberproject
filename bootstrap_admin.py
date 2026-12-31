"""Promote the first Fantasy XI system administrator from the server console."""

import argparse
from getpass import GetPassWarning, getpass
from pathlib import Path
import sqlite3
import warnings

from database import Database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", help="An existing, password-enabled account")
    parser.add_argument("--database", type=Path, default=Path(__file__).with_name("fantasy.sqlite3"),
                        help="Path to the existing server database")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("The server database does not exist.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("Account password: ").encode("utf-8")
        Database(args.database).bootstrap_admin(args.username, password)
    except (GetPassWarning, EOFError, KeyboardInterrupt):
        parser.exit(1, "Promotion cancelled. Run this command in an interactive terminal.\n")
    except (ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Promotion failed: {error}\n")
    print(f"{args.username} is now the system administrator.")


if __name__ == "__main__":
    main()
