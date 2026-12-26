"""
Customer Performance Dashboard, Export, Goals & Adaptive Routines Blueprint.
"""

import csv
import io
import json
import logging
from typing import Any, Callable, Dict, List

from flask import Blueprint, Response, jsonify, request, session

from security.middleware import sanitize_text

logger = logging.getLogger(__name__)


def create_dashboard_blueprint(
    db_getter: Callable[[], Any],
    access_checker: Callable[[int], Any],
    session_planner: Any,
) -> Blueprint:
    bp = Blueprint("dashboard_bp", __name__)

    @bp.route("/api/dashboard/<int:user_id>", methods=["GET"])
    def get_dashboard(user_id: int):
        ok, err = access_checker(user_id)
        if not ok:
            return jsonify({"status": "error", "message": err}), 403
        db = db_getter()
        if not db.get_user_by_id(user_id):
            return jsonify({"status": "error", "message": "User not found."}), 404

        dash = db.get_customer_dashboard_data(user_id)
        unlock_info = session_planner.evaluate_program_unlock(user_id)
        return jsonify({
            "status": "success",
            "dashboard": dash,
            "unlock_info": unlock_info,
        })

    @bp.route("/api/dashboard/<int:user_id>/export", methods=["GET"])
    def export_records(user_id: int):
        ok, err = access_checker(user_id)
        if not ok:
            return jsonify({"status": "error", "message": err}), 403
        db = db_getter()
        if not db.get_user_by_id(user_id):
            return jsonify({"status": "error", "message": "User not found."}), 404

        fmt = request.args.get("format", "json").strip().lower()
        history = db.get_all_practice_history(user_id, limit=500)
        dash = db.get_customer_dashboard_data(user_id)

        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["Session ID", "Pose", "Category", "Difficulty", "Duration (s)", "Hold (s)", "Avg Score (%)", "Final Score (%)", "Date"])
            for row in history:
                writer.writerow([
                    row.get("id"),
                    row.get("pose_name"),
                    row.get("category"),
                    row.get("difficulty"),
                    row.get("duration"),
                    row.get("hold_duration"),
                    row.get("average_score"),
                    row.get("final_score"),
                    row.get("created_at"),
                ])
            return Response(
                buf.getvalue(),
                mimetype="text/csv",
                headers={"Content-Disposition": f"attachment; filename=ki_ai_records_user_{user_id}.csv"},
            )

        return Response(
            json.dumps({"user_id": user_id, "summary": dash["stats"], "history": history, "daily_activity": dash["daily_activity"]}, indent=2),
            mimetype="application/json",
            headers={"Content-Disposition": f"attachment; filename=ki_ai_records_user_{user_id}.json"},
        )

    @bp.route("/api/dashboard/<int:user_id>/records", methods=["DELETE"])
    def delete_records(user_id: int):
        ok, err = access_checker(user_id)
        if not ok:
            return jsonify({"status": "error", "message": err}), 403
        data = request.get_json(silent=True) or {}
        scope = sanitize_text(data.get("scope", "sessions"), 30)
        db = db_getter()
        deleted = db.delete_user_practice_records(user_id, scope=scope)
        db.log_audit_action(user_id, "customer", "delete_personal_records", "records", scope, details=deleted)
        return jsonify({"status": "success", "deleted": deleted})

    @bp.route("/api/goals/<int:user_id>", methods=["POST"])
    def create_goal(user_id: int):
        ok, err = access_checker(user_id)
        if not ok:
            return jsonify({"status": "error", "message": err}), 403
        data = request.get_json(silent=True) or {}
        title = sanitize_text(data.get("title", ""), 140)
        if not title:
            return jsonify({"status": "error", "message": "Goal title is required."}), 400
        db = db_getter()
        goal_id = db.create_personal_goal(
            user_id=user_id,
            title=title,
            goal_type=sanitize_text(data.get("goal_type", "consistency"), 40),
            target_value=float(data.get("target_value", 5.0) or 5.0),
            unit=sanitize_text(data.get("unit", "sessions"), 24),
            deadline=sanitize_text(data.get("deadline", ""), 20) or None,
        )
        return jsonify({"status": "success", "goal_id": goal_id}), 201

    @bp.route("/api/routines", methods=["GET", "POST"])
    def user_routines():
        uid = session.get("user_id") or (request.get_json(silent=True) or {}).get("user_id") or request.args.get("user_id") or 1
        try:
            uid = int(uid)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "error", "message": err}), 403

        db = db_getter()
        if request.method == "GET":
            return jsonify({"status": "success", "routines": db.get_user_yoga_routines(uid)})

        data = request.get_json(silent=True) or {}
        title = sanitize_text(data.get("title", "Custom Yoga Flow"), 140)
        exercises = data.get("exercises", [])
        if not isinstance(exercises, list) or not exercises:
            return jsonify({"status": "error", "message": "At least one exercise is required."}), 400

        rid = db.save_yoga_routine(
            user_id=uid,
            title=title,
            exercises=exercises,
            goal=sanitize_text(data.get("goal", "General Fitness"), 60),
            level=sanitize_text(data.get("level", "Beginner"), 40),
            focus_area=sanitize_text(data.get("focus_area", "Full Body"), 80),
            time_of_day=sanitize_text(data.get("time_of_day", "anytime"), 20),
            duration_minutes=max(5, min(90, int(data.get("duration_minutes", 20) or 20))),
            created_by_id=uid,
        )
        return jsonify({"status": "success", "routine_id": rid, "routines": db.get_user_yoga_routines(uid)}), 201

    return bp
