"""
Labeled Pose Landmark Accuracy, Confidence Rejection & Biomechanical Safety Tests.
"""

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest
from web_app import app, db


def _make_landmarks(overrides=None, vis=0.95):
    """Generates a visible 33-landmark standing Tadasana skeleton, then applies coordinate overrides."""
    coords = {
        "NOSE": (0.50, 0.12),
        "LEFT_EYE_INNER": (0.51, 0.10),
        "LEFT_EYE": (0.52, 0.10),
        "LEFT_EYE_OUTER": (0.53, 0.10),
        "RIGHT_EYE_INNER": (0.49, 0.10),
        "RIGHT_EYE": (0.48, 0.10),
        "RIGHT_EYE_OUTER": (0.47, 0.10),
        "LEFT_EAR": (0.54, 0.11),
        "RIGHT_EAR": (0.46, 0.11),
        "MOUTH_LEFT": (0.51, 0.14),
        "MOUTH_RIGHT": (0.49, 0.14),
        "LEFT_SHOULDER": (0.58, 0.24),
        "RIGHT_SHOULDER": (0.42, 0.24),
        "LEFT_ELBOW": (0.60, 0.37),
        "RIGHT_ELBOW": (0.40, 0.37),
        "LEFT_WRIST": (0.61, 0.50),
        "RIGHT_WRIST": (0.39, 0.50),
        "LEFT_PINKY": (0.61, 0.53),
        "RIGHT_PINKY": (0.39, 0.53),
        "LEFT_INDEX": (0.60, 0.53),
        "RIGHT_INDEX": (0.40, 0.53),
        "LEFT_THUMB": (0.59, 0.52),
        "RIGHT_THUMB": (0.41, 0.52),
        "LEFT_HIP": (0.55, 0.52),
        "RIGHT_HIP": (0.45, 0.52),
        "LEFT_KNEE": (0.55, 0.72),
        "RIGHT_KNEE": (0.45, 0.72),
        "LEFT_ANKLE": (0.55, 0.90),
        "RIGHT_ANKLE": (0.45, 0.90),
        "LEFT_HEEL": (0.55, 0.93),
        "RIGHT_HEEL": (0.45, 0.93),
        "LEFT_FOOT_INDEX": (0.56, 0.94),
        "RIGHT_FOOT_INDEX": (0.44, 0.94),
    }
    if overrides:
        coords.update(overrides)
    out = {}
    for k, (x, y) in coords.items():
        out[k] = {"x": x, "y": y, "z": 0.0, "visibility": vis}
    return out


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_tadasana_correct_pose_scores_high_with_symmetry_and_balance(client):
    lms = _make_landmarks()
    resp = client.post("/api/analyze_posture", json={"landmarks": lms, "pose_id": 1, "is_stable": True})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["is_body_visible"] is True
    assert data["overall_score"] >= 80.0
    assert data["symmetry_score"] >= 85.0
    assert data["balance_score"] >= 85.0
    assert data["pose_status"] == "CORRECT"
    assert data["is_hold_valid"] is True
    assert "not a medical assessment" in data["disclaimer"].lower()


def test_low_tracking_confidence_never_fabricates_score(client):
    lms = _make_landmarks(vis=0.25)
    resp = client.post("/api/analyze_posture", json={"landmarks": lms, "pose_id": 1, "is_stable": True})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["overall_score"] == 0.0
    assert data["pose_status"] == "WAITING"
    assert data["is_hold_valid"] is False
    assert data["symmetry_score"] == 0.0


def test_stationary_wrong_pose_is_penalized_never_marked_correct(client):
    # Standing Tadasana landmarks sent while Virabhadrasana II (Warrior II) is expected
    warrior_pose = next((p for p in db.get_all_poses() if "Virabhadrasana" in p["name"] or "Warrior" in p["name"]), None)
    assert warrior_pose is not None
    lms = _make_landmarks()
    resp = client.post(
        "/api/analyze_posture",
        json={"landmarks": lms, "pose_id": warrior_pose["id"], "is_stable": True},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["is_hold_valid"] is False
    assert data["pose_status"] in ("WRONG_POSE", "ADJUST")
    if data["pose_status"] == "WRONG_POSE":
        assert data["overall_score"] <= 45.0


def test_lighting_warning_and_occlusion_fields_reported(client):
    lms = _make_landmarks()
    # Force one ankle almost invisible (partial occlusion while keeping full-body threshold met)
    lms["LEFT_ANKLE"]["visibility"] = 0.2
    resp = client.post(
        "/api/analyze_posture",
        json={
            "landmarks": lms,
            "pose_id": 1,
            "is_stable": True,
            "lighting_warning": "Room lighting looks low",
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert "lighting" in data["lighting_warning"].lower()
    assert "disclaimer" in data


def test_tree_pose_bent_lifted_knee_scores_correctly(client):
    # Vrikshasana (pose_id=3): left knee straight, right knee bent outward (~50 deg), arms raised overhead
    tree_pose = next((p for p in db.get_all_poses() if "Vrikshasana" in p["name"]), None)
    assert tree_pose is not None
    lms = _make_landmarks({
        "LEFT_ELBOW": (0.56, 0.14),
        "RIGHT_ELBOW": (0.44, 0.14),
        "LEFT_WRIST": (0.51, 0.04),
        "RIGHT_WRIST": (0.49, 0.04),
        "RIGHT_KNEE": (0.34, 0.65),
        "RIGHT_ANKLE": (0.53, 0.68),
    })
    resp = client.post(
        "/api/analyze_posture",
        json={"landmarks": lms, "pose_id": tree_pose["id"], "is_stable": True},
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["is_body_visible"] is True
    assert data["overall_score"] >= 65.0
