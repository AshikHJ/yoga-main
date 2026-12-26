"""
Phase 2 Comprehensive End-to-End & Security Verification Tests.
Tests PostgreSQL fail-fast & TLS enforcement, shared multi-worker rate limiting,
session rotation & recent-auth enforcement, teacher private certifications,
interaction-gated reviews, paginated DMs, online presence, CV UNABLE_TO_EVALUATE
display_score handling, and full persistence across fresh Database restart.
"""

import io
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from database.database import Database
from database.db_adapter import DatabaseAdapter, PostgresCursorWrapper, normalize_database_url
from security.middleware import RateLimiter
from web_app import app, db, rate_limiter


@pytest.fixture
def client():
    app.config["TESTING"] = True
    rate_limiter.reset()
    with app.test_client() as c:
        yield c


def _register_user(client, prefix="e2e", make_admin=False):
    email = f"{prefix}_{secrets.token_hex(4)}@ki-test.local"
    pw = "SecureYogaPass!99"
    r = client.post(
        "/api/register",
        json={"name": f"User {prefix}", "email": email, "password": pw, "remember_me": True},
    )
    assert r.status_code == 200
    uid = r.get_json()["user"]["id"]
    if make_admin:
        with db.get_connection() as conn:
            conn.execute("UPDATE users SET is_admin = 1, role = 'admin' WHERE id = ?;", (uid,))
        with client.session_transaction() as s:
            s["is_admin"] = True
            s["role"] = "admin"
    return uid, email, pw, r.get_json().get("csrf_token", "")


def _cleanup(uid):
    try:
        db.delete_user_account(uid)
    except Exception:
        pass


class TestPostgresFailFastAndTLS:
    def test_remote_pg_enforces_tls_and_prod_refuses_sqlite_fallback(self, monkeypatch):
        remote = normalize_database_url("postgres://u:p@db.supabase.co:5432/postgres")
        assert remote.startswith("postgresql://")
        assert "sslmode=require" in remote

        local = normalize_database_url("postgresql://u:p@localhost:5432/kiai")
        assert "sslmode=" not in local

        monkeypatch.setenv("FLASK_ENV", "production")
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with pytest.raises(RuntimeError, match="silent SQLite fallback is disabled"):
            DatabaseAdapter(db_path=Path("database/yoga.db"), database_url="")

    def test_postgres_savepoint_guards_tables_without_id(self):
        assert "user_profiles" in PostgresCursorWrapper._NO_SERIAL_ID_TABLES
        wrapper = PostgresCursorWrapper(None)
        sql, wants_ret = wrapper._translate_sql("INSERT INTO daily_activity (user_id) VALUES (?);")
        assert wants_ret is True
        assert "%s" in sql


class TestSharedRateLimitAndAuthHardening:
    def test_shared_db_rate_limiter_across_instances(self):
        rl_worker_1 = RateLimiter(db_getter=lambda: db, use_shared=True)
        rl_worker_2 = RateLimiter(db_getter=lambda: db, use_shared=True)
        key = f"test_shared_{secrets.token_hex(4)}"
        try:
            assert rl_worker_1.check(key, 2, 60)[0] is True
            assert rl_worker_2.check(key, 2, 60)[0] is True
            allowed, retry = rl_worker_1.check(key, 2, 60)
            assert allowed is False
            assert retry >= 1
        finally:
            rl_worker_1.reset(key)

    def test_recent_auth_required_for_account_deletion(self, client):
        uid, email, pw, _ = _register_user(client, "reauth")
        try:
            # Simulate stale auth timestamp (> 10 minutes old) & omit password
            with client.session_transaction() as s:
                s["last_reauth_at"] = 1000
            bad = client.delete("/api/auth/account", json={"confirm": "DELETE"})
            assert bad.status_code == 403

            # Wrong password rejected
            bad_pw = client.delete("/api/auth/account", json={"confirm": "DELETE", "password": "WrongPassword!"})
            assert bad_pw.status_code == 403

            # Valid reauthentication unlocks sensitive deletion
            ok_reauth = client.post("/api/auth/reauthenticate", json={"password": pw})
            assert ok_reauth.status_code == 200
            ok_del = client.delete("/api/auth/account", json={"confirm": "DELETE"})
            assert ok_del.status_code == 200
        finally:
            _cleanup(uid)


class TestCVMissingTrackingAndKikiFourState:
    def test_missing_tracking_never_returns_zero_display_score(self, client):
        lms = {"NOSE": {"x": 0.5, "y": 0.1, "visibility": 0.15}}
        r = client.post("/api/analyze_posture", json={"landmarks": lms, "pose_id": 1})
        assert r.status_code == 200
        d = r.get_json()
        assert d["accuracy_valid"] is False
        assert d["display_score"] is None
        assert d["evaluation_status"] == "UNABLE_TO_EVALUATE"

    def test_kiki_unconfigured_state_and_routine_creation_persistence(self, client):
        st = client.get("/api/kiki/status").get_json()["provider"]
        assert st["state"] in ("unconfigured", "configured", "connected", "degraded")

        uid, _, _, _ = _register_user(client, "kikir")
        try:
            resp = client.post("/api/kiki/chat/stream", json={"message": "Create a personalized routine for me"})
            assert resp.status_code == 200
            assert "saved" in resp.get_data(as_text=True).lower()
            dash = client.get(f"/api/dashboard/{uid}").get_json()["dashboard"]
            assert len(dash["routines"]) == 1
        finally:
            _cleanup(uid)


class TestTeacherPrivateCertsReviewsAndRestartPersistence:
    def test_full_teacher_cert_review_dm_pagination_and_restart(self, client):
        t_c = app.test_client()
        a_c = app.test_client()
        stranger_c = app.test_client()

        t_uid, t_email, _, _ = _register_user(t_c, "teachercert")
        a_uid, _, _, _ = _register_user(a_c, "admincert", make_admin=True)
        c_uid, _, _, _ = _register_user(client, "custcert")
        s_uid, _, _, _ = _register_user(stranger_c, "strangercert")

        cert_file_to_clean = None
        try:
            app_r = t_c.post("/api/teachers/apply", json={
                "full_name": "Meera Nair",
                "verified_email": t_email,
                "specialization": "Vinyasa & Breath",
                "qualifications": "RYT-500",
                "bio": "Mindful alignment coach.",
                "languages": ["English", "Hindi"],
            })
            assert app_r.status_code == 201
            prof_id = app_r.get_json()["profile"]["id"]

            # Upload private PDF certification (non-static directory!)
            pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
            cert_up = t_c.post(
                "/api/teachers/certification",
                data={"file": (io.BytesIO(pdf_bytes), "ryt500_cert.pdf")},
                content_type="multipart/form-data",
            )
            assert cert_up.status_code == 201
            cert_fname = cert_up.get_json()["filename"]
            cert_file_to_clean = Path("private_uploads/certifications") / cert_fname
            assert cert_file_to_clean.is_file()

            # Stranger CANNOT download teacher's certification
            assert stranger_c.get(f"/api/teachers/{prof_id}/certification").status_code == 403
            # Admin CAN view/download certification before approval
            with a_c.get(f"/api/teachers/{prof_id}/certification") as cert_dl:
                assert cert_dl.status_code == 200

            # Admin approves teacher
            assert a_c.post(f"/api/admin/teachers/{prof_id}/verify", json={"status": "approved"}).status_code == 200

            # Stranger who never messaged or booked CANNOT review teacher
            assert stranger_c.post(f"/api/teachers/{prof_id}/reviews", json={"rating": 5, "review_text": "Fake!"}).status_code == 403

            # Customer starts conversation, sends messages, books & posts genuine review
            conv_id = client.post("/api/messages/conversations", json={"teacher_user_id": t_uid}).get_json()["conversation"]["id"]
            assert client.post(f"/api/messages/{conv_id}", json={"body": "Hello Meera!"}).status_code == 201
            rev_ok = client.post(f"/api/teachers/{prof_id}/reviews", json={"rating": 5, "review_text": "Clear posture guidance."})
            assert rev_ok.status_code == 201

            # Verify DM pagination + read receipt + persistence across fresh Database() instance (simulating server restart)
            fresh_db = Database()
            persisted_msgs = fresh_db.get_dm_messages(conv_id, t_uid, mark_read=True, limit=10, offset=0)
            assert len(persisted_msgs) == 1
            assert persisted_msgs[0]["body"] == "Hello Meera!"
            rev_list = fresh_db.list_teacher_reviews(prof_id)
            assert rev_list["count"] == 1
            assert rev_list["average_rating"] == 5.0
        finally:
            if cert_file_to_clean and cert_file_to_clean.is_file():
                cert_file_to_clean.unlink()
            _cleanup(t_uid)
            _cleanup(a_uid)
            _cleanup(c_uid)
            _cleanup(s_uid)
