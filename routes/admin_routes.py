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
from typing import Any, Callable, Dict, Optional, Tuple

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

    def _admin_identity(actor_id: Optional[int]) -> Dict[str, Any]:
        db = db_getter()
        admin_row = db.get_user_by_id(int(actor_id)) if actor_id else None
        if not admin_row:
            with db.get_connection() as conn:
                r = conn.execute(
                    "SELECT id, name, email, role, is_admin FROM users WHERE is_admin = 1 OR role = 'admin' ORDER BY id ASC LIMIT 1;"
                ).fetchone()
                admin_row = dict(r) if r else None
        name = (admin_row.get("name") if admin_row else "") or "Administrator"
        parts = [p for p in name.strip().split() if p]
        initials = (parts[0][0] + parts[-1][0]).upper() if len(parts) >= 2 else (parts[0][:2].upper() if parts else "AD")
        role_raw = (admin_row.get("role") if admin_row else "admin") or "admin"
        return {
            "id": admin_row.get("id") if admin_row else None,
            "name": name,
            "email": admin_row.get("email", "") if admin_row else "",
            "role": role_raw,
            "role_label": "Administrator" if role_raw == "admin" else role_raw.title(),
            "initials": initials,
        }

    def _measure_server_telemetry() -> Dict[str, Any]:
        import resource
        import sys
        rss_raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS reports ru_maxrss in bytes; Linux reports KiB
        rss_mb = round(rss_raw / (1024 * 1024), 1) if sys.platform == "darwin" else round(rss_raw / 1024.0, 1)
        cpu_pct: Any = "unavailable"
        try:
            import psutil  # type: ignore
            proc = psutil.Process(os.getpid())
            cpu_pct = round(proc.cpu_percent(interval=0.05), 1)
        except Exception:
            cpu_pct = "unavailable"
        return {
            "scope": "server_process",
            "cpu_cores": os.cpu_count() or "unavailable",
            "process_cpu_percent": cpu_pct,
            "process_rss_mb": rss_mb,
            "pid": os.getpid(),
            "python_version": sys.version.split()[0],
        }

    @bp.route("/api/admin/overview", methods=["GET"])
    def admin_overview():
        import time as _t
        _, actor_id = _check_admin()
        db = db_getter()
        t_q0 = _t.perf_counter()
        with db.get_connection() as conn:
            m = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM users) AS users_cnt,
                    (SELECT COUNT(*) FROM users WHERE is_admin = 0) AS customer_cnt,
                    (SELECT COUNT(*) FROM users WHERE is_admin = 1 OR role = 'admin') AS admin_cnt,
                    (SELECT COUNT(*) FROM auth_sessions WHERE is_revoked = 0 AND expires_at > CURRENT_TIMESTAMP) AS active_auth_sessions,
                    (SELECT COUNT(*) FROM practice_sessions) AS sessions_cnt,
                    (SELECT COUNT(*) FROM guided_session_logs) AS guided_cnt,
                    (SELECT COUNT(*) FROM poses) AS poses_cnt,
                    (SELECT COUNT(*) FROM pose_rules) AS pose_rules_cnt,
                    (SELECT COUNT(*) FROM yoga_teacher_profiles WHERE verification_status = 'PENDING') AS pending_teachers,
                    (SELECT COUNT(*) FROM yoga_teacher_profiles WHERE verification_status = 'APPROVED') AS approved_teachers,
                    (SELECT COUNT(*) FROM yoga_teacher_profiles WHERE verification_status = 'CHANGES_REQUESTED') AS changes_req_teachers,
                    (SELECT COUNT(*) FROM yoga_teacher_profiles WHERE verification_status = 'REJECTED') AS rejected_teachers,
                    (SELECT COUNT(*) FROM subscriptions) AS subs_cnt,
                    (SELECT COUNT(*) FROM subscriptions WHERE UPPER(status) = 'ACTIVE' AND UPPER(plan) LIKE 'PRO%') AS active_pro_subs,
                    (SELECT COUNT(*) FROM payments) AS payments_cnt,
                    (SELECT COALESCE(SUM(amount), 0) FROM payments WHERE LOWER(status) = 'captured') AS total_rev_paise,
                    (SELECT COUNT(*) FROM ai_conversations) AS ai_convs_cnt,
                    (SELECT COUNT(*) FROM ai_conversation_messages) AS ai_msgs_cnt,
                    (SELECT COUNT(*) FROM api_usage_logs) AS api_usage_cnt,
                    (SELECT COUNT(*) FROM conversation_reports WHERE status = 'open') AS open_reports,
                    (SELECT COUNT(*) FROM audit_logs) AS audit_cnt,
                    (SELECT COUNT(*) FROM security_events) AS sec_total_cnt,
                    (SELECT COUNT(*) FROM security_events WHERE severity IN ('warning', 'critical')) AS sec_alerts,
                    (SELECT COALESCE(AVG(average_score), 0.0) FROM practice_sessions) AS avg_s;
                """
            ).fetchone()
            top_poses_rows = conn.execute(
                """
                SELECT p.id, p.name, COUNT(ps.id) AS sessions, COALESCE(AVG(ps.average_score), 0.0) AS avg_score
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                GROUP BY p.id, p.name
                ORDER BY sessions DESC, avg_score DESC
                LIMIT 5;
                """
            ).fetchall()
            attn_rows = conn.execute(
                """
                SELECT p.id, p.name, COUNT(ps.id) AS sessions, AVG(ps.average_score) AS avg_score
                FROM practice_sessions ps
                JOIN poses p ON ps.pose_id = p.id
                GROUP BY p.id, p.name
                HAVING COUNT(ps.id) > 0
                ORDER BY avg_score ASC
                LIMIT 5;
                """
            ).fetchall()
            recent_daily = conn.execute(
                """
                SELECT activity_date, SUM(sessions_count) AS sessions, COUNT(DISTINCT user_id) AS users
                FROM daily_activity
                GROUP BY activity_date
                ORDER BY activity_date DESC
                LIMIT 14;
                """
            ).fetchall()
        db_ms = round((_t.perf_counter() - t_q0) * 1000.0, 2)
        sessions_cnt = int(m["sessions_cnt"] or 0)
        total_rev_inr = round(float(m["total_rev_paise"] or 0) / 100.0, 2)
        return jsonify({
            "status": "success",
            "admin_user": _admin_identity(actor_id),
            "overview": {
                "total_users": int(m["users_cnt"] or 0),
                "customer_count": int(m["customer_cnt"] or 0),
                "admin_count": int(m["admin_cnt"] or 0),
                "active_auth_sessions": int(m["active_auth_sessions"] or 0),
                "total_sessions": sessions_cnt + int(m["guided_cnt"] or 0),
                "total_poses": int(m["poses_cnt"] or 0),
                "total_pose_rules": int(m["pose_rules_cnt"] or 0),
                "pending_teachers": int(m["pending_teachers"] or 0),
                "approved_teachers": int(m["approved_teachers"] or 0),
                "changes_requested_teachers": int(m["changes_req_teachers"] or 0),
                "rejected_teachers": int(m["rejected_teachers"] or 0),
                "subscriptions_count": int(m["subs_cnt"] or 0),
                "active_pro_subscriptions": int(m["active_pro_subs"] or 0),
                "payments_count": int(m["payments_cnt"] or 0),
                "total_revenue_inr": total_rev_inr,
                "ai_conversations_count": int(m["ai_convs_cnt"] or 0),
                "ai_messages_count": int(m["ai_msgs_cnt"] or 0),
                "api_usage_count": int(m["api_usage_cnt"] or 0),
                "open_reports": int(m["open_reports"] or 0),
                "audit_logs_count": int(m["audit_cnt"] or 0),
                "security_events_count": int(m["sec_total_cnt"] or 0),
                "security_alerts": int(m["sec_alerts"] or 0),
                "global_avg_accuracy": round(float(m["avg_s"]), 1) if sessions_cnt > 0 else None,
                "daily_activity": [dict(r) for r in reversed(recent_daily)],
            },
            "top_poses": [
                {"id": r["id"], "name": r["name"], "sessions": r["sessions"], "avg_score": round(float(r["avg_score"] or 0.0), 1)}
                for r in top_poses_rows
            ],
            "poses_attention": [
                {"id": r["id"], "name": r["name"], "sessions": r["sessions"], "avg_score": round(float(r["avg_score"] or 0.0), 1)}
                for r in attn_rows
            ],
            "db_health": {
                "ok": True,
                "healthy": True,
                "backend": getattr(db, "backend", "postgresql" if getattr(db, "pool", None) else "sqlite"),
                "latency_ms": db_ms,
                "target": "managed_postgres" if getattr(db, "backend", "") == "postgresql" else "local_sqlite",
            },
            "ai_provider": kiki_service.get_provider_status(),
            "server_telemetry": _measure_server_telemetry(),
        })

    @bp.route("/api/admin/users", methods=["GET"])
    def admin_list_users():
        db = db_getter()
        users = db.get_all_users()
        return jsonify({"status": "success", "users": users})

    @bp.route("/api/admin/subscriptions", methods=["GET"])
    def admin_list_subscriptions():
        db = db_getter()
        with db.get_connection() as conn:
            subs = conn.execute(
                """
                SELECT s.*, u.name AS user_name, u.email AS user_email
                FROM subscriptions s
                JOIN users u ON s.user_id = u.id
                ORDER BY s.id DESC
                LIMIT 100;
                """
            ).fetchall()
            pays = conn.execute(
                """
                SELECT p.*, u.name AS user_name, u.email AS user_email
                FROM payments p
                JOIN users u ON p.user_id = u.id
                ORDER BY p.id DESC
                LIMIT 100;
                """
            ).fetchall()
        return jsonify({
            "status": "success",
            "subscriptions": [dict(s) for s in subs],
            "payments": [dict(p) for p in pays],
        })

    @bp.route("/api/admin/subscriptions/<int:sub_id>/cancel", methods=["POST"])
    def admin_cancel_subscription(sub_id: int):
        _, actor_id = _check_admin()
        db = db_getter()
        with db.get_connection() as conn:
            cur = conn.execute(
                "UPDATE subscriptions SET status = 'CANCELLED', updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                (sub_id,),
            )
            if cur.rowcount == 0:
                return jsonify({"status": "error", "message": "Subscription not found."}), 404
        db.log_audit_action(actor_id, "admin", "cancel_subscription", "subscription", str(sub_id), {})
        return jsonify({"status": "success", "subscription_id": sub_id, "sub_status": "CANCELLED"})

    @bp.route("/api/admin/sessions", methods=["GET"])
    def admin_list_auth_sessions():
        db = db_getter()
        cur_sid = session.get("auth_session_id")
        with db.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.user_id, s.device_name, s.remember_me, s.is_revoked, s.expires_at, s.last_active_at, s.created_at,
                       u.name AS user_name, u.email AS user_email, u.role AS user_role
                FROM auth_sessions s
                JOIN users u ON s.user_id = u.id
                WHERE s.is_revoked = 0
                ORDER BY s.last_active_at DESC
                LIMIT 50;
                """
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_current"] = bool(cur_sid and d["id"] == cur_sid)
            out.append(d)
        return jsonify({"status": "success", "sessions": out})

    @bp.route("/api/admin/sessions/revoke-others", methods=["POST"])
    def admin_revoke_other_sessions():
        _, actor_id = _check_admin()
        db = db_getter()
        cur_sid = session.get("auth_session_id") or ""
        revoked = 0
        if actor_id:
            with db.get_connection() as conn:
                cur = conn.execute(
                    "UPDATE auth_sessions SET is_revoked = 1 WHERE user_id = ? AND id != ?;",
                    (int(actor_id), str(cur_sid)),
                )
                revoked = cur.rowcount
            db.log_audit_action(actor_id, "admin", "revoke_other_admin_sessions", "auth_session", str(actor_id), {"revoked_count": revoked})
        return jsonify({"status": "success", "revoked_count": revoked})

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
            if status_filter in ("PENDING", "APPROVED", "REJECTED", "SUSPENDED", "CHANGES_REQUESTED"):
                rows = conn.execute("SELECT * FROM yoga_teacher_profiles WHERE verification_status = ? ORDER BY created_at DESC;", (status_filter,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM yoga_teacher_profiles ORDER BY CASE verification_status WHEN 'PENDING' THEN 0 WHEN 'APPROVED' THEN 1 ELSE 2 END, created_at DESC;").fetchall()
            teachers = [db._hydrate_teacher_row(r, include_private_contact=True) for r in rows]
        return jsonify({"status": "success", "teachers": teachers})

    @bp.route("/api/admin/teachers/<int:profile_id>/verify", methods=["POST"])
    def admin_verify_teacher(profile_id: int):
        _, actor_id = _check_admin()
        data = request.get_json(silent=True) or {}
        decision = sanitize_text(data.get("status", ""), 25).upper()
        reason = sanitize_text(data.get("reason", ""), 400)
        if decision not in ("APPROVED", "REJECTED", "SUSPENDED", "PENDING", "CHANGES_REQUESTED"):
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
                       AVG(latency_ms) AS avg_latency_ms,
                       SUM(CASE WHEN status_code >= 400 THEN 1 ELSE 0 END) AS error_count
                FROM api_usage_logs
                GROUP BY endpoint, method
                ORDER BY calls DESC
                LIMIT 30;
                """
            ).fetchall()
            recent = conn.execute("SELECT * FROM api_usage_logs ORDER BY id DESC LIMIT 50;").fetchall()
        formatted_summary = [
            {
                "endpoint": r["endpoint"],
                "method": r["method"],
                "calls": int(r["calls"] or 0),
                "avg_latency_ms": round(float(r["avg_latency_ms"] or 0.0), 2),
                "error_count": int(r["error_count"] or 0),
            }
            for r in summary
        ]
        return jsonify({"status": "success", "summary": formatted_summary, "recent": [dict(r) for r in recent]})

    @bp.route("/api/admin/health", methods=["GET"])
    def admin_health():
        db = db_getter()
        return jsonify({
            "status": "success",
            "database": db.health_check(),
            "migrations": db.get_migrations(),
            "ai_provider": kiki_service.get_provider_status(),
            "server_telemetry": _measure_server_telemetry(),
        })

    return bp
