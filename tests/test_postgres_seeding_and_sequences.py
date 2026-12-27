"""
Regression tests for PostgreSQL sequence synchronization, idempotent Surya Namaskar
seeding, catalog integrity verification, and startup fail-fast behavior.
All tests run strictly against isolated test doubles / temp SQLite databases.
"""

import tempfile
from pathlib import Path

import pytest

from config import settings
from database.database import Database
from database.migrations import revoke_public_api_role_grants, sync_postgres_sequences


class _FakeCursorResult:
    def __init__(self, row=None, rows=None):
        self._row = row
        self._rows = rows or []

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _FakePostgresConn:
    """Isolated PostgreSQL connection double tracking sequence state and GRANT revokes."""

    def __init__(self, max_ids, seq_state):
        self.max_ids = dict(max_ids)
        self.seq_state = dict(seq_state)
        self.executed = []

    def execute(self, sql, params=()):
        self.executed.append((sql.strip(), params))
        s = sql.strip()
        if "FROM information_schema.columns" in s:
            return _FakeCursorResult(rows=[
                {"table_name": "poses", "column_name": "id"},
                {"table_name": "pose_rules", "column_name": "id"},
                {"table_name": "users", "column_name": "id"},
                {"table_name": "practice_sessions", "column_name": "id"},
            ])
        if "SELECT pg_get_serial_sequence" in s:
            tbl, col = params
            return _FakeCursorResult(row={"seq_name": f"public.{tbl}_{col}_seq"})
        if s.startswith("SELECT MAX("):
            # Format: SELECT MAX(id) AS max_id FROM poses;
            tbl = s.split("FROM ")[1].rstrip(";").strip()
            return _FakeCursorResult(row={"max_id": self.max_ids.get(tbl)})
        if s.startswith("SELECT setval("):
            if len(params) == 2:
                seq_name, val = params
                self.seq_state[seq_name] = (val, True)
            else:
                seq_name = params[0]
                self.seq_state[seq_name] = (1, False)
            return _FakeCursorResult(row={"setval": self.seq_state[seq_name][0]})
        return _FakeCursorResult()


def test_sync_postgres_sequences_repairs_out_of_sync_poses_seq():
    fake_conn = _FakePostgresConn(
        max_ids={"poses": 12, "pose_rules": 59, "users": 0, "practice_sessions": None},
        seq_state={
            "public.poses_id_seq": (4, True),  # Exact bug state observed prior to fix
            "public.pose_rules_id_seq": (59, True),
            "public.users_id_seq": (1, False),
            "public.practice_sessions_id_seq": (1, False),
        },
    )

    synced = sync_postgres_sequences(fake_conn)
    assert "poses.id->12" in synced
    assert fake_conn.seq_state["public.poses_id_seq"] == (12, True)
    assert fake_conn.seq_state["public.pose_rules_id_seq"] == (59, True)
    assert fake_conn.seq_state["public.practice_sessions_id_seq"] == (1, False)


def test_revoke_public_api_role_grants_emits_idempotent_revoke_block():
    fake_conn = _FakePostgresConn(max_ids={}, seq_state={})
    revoke_public_api_role_grants(fake_conn)
    assert len(fake_conn.executed) == 1
    sql_text = fake_conn.executed[0][0]
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon" in sql_text
    assert "REVOKE ALL ON ALL TABLE" in sql_text or "FROM authenticated" in sql_text


def test_repeated_seeding_and_restarts_produce_24_poses_97_rules_zero_users():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = Path(tmpdir) / "repeat_seed.db"
        db1 = Database(db_path=db_file)
        db2 = Database(db_path=db_file)
        db2.seed_initial_poses()
        db2.seed_surya_namaskar_poses()
        db2.sync_pose_photo_paths()
        db2.verify_catalog_integrity()

        assert len(db2.get_all_users()) == 0
        poses = db2.get_all_poses()
        assert len(poses) == 24
        assert len({p["id"] for p in poses}) == 24
        assert len({p["name"] for p in poses}) == 24
        assert sum(len(p.get("rules") or []) for p in poses) == 97
        assert all((p.get("photo_webp_path") or "").endswith(".webp") for p in poses)


def test_seed_surya_namaskar_repairs_missing_rules_on_existing_pose():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = Path(tmpdir) / "repair_rules.db"
        d = Database(db_path=db_file)
        with d.get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM poses WHERE name = 'Step 1: Pranamasana';"
            ).fetchone()
            surya1_id = row["id"]
            conn.execute("DELETE FROM pose_rules WHERE pose_id = ?;", (surya1_id,))

        d.seed_surya_namaskar_poses()
        poses = d.get_all_poses()
        assert len(poses) == 24
        assert sum(len(p.get("rules") or []) for p in poses) == 97


def test_verify_catalog_integrity_fails_fast_when_production_catalog_incomplete(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = Path(tmpdir) / "incomplete_prod.db"
        d = Database(db_path=db_file)
        with d.get_connection() as conn:
            conn.execute("DELETE FROM poses WHERE category = 'Surya Namaskar';")

        monkeypatch.setattr(settings, "REQUIRE_POSTGRES", True)
        with pytest.raises(RuntimeError, match="Incomplete yoga catalog detected"):
            d.verify_catalog_integrity()
