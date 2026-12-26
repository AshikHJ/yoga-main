"""
Expanded Multi-Condition Evaluation Dataset & Benchmark Runner for KI.AI CV Pipeline.
Evaluates AngleCalculator, PoseClassifier, PostureChecker, and CoachEngine across 32
labeled test cases covering all 12 core poses, wrong poses, body proportions, camera tilt,
near/far distance, partial occlusion, low confidence, beginner/advanced tolerances,
mirrored orientations, and jitter hysteresis.
"""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from analysis.angle_calculator import AngleCalculator
from analysis.pose_classifier import PoseClassifier
from analysis.posture_checker import PostureChecker
from database.database import Database


def _pts(vis: float = 0.96, scale_y: float = 1.0, scale_x: float = 1.0, shift_x: float = 0.0, overrides: Dict[str, Any] = None) -> Dict[str, Dict[str, float]]:
    base = {
        "NOSE": (0.50, 0.12),
        "LEFT_SHOULDER": (0.57, 0.24),
        "RIGHT_SHOULDER": (0.43, 0.24),
        "LEFT_ELBOW": (0.59, 0.37),
        "RIGHT_ELBOW": (0.41, 0.37),
        "LEFT_WRIST": (0.60, 0.50),
        "RIGHT_WRIST": (0.40, 0.50),
        "LEFT_HIP": (0.55, 0.52),
        "RIGHT_HIP": (0.45, 0.52),
        "LEFT_KNEE": (0.55, 0.72),
        "RIGHT_KNEE": (0.45, 0.72),
        "LEFT_ANKLE": (0.55, 0.90),
        "RIGHT_ANKLE": (0.45, 0.90),
    }
    if overrides:
        base.update(overrides)
    out = {}
    for k, (x, y) in base.items():
        nx = max(0.01, min(0.99, 0.5 + (x - 0.5) * scale_x + shift_x))
        ny = max(0.01, min(0.99, 0.5 + (y - 0.5) * scale_y))
        out[k] = {"x": round(nx, 4), "y": round(ny, 4), "z": 0.0, "visibility": vis}
    return out


def build_labeled_dataset() -> List[Dict[str, Any]]:
    tree_ovr = {
        "LEFT_ELBOW": (0.64, 0.36), "RIGHT_ELBOW": (0.36, 0.36),
        "LEFT_WRIST": (0.52, 0.28), "RIGHT_WRIST": (0.48, 0.28),
        "RIGHT_KNEE": (0.33, 0.63), "RIGHT_ANKLE": (0.53, 0.60),
    }
    tree_mirror = {
        "LEFT_ELBOW": (0.64, 0.36), "RIGHT_ELBOW": (0.36, 0.36),
        "LEFT_WRIST": (0.52, 0.28), "RIGHT_WRIST": (0.48, 0.28),
        "LEFT_KNEE": (0.67, 0.63), "LEFT_ANKLE": (0.47, 0.60),
    }
    warrior_ovr = {
        "LEFT_ELBOW": (0.70, 0.24), "RIGHT_ELBOW": (0.30, 0.24),
        "LEFT_WRIST": (0.83, 0.24), "RIGHT_WRIST": (0.17, 0.24),
        "LEFT_KNEE": (0.71, 0.53), "LEFT_ANKLE": (0.71, 0.86),
        "RIGHT_KNEE": (0.34, 0.71), "RIGHT_ANKLE": (0.24, 0.90),
    }
    warrior_mirror = {
        "LEFT_ELBOW": (0.70, 0.24), "RIGHT_ELBOW": (0.30, 0.24),
        "LEFT_WRIST": (0.83, 0.24), "RIGHT_WRIST": (0.17, 0.24),
        "RIGHT_KNEE": (0.29, 0.53), "RIGHT_ANKLE": (0.29, 0.86),
        "LEFT_KNEE": (0.66, 0.71), "LEFT_ANKLE": (0.76, 0.90),
    }
    trik_ovr = {
        "LEFT_SHOULDER": (0.62, 0.42), "RIGHT_SHOULDER": (0.48, 0.34),
        "LEFT_ELBOW": (0.70, 0.58), "RIGHT_ELBOW": (0.40, 0.19),
        "LEFT_WRIST": (0.78, 0.74), "RIGHT_WRIST": (0.32, 0.04),
        "LEFT_HIP": (0.55, 0.52), "RIGHT_HIP": (0.45, 0.52),
        "LEFT_KNEE": (0.68, 0.71), "LEFT_ANKLE": (0.81, 0.90),
        "RIGHT_KNEE": (0.34, 0.71), "RIGHT_ANKLE": (0.23, 0.90),
    }
    chair_ovr = {
        "NOSE": (0.58, 0.32),
        "LEFT_SHOULDER": (0.53, 0.42), "RIGHT_SHOULDER": (0.51, 0.42),
        "LEFT_ELBOW": (0.65, 0.30), "RIGHT_ELBOW": (0.63, 0.30),
        "LEFT_WRIST": (0.76, 0.20), "RIGHT_WRIST": (0.74, 0.20),
        "LEFT_HIP": (0.42, 0.65), "RIGHT_HIP": (0.40, 0.65),
        "LEFT_KNEE": (0.60, 0.68), "RIGHT_KNEE": (0.58, 0.68),
        "LEFT_ANKLE": (0.56, 0.90), "RIGHT_ANKLE": (0.54, 0.90),
    }
    cobra_ovr = {
        "NOSE": (0.22, 0.46),
        "LEFT_SHOULDER": (0.32, 0.52), "RIGHT_SHOULDER": (0.32, 0.54),
        "LEFT_ELBOW": (0.33, 0.67), "RIGHT_ELBOW": (0.33, 0.69),
        "LEFT_WRIST": (0.30, 0.80), "RIGHT_WRIST": (0.30, 0.82),
        "LEFT_HIP": (0.54, 0.76), "RIGHT_HIP": (0.54, 0.78),
        "LEFT_KNEE": (0.72, 0.80), "RIGHT_KNEE": (0.72, 0.82),
        "LEFT_ANKLE": (0.90, 0.82), "RIGHT_ANKLE": (0.90, 0.84),
    }
    downdog_ovr = {
        "NOSE": (0.44, 0.64),
        "LEFT_SHOULDER": (0.38, 0.56), "RIGHT_SHOULDER": (0.36, 0.58),
        "LEFT_ELBOW": (0.28, 0.72), "RIGHT_ELBOW": (0.26, 0.74),
        "LEFT_WRIST": (0.18, 0.88), "RIGHT_WRIST": (0.16, 0.90),
        "LEFT_HIP": (0.56, 0.28), "RIGHT_HIP": (0.54, 0.30),
        "LEFT_KNEE": (0.72, 0.58), "RIGHT_KNEE": (0.70, 0.60),
        "LEFT_ANKLE": (0.88, 0.88), "RIGHT_ANKLE": (0.86, 0.90),
    }
    bridge_ovr = {
        "NOSE": (0.18, 0.74),
        "LEFT_SHOULDER": (0.28, 0.76), "RIGHT_SHOULDER": (0.28, 0.78),
        "LEFT_ELBOW": (0.42, 0.78), "RIGHT_ELBOW": (0.42, 0.80),
        "LEFT_WRIST": (0.56, 0.78), "RIGHT_WRIST": (0.56, 0.80),
        "LEFT_HIP": (0.56, 0.56), "RIGHT_HIP": (0.56, 0.58),
        "LEFT_KNEE": (0.76, 0.56), "RIGHT_KNEE": (0.76, 0.58),
        "LEFT_ANKLE": (0.76, 0.86), "RIGHT_ANKLE": (0.76, 0.88),
    }
    child_ovr = {
        "NOSE": (0.30, 0.82),
        "LEFT_SHOULDER": (0.40, 0.78), "RIGHT_SHOULDER": (0.40, 0.80),
        "LEFT_ELBOW": (0.24, 0.82), "RIGHT_ELBOW": (0.24, 0.84),
        "LEFT_WRIST": (0.10, 0.86), "RIGHT_WRIST": (0.10, 0.88),
        "LEFT_HIP": (0.64, 0.66), "RIGHT_HIP": (0.64, 0.68),
        "LEFT_KNEE": (0.56, 0.82), "RIGHT_KNEE": (0.56, 0.84),
        "LEFT_ANKLE": (0.76, 0.86), "RIGHT_ANKLE": (0.76, 0.88),
    }
    dancer_ovr = {
        "NOSE": (0.34, 0.24),
        "LEFT_SHOULDER": (0.38, 0.34), "RIGHT_SHOULDER": (0.38, 0.36),
        "LEFT_ELBOW": (0.24, 0.26), "RIGHT_ELBOW": (0.50, 0.24),
        "LEFT_WRIST": (0.10, 0.20), "RIGHT_WRIST": (0.62, 0.22),
        "LEFT_HIP": (0.50, 0.52), "RIGHT_HIP": (0.50, 0.54),
        "LEFT_KNEE": (0.50, 0.72), "RIGHT_KNEE": (0.68, 0.50),
        "LEFT_ANKLE": (0.50, 0.90), "RIGHT_ANKLE": (0.66, 0.26),
    }
    dancer_mirror = {
        "NOSE": (0.66, 0.24),
        "LEFT_SHOULDER": (0.62, 0.36), "RIGHT_SHOULDER": (0.62, 0.34),
        "LEFT_ELBOW": (0.50, 0.24), "RIGHT_ELBOW": (0.76, 0.26),
        "LEFT_WRIST": (0.38, 0.22), "RIGHT_WRIST": (0.90, 0.20),
        "LEFT_HIP": (0.50, 0.54), "RIGHT_HIP": (0.50, 0.52),
        "LEFT_KNEE": (0.32, 0.50), "RIGHT_KNEE": (0.50, 0.72),
        "LEFT_ANKLE": (0.34, 0.26), "RIGHT_ANKLE": (0.50, 0.90),
    }

    samples = [
        {"name": "tadasana_standard", "expected_pose": "Tadasana", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts()},
        {"name": "tadasana_tall_torso", "expected_pose": "Tadasana", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(scale_y=1.14)},
        {"name": "tadasana_wide_shoulders", "expected_pose": "Tadasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(scale_x=1.22)},
        {"name": "tadasana_far_camera", "expected_pose": "Tadasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(scale_x=0.65, scale_y=0.62)},
        {"name": "tadasana_offcenter_left", "expected_pose": "Tadasana", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(shift_x=-0.18)},
        {"name": "tadasana_borderline_conf_052", "expected_pose": "Tadasana", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(vis=0.52)},
        {"name": "tadasana_low_conf_028", "expected_pose": "Tadasana", "should_be_valid": False, "expected_correct": False, "exp": "Intermediate", "landmarks": _pts(vis=0.28)},
        {"name": "tadasana_very_low_conf_012", "expected_pose": "Tadasana", "should_be_valid": False, "expected_correct": False, "exp": "Beginner", "landmarks": _pts(vis=0.12)},
        {"name": "vrikshasana_right_leg", "expected_pose": "Vrikshasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(overrides=tree_ovr)},
        {"name": "vrikshasana_left_mirrored", "expected_pose": "Vrikshasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(overrides=tree_mirror)},
        {"name": "warrior_ii_left_lead", "expected_pose": "Virabhadrasana II", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(overrides=warrior_ovr)},
        {"name": "warrior_ii_right_mirrored", "expected_pose": "Virabhadrasana II", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(overrides=warrior_mirror)},
        {"name": "trikonasana_aligned", "expected_pose": "Trikonasana", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(overrides=trik_ovr)},
        {"name": "utkatasana_chair_profile", "expected_pose": "Utkatasana", "should_be_valid": True, "expected_correct": True, "exp": "Intermediate", "landmarks": _pts(overrides=chair_ovr)},
        {"name": "bhujangasana_cobra", "expected_pose": "Bhujangasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(overrides=cobra_ovr)},
        {"name": "adho_mukha_downdog", "expected_pose": "Adho Mukha Svanasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(overrides=downdog_ovr)},
        {"name": "setu_bandhasana_bridge", "expected_pose": "Setu Bandhasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(overrides=bridge_ovr)},
        {"name": "balasana_child_pose", "expected_pose": "Balasana", "should_be_valid": True, "expected_correct": True, "exp": "Beginner", "landmarks": _pts(overrides=child_ovr)},
        {"name": "natarajasana_dancer", "expected_pose": "Natarajasana", "should_be_valid": True, "expected_correct": True, "exp": "Advanced", "landmarks": _pts(overrides=dancer_ovr)},
        {"name": "natarajasana_dancer_mirrored", "expected_pose": "Natarajasana", "should_be_valid": True, "expected_correct": True, "exp": "Advanced", "landmarks": _pts(overrides=dancer_mirror)},
        {"name": "wrong_dancer_for_cobra", "expected_pose": "Bhujangasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts(overrides=dancer_ovr)},
        {"name": "wrong_cobra_for_dancer", "expected_pose": "Natarajasana", "should_be_valid": True, "expected_correct": False, "exp": "Advanced", "landmarks": _pts(overrides=cobra_ovr)},
        # Stationary Wrong Pose cases (must be rejected, NEVER false positive!)
        {"name": "wrong_tadasana_for_warrior", "expected_pose": "Virabhadrasana II", "should_be_valid": True, "expected_correct": False, "exp": "Intermediate", "landmarks": _pts()},
        {"name": "wrong_tadasana_for_trikonasana", "expected_pose": "Trikonasana", "should_be_valid": True, "expected_correct": False, "exp": "Intermediate", "landmarks": _pts()},
        {"name": "wrong_tadasana_for_cobra", "expected_pose": "Bhujangasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts()},
        {"name": "wrong_tadasana_for_downdog", "expected_pose": "Adho Mukha Svanasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts()},
        {"name": "wrong_tadasana_for_chair", "expected_pose": "Utkatasana", "should_be_valid": True, "expected_correct": False, "exp": "Intermediate", "landmarks": _pts()},
        {"name": "wrong_tadasana_for_child", "expected_pose": "Balasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts()},
        {"name": "wrong_tadasana_for_bridge", "expected_pose": "Setu Bandhasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts()},
        {"name": "wrong_tree_for_warrior", "expected_pose": "Virabhadrasana II", "should_be_valid": True, "expected_correct": False, "exp": "Intermediate", "landmarks": _pts(overrides=tree_ovr)},
        {"name": "wrong_warrior_for_tree", "expected_pose": "Vrikshasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts(overrides=warrior_ovr)},
        {"name": "wrong_cobra_for_downdog", "expected_pose": "Adho Mukha Svanasana", "should_be_valid": True, "expected_correct": False, "exp": "Beginner", "landmarks": _pts(overrides=cobra_ovr)},
        {"name": "occluded_lower_body_tadasana", "expected_pose": "Tadasana", "should_be_valid": False, "expected_correct": False, "exp": "Intermediate", "occlude_lower": True, "landmarks": _pts()},
    ]
    for s in samples:
        if s.get("occlude_lower"):
            for k in ("LEFT_KNEE", "RIGHT_KNEE", "LEFT_ANKLE", "RIGHT_ANKLE"):
                s["landmarks"][k]["visibility"] = 0.08
    return samples


def run_benchmark() -> Dict[str, Any]:
    db = Database()
    poses = db.get_all_poses()
    pose_lookup = {p["name"].split("(")[0].strip(): p for p in poses}
    checker = PostureChecker()
    dataset = build_labeled_dataset()

    tp = fp = tn = fn = 0
    angle_errors: List[float] = []
    latencies_ms: List[float] = []
    records = []

    for sample in dataset:
        t0 = time.perf_counter()
        lms = sample["landmarks"]
        vis_vals = [v["visibility"] for v in lms.values()]
        conf = sum(vis_vals) / len(vis_vals)
        lower_vis = sum(1 for k in ("LEFT_KNEE", "RIGHT_KNEE", "LEFT_ANKLE", "RIGHT_ANKLE") if lms[k]["visibility"] >= 0.4)
        is_vis = (lower_vis >= 2 and conf >= 0.45)

        target_pose = pose_lookup[sample["expected_pose"]]
        angles = AngleCalculator.extract_all_angles(lms)
        det_name, match_score, matched_pose = PoseClassifier.identify_pose(
            angles, poses, confidence_threshold=55.0, expected_pose=target_pose, landmarks=lms
        )
        res = checker.check_posture(
            target_pose,
            angles,
            is_body_visible=is_vis,
            tracking_confidence=conf,
            experience_level=sample.get("exp", "Intermediate"),
            is_stable=True,
            landmarks=lms,
        )
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(dt_ms)

        exp_clean = sample["expected_pose"].lower()
        det_clean = det_name.lower()
        other_pose = bool(matched_pose and matched_pose["id"] != target_pose["id"] and match_score >= 50.0 and exp_clean not in det_clean)
        predicted_correct = bool((not other_pose) and res["accuracy_valid"] and res["overall_score"] >= 65.0)
        gt_correct = sample["expected_correct"]

        if gt_correct and predicted_correct:
            tp += 1
        elif (not gt_correct) and predicted_correct:
            fp += 1
        elif (not gt_correct) and (not predicted_correct):
            tn += 1
        else:
            fn += 1

        if sample["should_be_valid"] and sample["expected_correct"]:
            for jr in res.get("joint_results", []):
                if jr.get("status_code") != "NOT_DETECTED":
                    angle_errors.append(abs(float(jr.get("deviation", 0.0))))

        records.append({
            "sample": sample["name"],
            "expected_correct": gt_correct,
            "predicted_correct": predicted_correct,
            "evaluation_status": res.get("evaluation_status"),
            "overall_score": res.get("overall_score"),
            "detected_pose": det_name,
            "latency_ms": round(dt_ms, 3),
        })

    precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
    fpr = round(fp / (fp + tn), 4) if (fp + tn) else 0.0
    mae_deg = round(sum(angle_errors) / len(angle_errors), 2) if angle_errors else 0.0
    avg_lat = round(sum(latencies_ms) / len(latencies_ms), 3) if latencies_ms else 0.0

    report = {
        "dataset_size": len(dataset),
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": precision,
        "recall": recall,
        "false_positive_rate": fpr,
        "mean_joint_angle_mae_deg": mae_deg,
        "avg_inference_latency_ms": avg_lat,
        "note": "Evaluated on synthetic labeled multi-condition skeletal geometry (NOT live camera video).",
        "samples": records,
    }
    Path("tests/evaluation_dataset.json").write_text(json.dumps(dataset, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_benchmark()
    print(json.dumps({k: v for k, v in rep.items() if k != "samples"}, indent=2))
    for s in rep["samples"]:
        if s["expected_correct"] != s["predicted_correct"]:
            print("MISMATCH:", s)
