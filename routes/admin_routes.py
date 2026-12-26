"""
Secure Administrator-Only Operations & Telemetry Blueprint.
All endpoints verify strict admin privilege (session is_admin/role=='admin' or ADMIN_TOKEN),
never expose password hashes or customer private health secrets indiscriminately,
and log every administrative action to audit_logs.
"""

import hmac
import json
import logging
import os
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

from flask import Blueprint, current_app, jsonify, request, session

from security.middleware import get_client_ip, hash_ip, sanitize_text, validate_image_upload

logger = logging.getLogger(__name__)


def create_admin_blueprint(
    db_getter: Callable[[], Any],
    pose_cache_refresher: Callable[[], Any],
    kiki_service: Any,
) -> Blueprint:
    bp = Blueprint("admin_bp", __name__)

    def _check_admin() -> Tuple[bool, Optional[int]]:
        auth_header = request.headers.get("Authorization", "")
        bearer_token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
        admin_token = request.args.get("admin_token") or request.headers.get("X-Admin-Token") or bearer_token
        configured_token = os.environ.get("ADMIN_TOKEN", "").strip()

        if configured_token and admin_token and hmac.compare_digest(admin_token, configured_token):
            return True, session.get("user_id")

        uid = session.get("user_id")
        if uid:
            db = db_getter()
            user = db.get_user_by_id(int(uid))
            if user and (bool(user.get("is_admin")) or user.get("role") == "admin"):
                return True, int(uid)
        return False, None

    @bp.before_request
    def enforce_admin_auth():
        ok, _ = _check_admin()
        if not ok:
            return jsonify({"status": "error", "message": "Access denied: Administrative privileges required."}), 403
        return None

    @bp.route("/api/admin/overview", methods=["GET"])
    def admin_overview():
        db = db_getter()
        with db.get_connection() as conn:
            users_cnt = conn.execute("SELECT COUNT(*) AS c FROM users;").fetchone()["c"]
            sessions_cnt = conn.execute("SELECT COUNT(*) AS c FROM practice_sessions;").fetchone()["c"]
            guided_cnt = conn.execute("SELECT COUNT(*) AS c FROM guided_session_logs;").fetchone()["c"]
            poses_cnt = conn.execute("SELECT COUNT(*) AS c FROM poses;").fetchone()["c"]
            pending_teachers = conn.execute("SELECT COUNT(*) AS c FROM yoga_teacher_profiles WHERE verification_status = 'PENDING';").fetchone()["c"]
            approved_teachers = conn.execute("SELECT COUNT(*) AS c FROM yoga_teacher_profiles WHERE verification_status = 'APPROVED';").fetchone()["c"]
            open_reports = conn.execute("SELECT COUNT(*) AS c FROM conversation_reports WHERE status = 'open';").fetchone()["c"]
            sec_alerts = conn.execute("SELECT COUNT(*) AS c FROM security_events WHERE severity IN ('warning', 'critical');").fetchone()["c"]
            avg_score_row = conn.execute("SELECT COALESCE(AVG(average_score), 0.0) AS avg_s FROM practice_sessions;").fetchone()
            recent_daily = conn.execute(
                """
                SELECT activity_date, SUM(sessions_count) AS sessions, COUNT(DISTINCT user_id) AS users
                FROM daily_activity
                GROUP BY activity_date
                ORDER BY activity_date DESC
                LIMIT 14;
                """
            ).fetchall()

        return jsonify({
            "status": "success",
            "overview": {
                "total_users": users_cnt,
                "total_sessions": sessions_cnt + guided_cnt,
                "total_poses": poses_cnt,
                "pending_teachers": pending_teachers,
                "approved_teachers": approved_teachers,
                "open_reports": open_reports,
                "security_alerts": sec_alerts,
                "global_avg_accuracy": round(float(avg_score_row["avg_s"]), 1) if avg_score_row else 0.0,
                "daily_activity": [dict(r) for r in reversed(recent_daily)],
            },
            "db_health": db.health_check(),
            "ai_provider": kiki_service.get_provider_status(),
        })

    @bp.route("/api/admin/users", methods=["GET"])
    def admin_list_users():
        db = db_getter()
        users = db.get_all_users()
        return jsonify({"status": "success", "users": users})

    @bp.route("/api/admin/users/<int:target_id>/suspend", methods=["POST"])
    def admin_suspend_user(target_id: int):
        _, actor_id = _check_admin()
        if actor_id and int(actor_id) == int(target_id):
            return jsonify({"status": "error", "message": "Administrators cannot suspend their own account."}), 400
        data = request.get_json(silent=True) or {}
        suspend = bool(data.get("suspend", True))
        reason = sanitize_text(data.get("reason", "Administrative action"), 250)

        db = db_getter()
        target = db.get_user_by_id(target_id)
        if not target:
            return jsonify({"status": "error", "message": "User not found."}), 404

        with db.get_connection() as conn:
            conn.execute(
                "UPDATE users SET is_suspended = ?, suspended_reason = ? WHERE id = ?;",
                (1 if suspend else 0, reason if suspend else "", target_id),
            )
        if suspend:
            db.revoke_all_user_sessions(target_id)

        db.log_audit_action(actor_id, "admin", "suspend_user" if suspend else "unsuspend_user", "user", str(target_id), {"reason": reason})
        db.log_security_event("admin_user_suspension_changed", severity="warning", user_id=target_id, details={"suspended": suspend, "actor_id": actor_id})
        return jsonify({"status": "success", "user_id": target_id, "is_suspended": suspend})

    @bp.route("/api/admin/teachers", methods=["GET"])
    def admin_list_teachers():
        db = db_getter()
        status_filter = sanitize_text(request.args.get("status", ""), 20).upper()
        with db.get_connection() as conn:
            if status_filter in ("PENDING", "APPROVED", "REJECTED", "SUSPENDED"):
                rows = conn.execute("SELECT * FROM yoga_teacher_profiles WHERE verification_status = ? ORDER BY created_at DESC;", (status_filter,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM yoga_teacher_profiles ORDER BY CASE verification_status WHEN 'PENDING' THEN 0 WHEN 'APPROVED' THEN 1 ELSE 2 END, created_at DESC;").fetchall()
            teachers = [db._hydrate_teacher_row(r, include_private_contact=True) for r in rows]
        return jsonify({"status": "success", "teachers": teachers})

    @bp.route("/api/admin/teachers/<int:profile_id>/verify", methods=["POST"])
    def admin_verify_teacher(profile_id: int):
        _, actor_id = _check_admin()
        data = request.get_json(silent=True) or {}
        decision = sanitize_text(data.get("status", ""), 20).upper()
        reason = sanitize_text(data.get("reason", ""), 400)
        if decision not in ("APPROVED", "REJECTED", "SUSPENDED", "PENDING"):
            return jsonify({"status": "error", "message": "Invalid verification status."}), 400

        db = db_getter()
        updated = db.set_teacher_verification_status(profile_id, decision, admin_user_id=actor_id or 1, reason=reason)
        if not updated:
            return jsonify({"status": "error", "message": "Teacher application not found."}), 404

        db.log_audit_action(actor_id, "admin", f"teacher_{decision.lower()}", "teacher_profile", str(profile_id), {"reason": reason})
        return jsonify({"status": "success", "teacher": updated})

    @bp.route("/api/admin/poses", methods=["POST"])
    def admin_create_pose():
        _, actor_id = _check_admin()
        data = request.get_json(silent=True) or {}
        name = sanitize_text(data.get("name", ""), 100)
        if not name:
            return jsonify({"status": "error", "message": "Pose name is required."}), 400
        db = db_getter()
        rules = data.get("rules", [])
        if not isinstance(rules, list) or not rules:
            rules = [{"joint_name": "torso_vertical", "target_angle": 90.0, "tolerance": 15.0, "weight": 20.0, "feedback_message": "Maintain steady spinal alignment"}]

        pose_id = db.add_custom_pose(
            name=name,
            category=sanitize_text(data.get("category", "Standing"), 40),
            difficulty=sanitize_text(data.get("difficulty", "Beginner"), 30),
            goal=sanitize_text(data.get("goal", "Flexibility"), 40),
            description=sanitize_text(data.get("description", ""), 600),
            rules=rules,
            user_id=actor_id or 1,
            hold_duration=int(data.get("hold_duration", 20) or 20),
            benefits=data.get("benefits", []),
            instructions=data.get("instructions", []),
            precautions=sanitize_text(data.get("precautions", ""), 400),
        )
        pose_cache_refresher()
        db.log_audit_action(actor_id, "admin", "create_pose", "pose", str(pose_id), {"name": name})
        return jsonify({"status": "success", "pose_id": pose_id}), 201

    @bp.route("/api/admin/poses/<int:pose_id>/rules", methods=["POST"])
    def admin_update_pose_rules(pose_id: int):
        _, actor_id = _check_admin()
        data = request.get_json(silent=True) or {}
        rules = data.get("rules", [])
        if not isinstance(rules, list) or not rules:
            return jsonify({"status": "error", "message": "At least one joint rule is required."}), 400

        db = db_getter()
        if not db.get_pose_by_id(pose_id):
            return jsonify({"status": "error", "message": "Pose not found."}), 404

        with db.get_connection() as conn:
            conn.execute("DELETE FROM pose_rules WHERE pose_id = ?;", (pose_id,))
            for r in rules:
                target = float(r.get("target_angle", 90.0))
                tol = float(r.get("tolerance", 15.0))
                conn.execute(
                    """
                    INSERT INTO pose_rules (pose_id, joint_name, target_angle, min_angle, max_angle, tolerance, weight, feedback_message)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        pose_id,
                        sanitize_text(r.get("joint_name", "torso_vertical"), 40),
                        target,
                        target - tol,
                        target + tol,
                        tol,
                        float(r.get("weight", 15.0)),
                        sanitize_text(r.get("feedback_message", ""), 200),
                    ),
                )
        pose_cache_refresher()
        db.log_audit_action(actor_id, "admin", "update_pose_rules", "pose", str(pose_id), {"rule_count": len(rules)})
        return jsonify({"status": "success", "pose": db.get_pose_by_id(pose_id)})

    @bp.route("/api/admin/poses/<int:pose_id>/photo", methods=["POST"])
    def admin_upload_pose_photo(pose_id: int):
        _, actor_id = _check_admin()
        db = db_getter()
        pose = db.get_pose_by_id(pose_id)
        if not pose:
            return jsonify({"status": "error", "message": "Pose not found."}), 404
        file = request.files.get("file") or request.files.get("photo")
        upload_dir = Path(current_app.static_folder) / "images" / "poses"
        ok, err_or_name, rel_url = validate_image_upload(file, upload_dir)
        if not ok or not rel_url:
            return jsonify({"status": "error", "message": err_or_name}), 400
        url_path = f"/static/images/poses/{err_or_name}"
        with db.get_connection() as conn:
            conn.execute("UPDATE poses SET photo_webp_path = ? WHERE id = ?;", (url_path, pose_id))
        pose_cache_refresher()
        db.log_audit_action(actor_id, "admin", "upload_pose_photo", "pose", str(pose_id), {"photo_webp_path": url_path})
        return jsonify({"status": "success", "pose_id": pose_id, "image_url": url_path})

    @bp.route("/api/admin/reports", methods=["GET"])
    def admin_list_reports():
        db = db_getter()
        with db.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT cr.*, u_rep.name AS reporter_name, u_tgt.name AS reported_name
                FROM conversation_reports cr
                JOIN users u_rep ON cr.reporter_id = u_rep.id
                JOIN users u_tgt ON cr.reported_user_id = u_tgt.id
                ORDER BY CASE cr.status WHEN 'open' THEN 0 ELSE 1 END, cr.created_at DESC
                LIMIT 100;
                """
            ).fetchall()
            return jsonify({"status": "success", "reports": [dict(r) for r in rows]})

    @bp.route("/api/admin/reports/<int:report_id>/resolve", methods=["POST"])
    def admin_resolve_report(report_id: int):
        _, actor_id = _check_admin()
        data = request.get_json(silent=True) or {}
        status = sanitize_text(data.get("status", "resolved"), 20).lower()
        notes = sanitize_text(data.get("admin_notes", ""), 400)
        if status not in ("open", "reviewed", "resolved"):
            return jsonify({"status": "error", "message": "Invalid status."}), 400
        db = db_getter()
        with db.get_connection() as conn:
            cur = conn.execute(
                "UPDATE conversation_reports SET status = ?, admin_notes = ?, reviewed_by = ? WHERE id = ?;",
                (status, notes, actor_id, report_id),
            )
            if cur.rowcount == 0:
                return jsonify({"status": "error", "message": "Report not found."}), 404
        db.log_audit_action(actor_id, "admin", "resolve_conversation_report", "conversation_report", str(report_id), {"status": status})
        return jsonify({"status": "success", "report_id": report_id, "report_status": status})

    @bp.route("/api/admin/security-events", methods=["GET"])
    def admin_security_events():
        db = db_getter()
        with db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM security_events ORDER BY id DESC LIMIT 100;").fetchall()
            return jsonify({"status": "success", "events": [dict(r) for r in rows]})

    @bp.route("/api/admin/audit-logs", methods=["GET"])
    def admin_audit_logs():
        db = db_getter()
        with db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 100;").fetchall()
            return jsonify({"status": "success", "logs": [dict(r) for r in rows]})

    @bp.route("/api/admin/api-usage", methods=["GET"])
    def admin_api_usage():
        db = db_getter()
        with db.get_connection() as conn:
            summary = conn.execute(
                """
                SELECT endpoint, method, COUNT(*) AS calls,
                       ROUND(AVG(latency_ms), 2) AS avg_latency_ms,
                       SUM(CASE WHEN status_code >= 400 THEN 1 ELSE 0 END) AS error_count
                FROM api_usage_logs
                GROUP BY endpoint, method
                ORDER BY calls DESC
                LIMIT 30;
                """
            ).fetchall()
            recent = conn.execute("SELECT * FROM api_usage_logs ORDER BY id DESC LIMIT 50;").fetchall()
        return jsonify({"status": "success", "summary": [dict(r) for r in summary], "recent": [dict(r) for r in recent]})

    @bp.route("/api/admin/health", methods=["GET"])
    def admin_health():
        db = db_getter()
        return jsonify({
            "status": "success",
            "database": db.health_check(),
            "migrations": db.get_migrations(),
            "ai_provider": kiki_service.get_provider_status(),
        })

    return bp
