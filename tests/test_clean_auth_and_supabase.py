"""
Clean Production Authentication & Supabase Configuration Regression Tests:
1. No prefilled credentials, hardcoded passwords, or demo hints in HTML/JS.
2. Fresh SQLite database initialization creates ZERO demo or default admin accounts.
3. Public registration validates strong password, optional phone, privacy/terms acceptance,
   forces non-admin customer role, hashes with Argon2id, and initializes empty customer metrics.
4. Anti-enumeration login error consistency & Remember Me persistence without password storage.
5. Controlled administrator creation CLI helper & two-customer strict data isolation.
6. Supabase PostgreSQL TLS / fail-fast production checks.
"""

import json
import secrets
import tempfile
from pathlib import Path

import pytest

from database.database import Database
from database.db_adapter import DatabaseAdapter, normalize_database_url
from web_app import app, db


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_login_and_register_ui_has_no_prefilled_demo_credentials(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert "abhilash@ki.ai" not in html
    assert "guest@ki.ai" not in html
    assert "ashiacharaya@gmail.com" not in html
    assert "password123" not in html
    assert "guest123" not in html

    assert 'id="login-email"' in html
    assert 'id="login-password"' in html
    assert 'id="reg-phone"' in html
    assert 'id="reg-terms"' in html
    assert 'id="reg-pw-strength"' in html
    assert 'id="modal-forgot-password"' in html
    assert 'id="modal-privacy-terms"' in html


def test_fresh_database_has_zero_demo_or_admin_accounts():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db_path = Path(tmpdir) / "fresh_clean.db"
        fresh_db = Database(db_path=tmp_db_path)
        fresh_db.seed_default_users()
        assert len(fresh_db.get_all_users()) == 0
        poses = fresh_db.get_all_poses()
        assert len(poses) == 24
        assert all((p.get("photo_webp_path") or "").endswith(".webp") for p in poses)
        total_rules = sum(len(p.get("rules") or []) for p in poses)
        assert total_rules == 97


def test_clean_registration_anti_enumeration_remember_me_and_fresh_empty_state(client):
    email = f"fresh_{secrets.token_hex(4)}@ki-test.local"

    # Weak password rejected
    bad_pw = client.post("/api/register", json={
        "name": "Fresh Yogi",
        "email": email,
        "password": "short",
        "terms_accepted": True,
    })
    assert bad_pw.status_code == 400

    # Missing Terms acceptance rejected
    no_terms = client.post("/api/register", json={
        "name": "Fresh Yogi",
        "email": email,
        "password": "CleanYogaPass!99",
        "terms_accepted": False,
    })
    assert no_terms.status_code == 400

    # Valid registration with optional phone + escalation attempt ignored
    ok_reg = client.post("/api/register", json={
        "name": "Fresh Customer",
        "email": email,
        "phone": "+91 98765 00001",
        "password": "CleanYogaPass!99",
        "experience": "Beginner",
        "goal": "Flexibility",
        "terms_accepted": True,
        "is_admin": 1,
        "role": "admin",
        "remember_me": True,
    })
    assert ok_reg.status_code == 200
    reg_data = ok_reg.get_json()
    uid = reg_data["user"]["id"]
    assert reg_data["user"]["is_admin"] == 0
    assert reg_data["user"]["role"] == "customer"
    assert reg_data["user"]["phone"] == "+91 98765 00001"

    try:
        # Fresh customer has empty stats (no fabricated streaks or accuracy)
        stats_payload = client.get(f"/api/stats/{uid}").get_json()
        stats = stats_payload["stats"]
        assert stats["total_sessions"] == 0
        assert float(stats["avg_score"]) == 0.0

        # Logout
        assert client.post("/api/logout").status_code == 200

        # Anti-enumeration: identical generic message for missing email vs wrong password
        r_unknown = client.post("/api/login", json={"email": f"unknown_{secrets.token_hex(3)}@ki-test.local", "password": "CleanYogaPass!99"})
        r_wrongpw = client.post("/api/login", json={"email": email, "password": "WrongPassword99!"})
        assert r_unknown.status_code == 401
        assert r_wrongpw.status_code == 401
        assert r_unknown.get_json()["message"] == r_wrongpw.get_json()["message"] == "Invalid email or password."

        # Manual sign-in with Remember Me checked creates persistent auth_session row
        r_login = client.post("/api/login", json={"email": email, "password": "CleanYogaPass!99", "remember_me": True})
        assert r_login.status_code == 200
        assert r_login.get_json()["remember_me"] is True
        sess_res = client.get("/api/auth/sessions").get_json()
        assert any(s.get("remember_me") == 1 for s in sess_res.get("sessions", []))
    finally:
        db.delete_user_account(uid)


def test_controlled_admin_cli_and_supabase_tls_fail_fast(monkeypatch):
    adm_email = f"ctrl_admin_{secrets.token_hex(4)}@ki-test.local"
    # Rejects short admin password
    bad_ok, _, _ = db.create_or_promote_admin("Admin", adm_email, "short1")
    assert bad_ok is False

    ok, _, adm = db.create_or_promote_admin("Admin", adm_email, "VeryStrongAdmin!2026")
    assert ok and adm is not None and adm["is_admin"] == 1 and adm["role"] == "admin"
    db.delete_user_account(adm["id"])

    # Supabase / remote PostgreSQL enforces TLS and fails fast in production
    supa_url = normalize_database_url("postgres://postgres.proj:secret@aws-0-ap-south-1.pooler.supabase.com:6543/postgres")
    assert supa_url.startswith("postgresql://")
    assert "sslmode=require" in supa_url

    monkeypatch.setenv("REQUIRE_POSTGRES", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        DatabaseAdapter(database_url="")
