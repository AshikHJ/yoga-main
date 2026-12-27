"""
Production Refinement, Dynamic Admin Identity, Teacher Moderation & Security QC Tests.
All database tests run against the isolated temporary SQLite test DB configured in conftest.py.
"""

import pathlib
import re
import secrets

import pytest

from web_app import app, db, rate_limiter


@pytest.fixture
def client():
    app.config["TESTING"] = True
    rate_limiter.reset()
    with app.test_client() as c:
        yield c


def _register(client, prefix="qcuser", name="Test Practitioner", is_admin=False):
    email = f"{prefix}_{secrets.token_hex(4)}@ki-test.local"
    pw = "StrongYogaPass!2026"
    resp = client.post(
        "/api/register",
        json={
            "name": name,
            "email": email,
            "password": pw,
            "experience": "Beginner",
            "goal": "Flexibility",
            "remember_me": True,
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()
    uid = data["user"]["id"]
    if is_admin:
        with db.get_connection() as conn:
            conn.execute("UPDATE users SET is_admin = 1, role = 'admin' WHERE id = ?;", (uid,))
        with client.session_transaction() as sess:
            sess["is_admin"] = True
            sess["role"] = "admin"
    return uid, email, pw, data.get("csrf_token", "")


def test_zero_hardcoded_abhilash_and_zero_web_emojis():
    root = pathlib.Path(__file__).resolve().parent.parent
    pat_emoji = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
    for rel in (
        "templates/index.html",
        "templates/admin.html",
        "static/js/admin_production.js",
        "static/js/production_app.js",
        "routes/admin_routes.py",
    ):
        txt = (root / rel).read_text(encoding="utf-8")
        assert "abhilash" not in txt.lower(), f"Hardcoded Abhilash found in {rel}"
        assert not pat_emoji.search(txt), f"Decorative emoji found in {rel}"


def test_spa_and_admin_template_controls_present():
    root = pathlib.Path(__file__).resolve().parent.parent
    idx = (root / "templates/index.html").read_text(encoding="utf-8")
    adm = (root / "templates/admin.html").read_text(encoding="utf-8")
    for elem_id in (
        'id="btn-nav-admin"',
        'id="drawer-admin-btn"',
        'id="hud-camera-select"',
        'id="kiki-panel-expand"',
        'id="kiki-conv-select"',
        'id="teacher-apply-photo-preview"',
        "REUSABLE_LANDMARK_DICT",
        "isBackendEvalInFlight",
    ):
        assert elem_id in idx
    for adm_id in (
        'id="admin-sidebar-name"',
        'id="admin-topbar-name"',
        'id="admin-subs-tbody"',
        'id="admin-payments-tbody"',
        'id="telemetry-cpu-val"',
        'id="admin-active-sessions-list"',
    ):
        assert adm_id in adm
    assert "8 Concurrent Sessions" not in adm
    assert "Windows Desktop" not in adm
    assert "97.4%" not in adm


def test_dynamic_admin_identity_overview_health_and_isolation(client):
    admin_uid, _, _, admin_csrf = _register(client, prefix="adm", name="Ashik HJ", is_admin=True)
    try:
        r_ov = client.get("/api/admin/overview")
        assert r_ov.status_code == 200
        ov = r_ov.get_json()
        assert ov["admin_user"]["id"] == admin_uid
        assert ov["admin_user"]["name"] == "Ashik HJ"
        assert ov["admin_user"]["initials"] == "AH"
        assert ov["overview"]["total_poses"] == 24
        assert ov["overview"]["total_pose_rules"] == 97
        assert ov["overview"]["global_avg_accuracy"] is None or isinstance(ov["overview"]["global_avg_accuracy"], (int, float))

        r_hl = client.get("/api/admin/health")
        assert r_hl.status_code == 200
        hl = r_hl.get_json()
        assert "server_telemetry" in hl
        assert "process_rss_mb" in hl["server_telemetry"]

        r_sub = client.get("/api/admin/subscriptions")
        assert r_sub.status_code == 200
        assert "subscriptions" in r_sub.get_json()

        r_sess = client.get("/api/admin/sessions")
        assert r_sess.status_code == 200
        assert "sessions" in r_sess.get_json()

        # Non-admin must be blocked with 403
        cust_uid, _, _, _ = _register(client, prefix="cust", name="Normal User", is_admin=False)
        try:
            assert client.get("/api/admin/overview").status_code == 403
            assert client.get("/api/admin/subscriptions").status_code == 403
            assert client.get("/api/admin/sessions").status_code == 403
        finally:
            db.delete_user_account(cust_uid)
    finally:
        db.delete_user_account(admin_uid)


def test_teacher_changes_requested_and_approval_lifecycle(client):
    teacher_uid, t_email, _, t_csrf = _register(client, prefix="teach", name="Meera Instructor", is_admin=False)
    try:
        r_apply = client.post(
            "/api/teachers/apply",
            headers={"X-CSRF-Token": t_csrf},
            json={
                "full_name": "Meera Instructor",
                "verified_email": t_email,
                "location": "Bengaluru, India",
                "languages": ["English", "Kannada"],
                "specialization": "Ashtanga",
                "years_experience": 6,
                "qualifications": "RYT-500",
                "bio": "Structured breath and alignment instructor.",
                "online_available": True,
                "offline_available": True,
            },
        )
        assert r_apply.status_code == 201
        tid = r_apply.get_json()["profile"]["id"]

        # Elevate to admin in separate client or session to request changes
        admin_uid, _, _, a_csrf = _register(client, prefix="revadm", name="Ashik Reviewer", is_admin=True)
        try:
            r_chg = client.post(
                f"/api/admin/teachers/{tid}/verify",
                headers={"X-CSRF-Token": a_csrf},
                json={"status": "changes_requested", "reason": "Upload clearer RYT-500 credential."},
            )
            assert r_chg.status_code == 200
            assert r_chg.get_json()["teacher"]["verification_status"] == "CHANGES_REQUESTED"

            # Must remain hidden from public directory while CHANGES_REQUESTED
            pub = client.get("/api/teachers").get_json()["teachers"]
            assert all(t["id"] != tid for t in pub)

            # Admin approves -> becomes visible
            r_app = client.post(
                f"/api/admin/teachers/{tid}/verify",
                headers={"X-CSRF-Token": a_csrf},
                json={"status": "approved", "reason": "Credentials verified."},
            )
            assert r_app.status_code == 200
            pub2 = client.get("/api/teachers").get_json()["teachers"]
            assert any(t["id"] == tid for t in pub2)
        finally:
            db.delete_user_account(admin_uid)
    finally:
        db.delete_user_account(teacher_uid)


def test_api_errors_always_return_json_and_stats_groupby_works(client):
    # 1. Unknown /api/* 404 and 405 must return application/json, never HTML
    r404 = client.get("/api/nonexistent_endpoint_check")
    assert r404.status_code == 404
    assert r404.is_json
    assert r404.get_json()["status"] == "error"

    r405 = client.delete("/api/poses")
    assert r405.status_code == 405
    assert r405.is_json

    # 2. Practice session stats + daily-session + dashboard + admin api-usage with real rows
    uid, _, _, csrf = _register(client, prefix="pgcompat", name="PG Compat", is_admin=True)
    try:
        db.save_practice_session(uid, 1, 25, 88.5, 88.5, 20)
        stats = db.get_user_stats(uid)
        assert stats["total_sessions"] >= 1
        breakdown = db.get_pose_performance_breakdown(uid)
        assert len(breakdown) >= 1
        assert client.get(f"/api/daily-session/{uid}").status_code == 200
        assert client.get(f"/api/stats/{uid}").status_code == 200
        assert client.get(f"/api/progress/{uid}").status_code == 200
        assert client.get(f"/api/dashboard/{uid}").status_code == 200
        assert client.get("/api/admin/overview").status_code == 200
        r_usage = client.get("/api/admin/api-usage")
        assert r_usage.status_code == 200
        assert "summary" in r_usage.get_json()
    finally:
        db.delete_user_account(uid)


def test_toast_dedup_and_cap_in_frontend():
    root = pathlib.Path(__file__).resolve().parent.parent
    idx = (root / "templates/index.html").read_text(encoding="utf-8")
    assert "MAX_VISIBLE_TOASTS = 3" in idx
    assert "TOAST_DEDUP_MS = 8000" in idx
    assert "backendCooldownUntil" in idx


def test_kiki_live_ui_controls_and_pcm_wav_conversion(client, monkeypatch):
    import base64
    from coach.kiki_live import pcm24k_to_wav
    import routes.kiki_routes as kiki_routes_mod

    # 1. Verify valid RIFF/WAVE header output from 24kHz PCM bytes
    pcm_sample = b"\x00\x00\x10\x02" * 120
    wav_bytes = pcm24k_to_wav(pcm_sample)
    assert wav_bytes[:4] == b"RIFF"
    assert wav_bytes[8:12] == b"WAVE"
    assert len(wav_bytes) == 44 + len(pcm_sample)

    # 2. Verify frontend KIKI stage, mic, captions, volume & lip-sync hooks
    root = pathlib.Path(__file__).resolve().parent.parent
    idx = (root / "templates/index.html").read_text(encoding="utf-8")
    js = (root / "static/js/production_app.js").read_text(encoding="utf-8")
    css = (root / "static/css/production.css").read_text(encoding="utf-8")
    for tok in ("kiki-live-stage", "kiki-stage-face", "kiki-mic-btn", "kiki-live-captions", "kiki-vol-slider", "kiki-mouth-voice", "setMouthLevel", "setPupilLook", "getLivePostureContext"):
        assert tok in idx, f"Missing UI token {tok} in index.html"
    for tok in ("toggleKikiLiveMic", "playKikiWavWithLipSync", "stopAllKikiAudio", "/api/kiki/live/turn", "/api/kiki/tts", "collectLivePostureContext"):
        assert tok in js, f"Missing JS token {tok} in production_app.js"
    for tok in (".kiki-antenna-group", ".kiki-pupils", ".kiki-mouth-voice", ".kiki-lip-active", ".kiki-mic-btn.recording"):
        assert tok in css, f"Missing CSS rule {tok} in production.css"

    # 3. Verify authenticated /api/kiki/tts and /api/kiki/live/turn endpoints + IDOR + fallback
    u2, _, _, _ = _register(client, prefix="kiki2", name="Other User")
    u1, _, _, csrf1 = _register(client, prefix="kiki1", name="Kiki Practitioner")
    try:
        # Cross-user access denied (403)
        r_idor = client.post("/api/kiki/live/turn", headers={"X-CSRF-Token": csrf1}, json={"user_id": u2, "message": "Hi"})
        assert r_idor.status_code == 403

        # Mock Gemini TTS WAV synthesis
        monkeypatch.setattr(kiki_routes_mod, "synthesize_gemini_tts", lambda text, emotion_cue="": (True, wav_bytes, ""))
        r_tts = client.post("/api/kiki/tts", headers={"X-CSRF-Token": csrf1}, json={"text": "Relax your shoulders.", "character_state": "adjust_pose"})
        assert r_tts.status_code == 200
        j_tts = r_tts.get_json()
        assert j_tts["provider"] == "gemini_tts"
        assert base64.b64decode(j_tts["audio_wav_b64"])[:4] == b"RIFF"

        # Mock Gemini Live genuine turn with live MediaPipe posture context
        monkeypatch.setattr(
            kiki_routes_mod,
            "run_gemini_live_turn",
            lambda **kw: {
                "ok": True,
                "provider": "gemini_live",
                "model": "models/gemini-2.5-flash-native-audio-preview-12-2025",
                "user_transcript": "How is my knee alignment?",
                "reply_text": "Soften your left knee slightly toward 175 degrees and lengthen upward.",
                "audio_wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
            },
        )
        r_live = client.post(
            "/api/kiki/live/turn",
            headers={"X-CSRF-Token": csrf1},
            json={
                "message": "How is my knee alignment?",
                "live_posture": {
                    "expected_pose_name": "Tadasana",
                    "detected_pose": "Tadasana",
                    "pose_status": "ADJUST",
                    "is_body_visible": True,
                    "overall_score": 76,
                    "incorrect_joints": ["left_knee"],
                    "primary_feedback": "Straighten your left knee gently.",
                },
            },
        )
        assert r_live.status_code == 200
        j_live = r_live.get_json()
        assert j_live["provider"] == "gemini_live"
        assert j_live["character_state"] == "adjust_pose"
        assert base64.b64decode(j_live["audio_wav_b64"])[:4] == b"RIFF"

        # Pain safety guardrail overrides external Gemini live loop
        r_pain = client.post(
            "/api/kiki/live/turn",
            headers={"X-CSRF-Token": csrf1},
            json={"message": "I feel sharp knee pain right now"},
        )
        assert r_pain.status_code == 200
        assert r_pain.get_json()["provider"] == "safety_guardrail"

        # Honest fallback when Gemini Live fails
        monkeypatch.setattr(kiki_routes_mod, "run_gemini_live_turn", lambda **kw: {"ok": False, "error": "upstream timeout"})
        r_fb = client.post(
            "/api/kiki/live/turn",
            headers={"X-CSRF-Token": csrf1},
            json={"message": "Guide my breathing in Mountain Pose"},
        )
        assert r_fb.status_code == 200
        j_fb = r_fb.get_json()
        assert j_fb["provider"] == "local_grounded_fallback"
        assert j_fb["provider_status"] == "degraded"

        # Also verify planner snapshot helper works without extra DB roundtrips
        snap = db.get_planner_user_snapshot(u1)
        assert "stats" in snap and "limitations" in snap and "memories" in snap
    finally:
        db.delete_user_account(u1)
        db.delete_user_account(u2)


def test_gemini_actions_coach_event_cooldown_and_quota_exhaustion(client, monkeypatch):
    import base64
    from coach.kiki_actions import extract_validated_kiki_actions, validate_kiki_action
    from coach.kiki_live import mark_gemini_quota_exhausted, pcm24k_to_wav, reset_gemini_quota_state
    import routes.kiki_routes as kiki_routes_mod

    reset_gemini_quota_state()
    poses = db.get_all_poses()
    # 1. Validated website actions (strict allowlist + confirmation gate)
    nav_acts = extract_validated_kiki_actions("Open my dashboard please", catalog_poses=poses)
    assert nav_acts == [{"type": "navigate", "view": "home", "requires_confirmation": False}]

    pose_acts = extract_validated_kiki_actions("Open Tadasana", catalog_poses=poses)
    assert pose_acts and pose_acts[0]["type"] == "open_pose" and "tadasana" in pose_acts[0]["pose_name"].lower()

    surya_acts = extract_validated_kiki_actions("Start Suryanamaskar", catalog_poses=poses)
    assert surya_acts == [{"type": "start_surya_namaskar", "requires_confirmation": False}]

    end_unconfirmed = extract_validated_kiki_actions("End my session", catalog_poses=poses)
    assert end_unconfirmed and end_unconfirmed[0]["requires_confirmation"] is True
    end_confirmed = extract_validated_kiki_actions("Yes confirm end my session", catalog_poses=poses, confirmed=True)
    assert end_confirmed and end_confirmed[0]["requires_confirmation"] is False

    # Reject arbitrary/admin/unsafe actions
    assert validate_kiki_action({"type": "navigate", "view": "admin"}) is None
    assert validate_kiki_action({"type": "exec_sql", "query": "DROP TABLE users"}) is None

    # 2. Coach event + cooldown + quota-exhausted text-only mode (ZERO fallback voice!)
    uid, _, _, csrf = _register(client, prefix="gemonly", name="Ananya Yogi")
    wav_bytes = pcm24k_to_wav(b"\x00\x00\x12\x03" * 80)
    try:
        monkeypatch.setattr(
            kiki_routes_mod,
            "run_gemini_live_turn",
            lambda **kw: {
                "ok": True,
                "provider": "gemini_live",
                "model": "gemini-2.5-flash-native-audio-preview-12-2025",
                "user_transcript": kw.get("user_text", ""),
                "reply_text": "Welcome, Ananya Yogi! Let's begin with Tadasana cleanly.",
                "audio_wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
            },
        )
        r_greet = client.post(
            "/api/kiki/coach-event",
            headers={"X-CSRF-Token": csrf},
            json={"event_type": "page_greet", "current_page": "home"},
        )
        assert r_greet.status_code == 200
        jg = r_greet.get_json()
        assert jg["provider"] == "gemini_live"
        assert "Ananya Yogi" in jg["reply_text"]
        assert base64.b64decode(jg["audio_wav_b64"])[:4] == b"RIFF"

        # Immediate duplicate greet suppressed cleanly by cooldown
        r_dup = client.post(
            "/api/kiki/coach-event",
            headers={"X-CSRF-Token": csrf},
            json={"event_type": "page_greet", "current_page": "library"},
        )
        assert r_dup.status_code == 200 and r_dup.get_json().get("suppressed") is True

        # Simulate Gemini 429 quota exhaustion -> text-only, ZERO alternative voice
        mark_gemini_quota_exhausted("Quota limit exceeded")
        r_q = client.post(
            "/api/kiki/coach-event",
            headers={"X-CSRF-Token": csrf},
            json={"event_type": "pose_intro", "pose_name": "Tadasana"},
        )
        assert r_q.status_code == 200
        jq = r_q.get_json()
        assert jq["provider_status"] == "quota_exhausted"
        assert jq["voice_unavailable"] is True
        assert jq["audio_wav_b64"] == ""
        assert "Tadasana" in jq["reply_text"]
    finally:
        reset_gemini_quota_state()
        db.delete_user_account(uid)
