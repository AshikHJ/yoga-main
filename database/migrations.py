"""
Idempotent Database Migration & Backup Runner for KI.AI.
Supports both SQLite (local/dev) and PostgreSQL (Render / Supabase production).
Safely preserves all existing customer, pose, and session records.
"""

import logging
from pathlib import Path
import shutil
from datetime import datetime, timezone
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


MIGRATIONS: List[Dict[str, Any]] = [
    {
        "version": "001_user_auth_security_columns",
        "description": "Add role, email_verified, suspension, and TOTP 2FA columns to users",
        "table": "users",
        "columns": [
            ("role", "TEXT NOT NULL DEFAULT 'customer'"),
            ("email_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("is_active", "INTEGER NOT NULL DEFAULT 1"),
            ("is_suspended", "INTEGER NOT NULL DEFAULT 0"),
            ("suspended_reason", "TEXT"),
            ("totp_secret", "TEXT"),
            ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
            ("backup_codes_json", "TEXT"),
            ("last_login_at", "TIMESTAMP"),
        ],
    },
    {
        "version": "002_pose_metadata_columns",
        "description": "Add muscles, breathing, mistakes, contraindications, modifications, and WebP path to poses",
        "table": "poses",
        "columns": [
            ("photo_webp_path", "TEXT"),
            ("target_muscles", "TEXT"),
            ("breathing_instructions", "TEXT"),
            ("common_mistakes", "TEXT"),
            ("contraindications", "TEXT"),
            ("beginner_modifications", "TEXT"),
            ("advanced_variations", "TEXT"),
        ],
    },
    {
        "version": "003_sync_admin_role",
        "description": "Sync role='admin' for users with is_admin=1",
        "sql": "UPDATE users SET role = 'admin' WHERE is_admin = 1 AND role = 'customer';",
    },
    {
        "version": "004_teacher_verification_and_presence_columns",
        "description": "Add private certification path, verified contact flags, and online presence privacy columns",
        "table": "yoga_teacher_profiles",
        "columns": [
            ("private_cert_path", "TEXT DEFAULT ''"),
            ("phone_verified", "INTEGER NOT NULL DEFAULT 0"),
            ("email_verified_contact", "INTEGER NOT NULL DEFAULT 0"),
        ],
    },
    {
        "version": "005_user_presence_columns",
        "description": "Add privacy-gated last_seen_at and show_online_presence on users",
        "table": "users",
        "columns": [
            ("show_online_presence", "INTEGER NOT NULL DEFAULT 1"),
            ("last_seen_at", "TIMESTAMP"),
        ],
    },
    {
        "version": "006_user_phone_and_terms",
        "description": "Add optional phone number and privacy/terms acceptance timestamp to users",
        "table": "users",
        "columns": [
            ("phone", "TEXT DEFAULT ''"),
            ("terms_accepted_at", "TIMESTAMP"),
        ],
    },
]


def _get_existing_columns(conn, backend: str, table: str) -> List[str]:
    if backend == "postgresql":
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?;",
            (table,),
        ).fetchall()
        return [r["column_name"] if isinstance(r, dict) else r[0] for r in rows]
    rows = conn.execute(f"PRAGMA table_info({table});").fetchall()
    return [r["name"] for r in rows]


def _table_exists(conn, backend: str, table: str) -> bool:
    if backend == "postgresql":
        row = conn.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = ?;",
            (table,),
        ).fetchone()
        return row is not None
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?;",
        (table,),
    ).fetchone()
    return row is not None


def run_migrations(adapter, sqlite_schema_path: Path, postgres_schema_path: Path) -> List[str]:
    """
    Runs schema creation and ordered idempotent migrations without dropping data.
    Returns list of newly applied migration versions.
    """
    applied_now: List[str] = []
    backend = adapter.backend

    # 1. Pre-migrate existing tables before executing full CREATE TABLE/INDEX scripts
    #    so indexes on newly added columns succeed cleanly on existing DBs.
    with adapter.connection() as conn:
        for mig in MIGRATIONS:
            table = mig.get("table")
            if table and _table_exists(conn, backend, table):
                existing_cols = _get_existing_columns(conn, backend, table)
                for col_name, col_def in mig.get("columns", []):
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def};")

    # 2. Apply declarative schema (all CREATE TABLE IF NOT EXISTS & CREATE INDEX IF NOT EXISTS)
    schema_file = postgres_schema_path if backend == "postgresql" else sqlite_schema_path
    if schema_file.exists():
        sql_script = schema_file.read_text(encoding="utf-8")
        with adapter.connection() as conn:
            conn.executescript(sql_script)

    # 3. Record and run post-schema data migrations
    with adapter.connection() as conn:
        for mig in MIGRATIONS:
            ver = mig["version"]
            already = conn.execute(
                "SELECT version FROM schema_migrations WHERE version = ?;", (ver,)
            ).fetchone()
            if already:
                continue
            if "sql" in mig:
                conn.execute(mig["sql"])
            conn.execute(
                "INSERT INTO schema_migrations (version, description) VALUES (?, ?);",
                (ver, mig["description"]),
            )
            applied_now.append(ver)

    if applied_now:
        logger.info("Applied database migrations (%s): %s", backend, ", ".join(applied_now))
    return applied_now


def get_migration_status(adapter) -> List[Dict[str, Any]]:
    """Returns applied migration versions and timestamps."""
    with adapter.connection() as conn:
        rows = conn.execute(
            "SELECT version, description, applied_at FROM schema_migrations ORDER BY version ASC;"
        ).fetchall()
        return [dict(r) for r in rows]


def backup_sqlite_database(db_path: Path, backup_dir: Path) -> Path:
    """Creates a timestamped backup copy of a local SQLite database file."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"yoga_backup_{ts}.db"
    shutil.copy2(str(db_path), str(dest))
    return dest


if __name__ == "__main__":
    from database.database import Database

    db = Database()
    health = db.health_check()
    print(f"Database migrations completed. Backend={health.get('backend')}, ok={health.get('ok')}")
