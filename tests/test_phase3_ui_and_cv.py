"""
Phase 3 regression suite for KI.AI UI/UX refinement, zero-emoji SVG icon hygiene,
lazy performance script loading, honest asset manifest sync, CoachEngine hysteresis,
and expanded multi-condition CV evaluation metrics.
"""

import json
import os
import pathlib
import re

import pytest

from coach.coach_engine import CoachEngine
from coach.state_machine import SessionState
from scripts.benchmark_cv import run_benchmark
from web_app import app

EMOJI_PATTERN = re.compile(
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF]|👋|🔊|🔈|🔒|✕|✓|⚠|ℹ"
)


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_index_has_zero_emojis_and_preserves_lazy_scripts(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert not EMOJI_PATTERN.search(html), "Decorative emojis found in / HTML"
    assert "/static/js/icons.js" in html
    assert "/static/css/production.css" in html
    assert "ensureMediaPipeLoaded" in html
    assert "ensureChartJsLoaded" in html

    head_section = html.split("</head>", 1)[0]
    assert "chart.js" not in head_section.lower()
    assert "@mediapipe/pose" not in head_section.lower()
    assert "checkout.razorpay.com" not in head_section.lower()


def test_admin_console_has_zero_emojis(client):
    os.environ["ADMIN_TOKEN"] = "phase3-test-admin-token"
    try:
        resp = client.get("/admin", headers={"X-Admin-Token": "phase3-test-admin-token"})
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert not EMOJI_PATTERN.search(html), "Decorative emojis found in /admin HTML"
    finally:
        os.environ.pop("ADMIN_TOKEN", None)


def test_static_js_has_zero_emojis():
    for js_file in pathlib.Path("static/js").glob("*.js"):
        content = js_file.read_text(encoding="utf-8")
        assert not EMOJI_PATTERN.search(content), f"Emoji found in {js_file}"


def test_pose_asset_manifest_matches_disk_honestly():
    manifest = json.loads(pathlib.Path("data/pose_asset_manifest.json").read_text(encoding="utf-8"))
    assets = manifest["assets"]
    assert manifest["total_required_poses"] == len(assets) == 24

    actual_present = 0
    for item in assets:
        req = pathlib.Path(item["required_filename_webp"])
        if req.exists():
            assert item["status"] == "VERIFIED_PRESENT"
            actual_present += 1
        else:
            assert item["status"] == "MISSING_STUDIO_PHOTO"

    assert manifest["verified_present"] == actual_present
    assert manifest["missing_count"] == len(assets) - actual_present


def test_coach_engine_ema_hysteresis_prevents_boundary_flicker():
    engine = CoachEngine(voice_cooldown_seconds=0.1)
    engine.load_exercise({"name": "Tadasana", "hold_seconds": 20})
    engine.state_machine.transition_to(SessionState.DETECTING)

    # Enter HOLDING cleanly with stable 84% posture score
    for _ in range(4):
        res = engine.evaluate_frame(
            detected_pose_name="Tadasana",
            match_score=95.0,
            posture_eval={"overall_score": 84.0, "primary_feedback": "Aligned"},
            is_body_visible=True,
            dt=0.5,
        )
    assert res["state"] == SessionState.HOLDING.value
    assert res["status_code"] == "HOLD_TICKING"

    # A minor fluctuation to 75% stays HOLD_TICKING because hysteresis exit floor is 73%
    res_dip = engine.evaluate_frame(
        detected_pose_name="Tadasana",
        match_score=90.0,
        posture_eval={"overall_score": 75.0, "primary_feedback": "Minor sway"},
        is_body_visible=True,
        dt=0.5,
    )
    assert res_dip["status_code"] == "HOLD_TICKING"
    assert res_dip["state"] == SessionState.HOLDING.value


def test_cv_benchmark_metrics_multi_condition():
    report = run_benchmark()
    assert report["dataset_size"] >= 30
    assert report["precision"] >= 0.95
    assert report["false_positive_rate"] == 0.0
    assert report["avg_inference_latency_ms"] < 25.0
