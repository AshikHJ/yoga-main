"""
Controlled Administrator Setup Command for KI.AI.

Usage:
    python3 scripts/create_admin.py
or non-interactive (via environment variables):
    KI_ADMIN_EMAIL="admin@yourdomain.com" KI_ADMIN_NAME="Admin" KI_ADMIN_PASSWORD="..." python3 scripts/create_admin.py

Never stores or prints plaintext passwords. Enforces >= 12 character strong password.
"""

import getpass
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from database.database import Database


def main() -> int:
    email = (os.environ.get("KI_ADMIN_EMAIL") or "").strip().lower()
    name = (os.environ.get("KI_ADMIN_NAME") or "").strip()
    password = os.environ.get("KI_ADMIN_PASSWORD") or ""

    if not email:
        email = input("Administrator email: ").strip().lower()
    if not email or "@" not in email:
        print("Error: A valid email address is required.")
        return 1

    if not name:
        name = input("Administrator full name [KI.AI Admin]: ").strip() or "KI.AI Admin"

    if not password:
        p1 = getpass.getpass("Administrator password (min 12 chars, letters + digits): ")
        p2 = getpass.getpass("Confirm administrator password: ")
        if p1 != p2:
            print("Error: Passwords do not match.")
            return 1
        password = p1

    db = Database()
    ok, msg, user = db.create_or_promote_admin(name=name, email=email, password=password)
    if not ok or not user:
        print(f"Error: {msg}")
        return 1

    print(f"Administrator configured cleanly: id={user['id']}, email={user['email']}, backend={db.backend}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
