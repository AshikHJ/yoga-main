"""
Phase 4 Quality Control & Accuracy Refinement Regression Tests:
1. Dancer (Natarajasana) vs Cobra (Bhujangasana) pose separation across direct,
   mirrored, wrong-pose, partial-visibility, camera-tilt, and low-confidence inputs.
2. Isotropic aspect-ratio joint angle normalization & mathematical ground truth.
3. Mirrored left/right feedback text alignment (never contradicting detected limbs).
4. Zero actionable DeprecationWarning / ResourceWarning across database and API endpoints.
"""

import pytest

from analysis.angle_calculator import AngleCalculator
from analysis.pose_classifier import PoseClassifier
from analysis.posture_checker import PostureChecker
from database.database import Database
from scripts.benchmark_cv import _pts, run_benchmark
from web_app import app, db


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _pose_id_by_substr(substr: str) -> int:
    for p in db.get_all_poses():
        if substr.lower() in p["name"].lower():
            return int(p["id"])
    raise AssertionError(f"Pose matching '{substr}' not found")


DANCER_LMS = _pts(overrides={
    "NOSE": (0.34, 0.24),
    "LEFT_SHOULDER": (0.38, 0.34), "RIGHT_SHOULDER": (0.38, 0.36),
    "LEFT_ELBOW": (0.24, 0.26), "RIGHT_ELBOW": (0.50, 0.24),
    "LEFT_WRIST": (0.10, 0.20), "RIGHT_WRIST": (0.62, 0.22),
    "LEFT_HIP": (0.50, 0.52), "RIGHT_HIP": (0.50, 0.54),
    "LEFT_KNEE": (0.50, 0.72), "RIGHT_KNEE": (0.68, 0.50),
    "LEFT_ANKLE": (0.50, 0.90), "RIGHT_ANKLE": (0.66, 0.26),
})

DANCER_MIRROR_LMS = _pts(overrides={
    "NOSE": (0.66, 0.24),
    "LEFT_SHOULDER": (0.62, 0.36), "RIGHT_SHOULDER": (0.62, 0.34),
    "LEFT_ELBOW": (0.50, 0.24), "RIGHT_ELBOW": (0.76, 0.26),
    "LEFT_WRIST": (0.38, 0.22), "RIGHT_WRIST": (0.90, 0.20),
    "LEFT_HIP": (0.50, 0.54), "RIGHT_HIP": (0.50, 0.52),
    "LEFT_KNEE": (0.32, 0.50), "RIGHT_KNEE": (0.50, 0.72),
    "LEFT_ANKLE": (0.34, 0.26), "RIGHT_ANKLE": (0.50, 0.90),
})

COBRA_LMS = _pts(overrides={
    "NOSE": (0.22, 0.46),
    "LEFT_SHOULDER": (0.32, 0.52), "RIGHT_SHOULDER": (0.32, 0.54),
    "LEFT_ELBOW": (0.33, 0.67), "RIGHT_ELBOW": (0.33, 0.69),
    "LEFT_WRIST": (0.30, 0.80), "RIGHT_WRIST": (0.30, 0.82),
    "LEFT_HIP": (0.54, 0.76), "RIGHT_HIP": (0.54, 0.78),
    "LEFT_KNEE": (0.72, 0.80), "RIGHT_KNEE": (0.72, 0.82),
    "LEFT_ANKLE": (0.90, 0.82), "RIGHT_ANKLE": (0.90, 0.84),
})


def test_dancer_and_cobra_never_misclassify_each_other():
    poses = db.get_all_poses()

    dancer_angles = AngleCalculator.extract_all_angles(DANCER_LMS)
    d_name, d_score, _ = PoseClassifier.identify_pose(dancer_angles, poses, confidence_threshold=55.0, landmarks=DANCER_LMS)
    assert "natarajasana" in d_name.lower() or "dancer" in d_name.lower()
    assert d_score >= 65.0

    dm_angles = AngleCalculator.extract_all_angles(DANCER_MIRROR_LMS)
    dm_name, dm_score, _ = PoseClassifier.identify_pose(dm_angles, poses, confidence_threshold=55.0, landmarks=DANCER_MIRROR_LMS)
    assert "natarajasana" in dm_name.lower() or "dancer" in dm_name.lower()
    assert dm_score >= 65.0

    cobra_angles = AngleCalculator.extract_all_angles(COBRA_LMS)
    c_name, c_score, _ = PoseClassifier.identify_pose(cobra_angles, poses, confidence_threshold=55.0, landmarks=COBRA_LMS)
    assert "bhujangasana" in c_name.lower() or "cobra" in c_name.lower()
    assert c_score >= 65.0


def test_wrong_pose_and_partial_and_low_conf_for_dancer_and_cobra(client):
    dancer_id = _pose_id_by_substr("Natarajasana")
    cobra_id = _pose_id_by_substr("Bhujangasana")

    # Performing Cobra when Dancer expected -> rejected
    r1 = client.post("/api/analyze_posture", json={"landmarks": COBRA_LMS, "pose_id": dancer_id, "is_stable": True}).get_json()
    assert r1["is_hold_valid"] is False
    assert r1["pose_status"] in ("WRONG_POSE", "ADJUST")

    # Performing Dancer when Cobra expected -> rejected
    r2 = client.post("/api/analyze_posture", json={"landmarks": DANCER_LMS, "pose_id": cobra_id, "is_stable": True}).get_json()
    assert r2["is_hold_valid"] is False
    assert r2["pose_status"] in ("WRONG_POSE", "ADJUST")

    # Standing Tadasana (incorrect Dancer/Cobra) -> rejected
    r3 = client.post("/api/analyze_posture", json={"landmarks": _pts(), "pose_id": dancer_id, "is_stable": True}).get_json()
    assert r3["is_hold_valid"] is False
    assert r3["pose_status"] != "CORRECT"

    # Low confidence -> unable to evaluate
    r4 = client.post("/api/analyze_posture", json={"landmarks": _pts(vis=0.22), "pose_id": cobra_id, "is_stable": True}).get_json()
    assert r4["evaluation_status"] == "UNABLE_TO_EVALUATE"
    assert r4["display_score"] is None
    assert r4["is_hold_valid"] is False

    # Partial lower-body occlusion -> blocked
    occ = dict(DANCER_LMS)
    for k in ("LEFT_KNEE", "RIGHT_KNEE", "LEFT_ANKLE", "RIGHT_ANKLE"):
        occ[k] = {**occ[k], "visibility": 0.05}
    r5 = client.post("/api/analyze_posture", json={"landmarks": occ, "pose_id": dancer_id, "is_stable": True}).get_json()
    assert r5["is_body_visible"] is False


def test_aspect_ratio_and_left_right_mirror_feedback_accuracy():
    # A genuine 45 deg segment in pixel space looks compressed in normalized coords on a 16:9 webcam
    ar = 16.0 / 9.0
    a = [0.5 + (0.2 / ar), 0.5]
    b = [0.5, 0.5]
    c = [0.5 + (0.1 / ar), 0.4]
    raw_angle = AngleCalculator.calculate_angle(a, b, c, aspect_ratio=1.0)
    corrected_angle = AngleCalculator.calculate_angle(a, b, c, aspect_ratio=ar)
    assert raw_angle > 55.0  # Distorted without aspect correction
    assert corrected_angle == pytest.approx(45.0, abs=0.1)

    # Mirrored rule cue swapping prevents wrong left/right instructions
    swapped = PostureChecker._mirror_feedback_text("Bend your left knee deeper and align Left Shoulder.")
    assert swapped == "Bend your right knee deeper and align Right Shoulder."


def test_phase4_benchmark_achieves_dancer_cobra_separation():
    rep = run_benchmark()
    assert rep["dataset_size"] >= 33
    assert rep["precision"] == 1.0
    assert rep["recall"] == 1.0
    assert rep["false_positive_rate"] == 0.0
    assert rep["mean_joint_angle_mae_deg"] < 8.5
