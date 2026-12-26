"""
Posture Checking Engine for KI.AI — AI Yoga Assistant.
Evaluates user landmark angles against pose-specific rules / templates,
computes bilateral symmetry, balance estimation, mobility/experience-adapted
tolerances, occlusion & camera guidance, and targeted directional feedback.
Note: Identifies visible posture deviations only; never claims medical diagnosis.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple
from analysis.feedback import FeedbackEngine
from analysis.score_calculator import ScoreCalculator
from config import settings

logger = logging.getLogger(__name__)


class PostureChecker:
    """Evaluates actual user joint angles against expected pose rules."""

    MIRROR_MAP = {
        "left_knee": "right_knee",
        "right_knee": "left_knee",
        "left_hip": "right_hip",
        "right_hip": "left_hip",
        "left_shoulder": "right_shoulder",
        "right_shoulder": "left_shoulder",
        "left_elbow": "right_elbow",
        "right_elbow": "left_elbow",
        "left_wrist": "right_wrist",
        "right_wrist": "left_wrist",
        "left_ankle": "right_ankle",
        "right_ankle": "left_ankle",
    }

    SYMMETRIC_PAIRS = [
        ("left_knee", "right_knee"),
        ("left_hip", "right_hip"),
        ("left_shoulder", "right_shoulder"),
        ("left_elbow", "right_elbow"),
    ]

    def __init__(self):
        self.feedback_engine = FeedbackEngine()

    @staticmethod
    def _mirror_feedback_text(text: Optional[str]) -> Optional[str]:
        """Swaps explicit left/right words cleanly when mirrored rule matching applies."""
        if not text:
            return text
        tok = "\x00SWAP\x00"
        out = text.replace("Left", tok).replace("Right", "Left").replace(tok, "Right")
        out = out.replace("left", tok).replace("right", "left").replace(tok, "right")
        return out

    @staticmethod
    def _effective_tolerance(
        base_tolerance: float,
        joint_name: str,
        experience_level: str = "Beginner",
        mobility_limitations: str = "",
    ) -> float:
        """
        Adapts tolerance gently for beginners or user-reported mobility limitations
        so safe comfort range is respected without lowering injury protection.
        """
        tol = float(base_tolerance)
        lvl = (experience_level or "").lower()
        if "adv" in lvl:
            tol = max(8.0, tol - 2.0)
        elif "begin" in lvl:
            tol = min(28.0, tol + 3.0)

        mob = (mobility_limitations or "").lower()
        if mob:
            for region in ("knee", "hip", "shoulder", "elbow", "back", "spine", "ankle"):
                if region in mob and (region in joint_name or (region == "back" and "torso" in joint_name)):
                    tol = min(30.0, tol + 5.0)
                    break
        return tol

    def _evaluate_joints(
        self,
        rules: List[Dict[str, Any]],
        actual_angles: Dict[str, float],
        mirrored: bool = False,
        experience_level: str = "Intermediate",
        mobility_limitations: str = "",
    ) -> List[Dict[str, Any]]:
        """Evaluates joints against pose-specific rules directly or mirrored."""
        joint_results: List[Dict[str, Any]] = []

        for rule in rules:
            joint_name = rule.get("joint_name", "")
            eval_joint = self.MIRROR_MAP.get(joint_name, joint_name) if mirrored else joint_name
            target_angle = float(rule.get("target_angle", 0.0))
            base_tol = float(rule.get("tolerance", settings.DEFAULT_TOLERANCE_DEGREES))
            tolerance = self._effective_tolerance(base_tol, eval_joint, experience_level, mobility_limitations)
            weight = float(rule.get("weight", 10.0))
            custom_msg = self._mirror_feedback_text(rule.get("feedback_message")) if mirrored else rule.get("feedback_message")

            actual_angle = actual_angles.get(eval_joint)

            if actual_angle is None:
                joint_results.append({
                    "joint_name": eval_joint,
                    "formatted_name": FeedbackEngine.format_joint_name(eval_joint),
                    "actual_angle": 0.0,
                    "target_angle": target_angle,
                    "tolerance": tolerance,
                    "deviation": 999.0,
                    "is_correct": False,
                    "score": 0.0,
                    "weight": weight,
                    "status_code": "NOT_DETECTED",
                    "status_label": "Not Detected",
                    "status_dot": "⚪",
                    "status_color": "#94A3B8",
                    "feedback_message": f"{FeedbackEngine.format_joint_name(eval_joint)}: Not visible (adjust framing)",
                })
                continue

            if actual_angle is not None:
                if eval_joint == "torso_vertical":
                    if target_angle <= 95.0 and actual_angle > 90.0:
                        actual_angle = round(180.0 - actual_angle, 2)
                    elif target_angle > 95.0 and actual_angle < 90.0:
                        actual_angle = round(180.0 - actual_angle, 2)
                deviation = abs(actual_angle - target_angle)
            else:
                deviation = 999.0
            is_correct = deviation <= tolerance
            score = ScoreCalculator.calculate_joint_score(actual_angle, target_angle, tolerance)

            if is_correct:
                status_code = "CORRECT"
                status_label = "Correct"
                status_dot = "🟢"
                status_color = "#10B981"
                feedback_msg = f"{FeedbackEngine.format_joint_name(eval_joint)} aligned cleanly."
            elif deviation <= (tolerance * 1.4):
                status_code = "WARNING"
                status_label = "Adjust Slightly"
                status_dot = "🟡"
                status_color = "#F59E0B"
                feedback_msg = custom_msg or FeedbackEngine.generate_correction_message(
                    eval_joint, actual_angle, target_angle
                )
            else:
                status_code = "INCORRECT"
                status_label = "Needs Correction"
                status_dot = "🔴"
                status_color = "#EF4444"
                feedback_msg = custom_msg or FeedbackEngine.generate_correction_message(
                    eval_joint, actual_angle, target_angle
                )

            joint_results.append({
                "joint_name": eval_joint,
                "formatted_name": FeedbackEngine.format_joint_name(eval_joint),
                "actual_angle": actual_angle,
                "target_angle": target_angle,
                "tolerance": tolerance,
                "deviation": round(deviation, 1),
                "is_correct": is_correct,
                "score": score,
                "weight": weight,
                "status_code": status_code,
                "status_label": status_label,
                "status_dot": status_dot,
                "status_color": status_color,
                "feedback_message": feedback_msg,
            })

        return joint_results

    @classmethod
    def compute_symmetry_and_balance(
        cls,
        rules: List[Dict[str, Any]],
        actual_angles: Dict[str, float],
        is_stable: Optional[bool] = None,
    ) -> Tuple[float, float, Optional[str]]:
        """
        Computes:
        1. Left/right symmetry score (for bilaterally symmetric rules)
        2. Balance estimation score from shoulder/hip horizontal levelness + torso verticality
        """
        rule_targets: Dict[str, float] = {}
        for r in rules:
            jn = r.get("joint_name", "")
            if jn:
                rule_targets[jn] = float(r.get("target_angle", 0.0))

        sym_scores: List[float] = []
        asym_note: Optional[str] = None
        max_sym_diff = 0.0

        for left_j, right_j in cls.SYMMETRIC_PAIRS:
            if left_j in rule_targets and right_j in rule_targets:
                # Only compare symmetry when pose rule expects matching angles on both sides
                if abs(rule_targets[left_j] - rule_targets[right_j]) <= 12.0:
                    la = actual_angles.get(left_j)
                    ra = actual_angles.get(right_j)
                    if la is not None and ra is not None:
                        diff = abs(la - ra)
                        pair_score = max(0.0, 100.0 - (diff * 2.2))
                        sym_scores.append(pair_score)
                        if diff > max_sym_diff and diff > 14.0:
                            max_sym_diff = diff
                            region = left_j.replace("left_", "")
                            asym_note = f"Keep your left and right {region}s level and symmetrical."

        symmetry_score = round(sum(sym_scores) / len(sym_scores), 1) if sym_scores else 100.0

        # Balance estimation from shoulder_tilt, hip_tilt (0° = perfectly level) & stability
        tilt_penalties = []
        for tilt_key in ("shoulder_tilt", "hip_tilt"):
            if tilt_key in actual_angles:
                tilt_penalties.append(min(100.0, float(actual_angles[tilt_key]) * 3.0))
        if tilt_penalties:
            balance_score = max(0.0, 100.0 - (sum(tilt_penalties) / len(tilt_penalties)))
        else:
            balance_score = 85.0
        if is_stable is False:
            balance_score = max(0.0, balance_score - 15.0)
        balance_score = round(balance_score, 1)

        return symmetry_score, balance_score, asym_note

    @staticmethod
    def analyze_orientation_and_framing(landmarks: Optional[Dict[str, Any]]) -> Tuple[str, str, str]:
        """
        Determines body orientation ('front' | 'left_facing' | 'right_facing' | 'unknown'),
        framing distance guidance, and camera perspective tilt warnings from live landmarks.
        """
        if not landmarks:
            return "unknown", "", ""
        ls = landmarks.get("LEFT_SHOULDER")
        rs = landmarks.get("RIGHT_SHOULDER")
        lh = landmarks.get("LEFT_HIP")
        rh = landmarks.get("RIGHT_HIP")
        nose = landmarks.get("NOSE")
        la = landmarks.get("LEFT_ANKLE")
        ra = landmarks.get("RIGHT_ANKLE")

        orientation = "front"
        if ls and rs:
            sx_diff = abs(float(ls.get("x", 0.5)) - float(rs.get("x", 0.5)))
            sz_diff = float(ls.get("z", 0.0)) - float(rs.get("z", 0.0))
            if sx_diff < 0.085:
                if sz_diff > 0.03:
                    orientation = "right_facing"
                elif sz_diff < -0.03:
                    orientation = "left_facing"
                else:
                    orientation = "side_profile"

        xs = [float(v.get("x", 0.5)) for v in landmarks.values() if isinstance(v, dict) and v.get("visibility", 0) >= 0.4]
        ys = [float(v.get("y", 0.5)) for v in landmarks.values() if isinstance(v, dict) and v.get("visibility", 0) >= 0.4]
        framing_guidance = ""
        if ys:
            height_span = max(ys) - min(ys)
            if min(ys) < 0.03 or max(ys) > 0.97 or height_span > 0.92:
                framing_guidance = "Step slightly farther back so your head and feet fit comfortably inside the frame."
            elif height_span < 0.30:
                framing_guidance = "Step closer to the camera so joints are resolved clearly."
            elif xs and ((max(xs) + min(xs)) / 2.0 < 0.28 or (max(xs) + min(xs)) / 2.0 > 0.72):
                framing_guidance = "Center yourself horizontally in the camera view."

        perspective_warning = ""
        if nose and (la or ra):
            ank_y = float((la or ra).get("y", 0.9))
            if abs(ank_y - float(nose.get("y", 0.1))) < 0.25 and orientation == "front":
                perspective_warning = "Camera angle appears steeply tilted or horizontal; place camera near waist/chest height."

        return orientation, framing_guidance, perspective_warning

    def check_posture(
        self,
        pose_data: Dict[str, Any],
        actual_angles: Dict[str, float],
        is_body_visible: bool = True,
        visibility_message: str = "",
        tracking_confidence: Optional[float] = None,
        experience_level: str = "Intermediate",
        mobility_limitations: str = "",
        is_stable: Optional[bool] = None,
        lighting_warning: str = "",
        landmarks: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Compares extracted angles against pose-specific rules and returns comprehensive
        biomechanical evaluation (never fabricating scores under low tracking confidence).
        """
        rules = pose_data.get("rules", [])
        pose_name = pose_data.get("name", "Unknown Pose")
        pose_id = pose_data.get("id")

        body_orientation, framing_guidance, perspective_warning = self.analyze_orientation_and_framing(landmarks)
        low_conf = tracking_confidence is not None and tracking_confidence < 0.45
        if not is_body_visible or low_conf:
            msg = visibility_message or "Unable to evaluate — adjust camera position."
            return {
                "pose_id": pose_id,
                "pose_name": pose_name,
                "overall_score": 0.0,
                "display_score": None,
                "evaluation_status": "UNABLE_TO_EVALUATE",
                "score_level": "INCORRECT",
                "level_info": settings.SCORE_LEVELS["INCORRECT"],
                "status_state": "insufficient_data",
                "joint_results": [],
                "incorrect_joints": [],
                "critical_incorrect_joints": [],
                "symmetry_score": 0.0,
                "balance_score": 0.0,
                "movement_stability": 100.0 if is_stable else 55.0,
                "tracking_confidence": tracking_confidence,
                "body_orientation": body_orientation,
                "framing_guidance": framing_guidance,
                "perspective_warning": perspective_warning,
                "lighting_warning": lighting_warning or "",
                "primary_feedback": msg,
                "all_feedback": [msg],
                "structured_feedback": [],
                "is_body_visible": False,
                "is_valid": False,
                "accuracy_valid": False,
                "disclaimer": "Visible posture deviations only — not a medical assessment.",
            }

        # Check both direct and mirrored orientation, choosing the best match
        direct_results = self._evaluate_joints(
            rules, actual_angles, mirrored=False,
            experience_level=experience_level, mobility_limitations=mobility_limitations,
        )
        direct_score, _, _ = ScoreCalculator.calculate_overall_score(direct_results)

        mirrored_results = self._evaluate_joints(
            rules, actual_angles, mirrored=True,
            experience_level=experience_level, mobility_limitations=mobility_limitations,
        )
        mirrored_score, _, _ = ScoreCalculator.calculate_overall_score(mirrored_results)

        if mirrored_score > direct_score and (mirrored_score - direct_score) > 4.0:
            joint_results = mirrored_results
        else:
            joint_results = direct_results

        overall_score, level_key, level_info = ScoreCalculator.calculate_overall_score(joint_results)

        symmetry_score, balance_score, asym_note = self.compute_symmetry_and_balance(
            rules, actual_angles, is_stable=is_stable
        )

        # Penalize score if confidence is borderline (0.45 - 0.60) so low confidence never scores 100%
        if tracking_confidence is not None and tracking_confidence < 0.60:
            overall_score = round(overall_score * (tracking_confidence / 0.60), 1)
            level_key, level_info = ScoreCalculator.get_score_level(overall_score)

        incorrect_joints = [
            j["joint_name"] for j in joint_results if j.get("status_code") in {"WARNING", "INCORRECT", "NOT_DETECTED"}
        ]
        critical_incorrect_joints = [
            j["joint_name"] for j in joint_results if j.get("status_code") in {"INCORRECT", "NOT_DETECTED"}
        ]

        primary_feedback, all_feedback, structured_feedback = self.feedback_engine.produce_primary_feedback(
            joint_results,
            overall_score,
            is_body_visible=True,
        )

        # Occlusion diagnostic if some joints were not detected
        not_detected = [j["formatted_name"] for j in joint_results if j.get("status_code") == "NOT_DETECTED"]
        occlusion_warning = ""
        if not_detected:
            occlusion_warning = f"Occluded landmarks: {', '.join(not_detected[:3])}. Adjust framing or lighting."

        if asym_note and overall_score < 92.0 and asym_note not in all_feedback:
            all_feedback.append(asym_note)

        total_rules = len(rules)
        detected_count = sum(1 for j in joint_results if j.get("status_code") != "NOT_DETECTED")
        warning_count = sum(1 for j in joint_results if j.get("status_code") == "WARNING")
        incorrect_count = sum(1 for j in joint_results if j.get("status_code") == "INCORRECT")

        if total_rules == 0 or (detected_count / total_rules) < 0.5:
            status_state = "insufficient_data"
            overall_score = 0.0
            primary_feedback = occlusion_warning or "Too few body landmarks visible for accurate evaluation."
        elif incorrect_count > 0:
            status_state = "incorrect"
        elif warning_count > 0:
            status_state = "adjust"
        elif overall_score >= settings.SCORE_GOOD_THRESHOLD:
            status_state = "correct"
        else:
            status_state = "adjust" if overall_score >= 60.0 else "incorrect"

        valid_eval = status_state != "insufficient_data"
        return {
            "pose_id": pose_id,
            "pose_name": pose_name,
            "overall_score": overall_score,
            "display_score": overall_score if valid_eval else None,
            "evaluation_status": "VALID" if valid_eval else "UNABLE_TO_EVALUATE",
            "score_level": level_key,
            "level_info": level_info,
            "status_state": status_state,
            "joint_results": joint_results,
            "incorrect_joints": incorrect_joints,
            "critical_incorrect_joints": critical_incorrect_joints,
            "symmetry_score": symmetry_score,
            "balance_score": balance_score,
            "movement_stability": 100.0 if is_stable else (60.0 if is_stable is False else 80.0),
            "tracking_confidence": tracking_confidence,
            "body_orientation": body_orientation,
            "framing_guidance": framing_guidance,
            "perspective_warning": perspective_warning,
            "occlusion_warning": occlusion_warning,
            "lighting_warning": lighting_warning or "",
            "primary_feedback": primary_feedback if valid_eval else "Unable to evaluate — adjust camera position.",
            "all_feedback": all_feedback,
            "structured_feedback": structured_feedback,
            "is_body_visible": valid_eval,
            "is_valid": valid_eval,
            "accuracy_valid": valid_eval,
            "disclaimer": "Visible posture deviations only — not a medical assessment.",
        }
