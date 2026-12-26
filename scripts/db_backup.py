"""
Database Backup & Restore Utility for KI.AI.
Supports local SQLite backups/restores and managed PostgreSQL (pg_dump / psql) when DATABASE_URL is configured.
"""

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from config import settings
from database.db_adapter import is_postgres_url, normalize_database_url


def run_backup(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    db_url = normalize_database_url()
    if is_postgres_url(db_url):
        if not shutil.which("pg_dump"):
            raise RuntimeError("pg_dump binary not found on PATH for PostgreSQL backup.")
        dest = out_dir / f"ki_ai_pg_{ts}.dump"
        subprocess.run(["pg_dump", "--format=custom", "--file", str(dest), db_url], check=True)
        return dest

    src = Path(settings.DATABASE_PATH)
    if not src.exists():
        raise FileNotFoundError(f"SQLite DB not found at {src}")
    dest = out_dir / f"ki_ai_sqlite_{ts}.db"
    shutil.copy2(src, dest)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KI.AI Database Backup")
    parser.add_argument("--out", default="backups", help="Destination backup directory")
    args = parser.parse_args()
    path = run_backup(Path(args.out))
    print(f"Backup created successfully: {path}")
