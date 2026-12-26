"""
Angle and Geometric Calculation Module for AI Yoga Assistant.
Provides mathematically rigorous vector angle calculations, limb alignments,
and normalized keypoint geometric features.
"""

import math
from typing import Any, Dict, List, Optional, Tuple, Union
import numpy as np


class AngleCalculator:
    """Calculates 2D and 3D geometric angles between anatomical landmarks."""

    @staticmethod
    def calculate_angle(
        point_a: Union[List[float], Tuple[float, ...], np.ndarray],
        point_b: Union[List[float], Tuple[float, ...], np.ndarray],
        point_c: Union[List[float], Tuple[float, ...], np.ndarray],
        aspect_ratio: float = 1.0,
        use_3d: bool = False,
    ) -> float:
        """
        Calculates the interior angle at point_b formed by segments BA and BC in degrees.
        Applies optional isotropic aspect_ratio scaling to horizontal coordinates so
        non-square camera feeds (e.g. 16:9 webcams) do not distort planar angles.
        """
        try:
            ar = float(aspect_ratio) if aspect_ratio and aspect_ratio > 0 else 1.0
            if use_3d and len(point_a) >= 3 and len(point_b) >= 3 and len(point_c) >= 3:
                a = np.array([point_a[0] * ar, point_a[1], point_a[2] * ar], dtype=np.float64)
                b = np.array([point_b[0] * ar, point_b[1], point_b[2] * ar], dtype=np.float64)
                c = np.array([point_c[0] * ar, point_c[1], point_c[2] * ar], dtype=np.float64)
            else:
                a = np.array([point_a[0] * ar, point_a[1]], dtype=np.float64)
                b = np.array([point_b[0] * ar, point_b[1]], dtype=np.float64)
                c = np.array([point_c[0] * ar, point_c[1]], dtype=np.float64)

            # Vectors BA and BC
            ba = a - b
            bc = c - b

            # Compute Euclidean norms
            norm_ba = np.linalg.norm(ba)
            norm_bc = np.linalg.norm(bc)

            # Check for zero-length vectors (coinciding points)
            if norm_ba < 1e-7 or norm_bc < 1e-7:
                return 0.0

            # Dot product
            dot_prod = np.dot(ba, bc)

            # Cosine with clamping to avoid precision domain errors
            cosine_angle = dot_prod / (norm_ba * norm_bc)
            cosine_angle = np.clip(cosine_angle, -1.0, 1.0)

            # Compute angle in radians and convert to degrees
            angle_rad = np.arccos(cosine_angle)
            angle_deg = np.degrees(angle_rad)

            return float(round(angle_deg, 2))
        except Exception:
            return 0.0

    @staticmethod
    def calculate_angle_with_vertical(
        point_top: Union[List[float], Tuple[float, ...], np.ndarray],
        point_bottom: Union[List[float], Tuple[float, ...], np.ndarray],
        aspect_ratio: float = 1.0,
    ) -> float:
        """
        Calculates the angle (in degrees) of a segment (e.g. spine from hip to shoulder)
        relative to the horizontal floor (90° = upright vertical, 0° = flat horizontal).
        """
        try:
            ar = float(aspect_ratio) if aspect_ratio and aspect_ratio > 0 else 1.0
            dx = (point_top[0] - point_bottom[0]) * ar
            dy = point_bottom[1] - point_top[1]  # Note: Image Y is inverted (0 is top)

            if abs(dx) < 1e-7 and abs(dy) < 1e-7:
                return 90.0

            # Calculate angle with horizontal x-axis in degrees
            angle_rad = math.atan2(dy, dx)
            angle_deg = math.degrees(angle_rad)

            # Convert to inclination from horizontal ground (0 to 180)
            if angle_deg < 0:
                angle_deg += 180.0

            return float(round(angle_deg, 2))
        except Exception:
            return 90.0

    @staticmethod
    def calculate_angle_with_horizontal(
        point_a: Union[List[float], Tuple[float, ...], np.ndarray],
        point_b: Union[List[float], Tuple[float, ...], np.ndarray],
        aspect_ratio: float = 1.0,
    ) -> float:
        """
        Calculates the tilt angle of a segment relative to horizontal (0° = level).
        """
        try:
            ar = float(aspect_ratio) if aspect_ratio and aspect_ratio > 0 else 1.0
            dx = (point_b[0] - point_a[0]) * ar
            dy = point_b[1] - point_a[1]
            if abs(dx) < 1e-7:
                return 90.0
            angle_rad = math.atan2(abs(dy), abs(dx))
            return float(round(math.degrees(angle_rad), 2))
        except Exception:
            return 0.0

    @staticmethod
    def calculate_distance(
        point_a: Union[List[float], Tuple[float, ...], np.ndarray],
        point_b: Union[List[float], Tuple[float, ...], np.ndarray],
    ) -> float:
        """Calculates Euclidean distance between two points."""
        try:
            a = np.array([point_a[0], point_a[1]], dtype=np.float64)
            b = np.array([point_b[0], point_b[1]], dtype=np.float64)
            return float(np.linalg.norm(a - b))
        except Exception:
            return 0.0

    @classmethod
    def extract_all_angles(
        cls,
        landmarks: Dict[str, Dict[str, float]],
        aspect_ratio: float = 1.0,
        use_3d: bool = False,
    ) -> Dict[str, float]:
        """
        Extracts all standard yoga joint angles from a landmark dictionary.
        Applies isotropic aspect_ratio scaling so non-square video streams stay accurate.
        """
        angles: Dict[str, float] = {}
        ar = float(aspect_ratio) if aspect_ratio and aspect_ratio > 0 else 1.0

        def get_coords(name: str) -> Optional[Tuple[float, float, float]]:
            lm = landmarks.get(name)
            if not lm or not isinstance(lm, dict) or "x" not in lm or "y" not in lm:
                return None
            try:
                x = float(lm["x"])
                y = float(lm["y"])
                z = float(lm.get("z", 0.0))
                vis = float(lm.get("visibility", 1.0))
            except (ValueError, TypeError):
                return None

            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                return None
            if vis < 0.35:  # Occluded or low-confidence keypoint
                return None
            return (x, y, z)

        # Keypoints
        l_shoulder = get_coords("LEFT_SHOULDER")
        r_shoulder = get_coords("RIGHT_SHOULDER")
        l_elbow = get_coords("LEFT_ELBOW")
        r_elbow = get_coords("RIGHT_ELBOW")
        l_wrist = get_coords("LEFT_WRIST")
        r_wrist = get_coords("RIGHT_WRIST")
        l_hip = get_coords("LEFT_HIP")
        r_hip = get_coords("RIGHT_HIP")
        l_knee = get_coords("LEFT_KNEE")
        r_knee = get_coords("RIGHT_KNEE")
        l_ankle = get_coords("LEFT_ANKLE")
        r_ankle = get_coords("RIGHT_ANKLE")

        # Left Arm / Elbow Angle (Shoulder - Elbow - Wrist)
        if l_shoulder and l_elbow and l_wrist:
            angles["left_elbow"] = cls.calculate_angle(l_shoulder, l_elbow, l_wrist, aspect_ratio=ar, use_3d=use_3d)

        # Right Arm / Elbow Angle (Shoulder - Elbow - Wrist)
        if r_shoulder and r_elbow and r_wrist:
            angles["right_elbow"] = cls.calculate_angle(r_shoulder, r_elbow, r_wrist, aspect_ratio=ar, use_3d=use_3d)

        # Left Shoulder / Armpit Angle (Hip - Shoulder - Elbow)
        if l_hip and l_shoulder and l_elbow:
            angles["left_shoulder"] = cls.calculate_angle(l_hip, l_shoulder, l_elbow, aspect_ratio=ar, use_3d=use_3d)

        # Right Shoulder / Armpit Angle (Hip - Shoulder - Elbow)
        if r_hip and r_shoulder and r_elbow:
            angles["right_shoulder"] = cls.calculate_angle(r_hip, r_shoulder, r_elbow, aspect_ratio=ar, use_3d=use_3d)

        # Left Knee Angle (Hip - Knee - Ankle)
        if l_hip and l_knee and l_ankle:
            angles["left_knee"] = cls.calculate_angle(l_hip, l_knee, l_ankle, aspect_ratio=ar, use_3d=use_3d)

        # Right Knee Angle (Hip - Knee - Ankle)
        if r_hip and r_knee and r_ankle:
            angles["right_knee"] = cls.calculate_angle(r_hip, r_knee, r_ankle, aspect_ratio=ar, use_3d=use_3d)

        # Left Hip Angle (Shoulder - Hip - Knee)
        if l_shoulder and l_hip and l_knee:
            angles["left_hip"] = cls.calculate_angle(l_shoulder, l_hip, l_knee, aspect_ratio=ar, use_3d=use_3d)

        # Right Hip Angle (Shoulder - Hip - Knee)
        if r_shoulder and r_hip and r_knee:
            angles["right_hip"] = cls.calculate_angle(r_shoulder, r_hip, r_knee, aspect_ratio=ar, use_3d=use_3d)

        # Torso Verticality (Mid Shoulder - Mid Hip relative to vertical)
        if l_shoulder and r_shoulder and l_hip and r_hip:
            mid_shoulder = (
                (l_shoulder[0] + r_shoulder[0]) / 2.0,
                (l_shoulder[1] + r_shoulder[1]) / 2.0,
            )
            mid_hip = (
                (l_hip[0] + r_hip[0]) / 2.0,
                (l_hip[1] + r_hip[1]) / 2.0,
            )
            angles["torso_vertical"] = cls.calculate_angle_with_vertical(mid_shoulder, mid_hip, aspect_ratio=ar)

        # Shoulder Level Tilt (Angle of shoulder line relative to horizontal)
        if l_shoulder and r_shoulder:
            angles["shoulder_tilt"] = cls.calculate_angle_with_horizontal(l_shoulder, r_shoulder, aspect_ratio=ar)

        # Hip Level Tilt (Angle of hip line relative to horizontal)
        if l_hip and r_hip:
            angles["hip_tilt"] = cls.calculate_angle_with_horizontal(l_hip, r_hip, aspect_ratio=ar)

        return angles

    @classmethod
    def extract_posture_geometry(
        cls,
        landmarks: Optional[Dict[str, Dict[str, float]]],
        aspect_ratio: float = 1.0,
    ) -> Dict[str, Any]:
        """
        Extracts body-level spatial orientation features (standing vs prone, vertical leg drop)
        so poses with similar flexion angles (e.g. Natarajasana vs Bhujangasana) never overlap.
        """
        if not landmarks:
            return {}

        def _vis_pt(key: str) -> Optional[Tuple[float, float]]:
            lm = landmarks.get(key)
            if not isinstance(lm, dict) or "x" not in lm or "y" not in lm:
                return None
            try:
                vis = float(lm.get("visibility", 1.0))
                if vis < 0.35:
                    return None
                return float(lm["x"]), float(lm["y"])
            except (TypeError, ValueError):
                return None

        ls, rs = _vis_pt("LEFT_SHOULDER"), _vis_pt("RIGHT_SHOULDER")
        lh, rh = _vis_pt("LEFT_HIP"), _vis_pt("RIGHT_HIP")
        la, ra = _vis_pt("LEFT_ANKLE"), _vis_pt("RIGHT_ANKLE")

        geo: Dict[str, Any] = {}
        if ls and rs and lh and rh:
            mid_s = ((ls[0] + rs[0]) / 2.0, (ls[1] + rs[1]) / 2.0)
            mid_h = ((lh[0] + rh[0]) / 2.0, (lh[1] + rh[1]) / 2.0)
            geo["torso_inclination"] = cls.calculate_angle_with_horizontal(mid_s, mid_h, aspect_ratio=aspect_ratio)
            geo["torso_upright"] = mid_s[1] < mid_h[1]

            drops = []
            if la:
                drops.append(la[1] - lh[1])
            if ra:
                drops.append(ra[1] - rh[1])
            if drops:
                # Normalized drop below hips vs ankle-pair asymmetry
                geo["max_hip_ankle_dy"] = round(max(drops), 4)
                geo["min_hip_ankle_dy"] = round(min(drops), 4)
                if len(drops) == 2:
                    geo["ankle_vertical_diff"] = round(abs(drops[0] - drops[1]), 4)
        return geo
