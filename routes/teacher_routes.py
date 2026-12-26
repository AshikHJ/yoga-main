"""
Yoga Teacher Marketplace, Teacher Dashboard, Private Messaging, Shared Reports & Appointments Blueprint.
Enforces strict participant & role-based authorization:
- Only ADMIN-APPROVED teachers appear in Find a Yoga Teacher.
- Contact info only shown if teacher explicitly consented.
- Private messages accessible strictly to conversation participants.
- Performance reports shared only upon explicit customer consent.
"""

import hashlib
import logging
import os
import secrets
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from flask import Blueprint, current_app, jsonify, request, send_file, session

from security.auth_service import send_security_email
from security.middleware import get_client_ip, hash_ip, sanitize_text, validate_image_upload

logger = logging.getLogger(__name__)


def create_teacher_blueprint(
    db_getter: Callable[[], Any],
    rate_limiter: Any,
) -> Blueprint:
    bp = Blueprint("teacher_bp", __name__)

    def _require_auth_uid() -> Optional[int]:
        uid = session.get("user_id")
        if uid is not None:
            try:
                return int(uid)
            except (ValueError, TypeError):
                return None
        return None

    # ==========================================
    # Public Teacher Marketplace ("Find a Yoga Teacher")
    # ==========================================

    @bp.route("/api/teachers", methods=["GET"])
    def list_approved_teachers():
        """Searches verified APPROVED yoga teachers only (never fake or unapproved)."""
        db = db_getter()
        teachers = db.search_approved_teachers(
            specialization=sanitize_text(request.args.get("specialization", ""), 80),
            language=sanitize_text(request.args.get("language", ""), 40),
            location=sanitize_text(request.args.get("location", ""), 80),
            min_experience=max(0, request.args.get("min_experience", default=0, type=int) or 0),
            mode=sanitize_text(request.args.get("mode", ""), 20),
            query=sanitize_text(request.args.get("q", ""), 100),
            page=max(1, request.args.get("page", default=1, type=int) or 1),
            per_page=min(50, max(1, request.args.get("per_page", default=20, type=int) or 20)),
        )
        return jsonify({"status": "success", "teachers": teachers, "count": len(teachers)})

    @bp.route("/api/teachers/<int:teacher_profile_id>", methods=["GET"])
    def get_teacher_detail(teacher_profile_id: int):
        db = db_getter()
        t = db.get_teacher_profile_by_id(teacher_profile_id, include_private=False)
        if not t or t.get("verification_status") != "APPROVED":
            return jsonify({"status": "error", "message": "Verified teacher profile not found."}), 404
        return jsonify({"status": "success", "teacher": t})

    @bp.route("/api/teachers/apply", methods=["POST"])
    def apply_as_teacher():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Please sign in first to submit a teacher application."}), 401

        data = request.get_json(silent=True) or {}
        full_name = sanitize_text(data.get("full_name", ""), 120)
        verified_email = sanitize_text(data.get("verified_email", ""), 150)
        specialization = sanitize_text(data.get("specialization", ""), 150)
        qualifications = sanitize_text(data.get("qualifications", ""), 500)
        certifications = sanitize_text(data.get("certifications", ""), 500)
        bio = sanitize_text(data.get("bio", ""), 1500)

        if not full_name or not verified_email or not specialization or not qualifications or not bio:
            return jsonify({
                "status": "error",
                "message": "Full name, verified email, specialization, qualifications, and biography are required.",
            }), 400

        db = db_getter()
        user = db.get_user_by_id(uid)
        if not user:
            return jsonify({"status": "error", "message": "User account not found."}), 404

        profile = db.upsert_teacher_application(uid, {
            "full_name": full_name,
            "photo_url": sanitize_text(data.get("photo_url", ""), 300),
            "verified_email": verified_email,
            "phone": sanitize_text(data.get("phone", ""), 40),
            "contact_public_consent": bool(data.get("contact_public_consent", False)),
            "location": sanitize_text(data.get("location", ""), 120),
            "languages": data.get("languages", ["English"]),
            "specialization": specialization,
            "years_experience": int(data.get("years_experience", 0) or 0),
            "qualifications": qualifications,
            "certifications": certifications,
            "bio": bio,
            "online_available": bool(data.get("online_available", True)),
            "offline_available": bool(data.get("offline_available", False)),
            "consultation_available": bool(data.get("consultation_available", True)),
            "consultation_price": sanitize_text(data.get("consultation_price", "Free / Discuss directly"), 80),
            "preserve_approval": bool(data.get("preserve_approval", False)),
        })
        db.log_audit_action(uid, user.get("role", "customer"), "teacher_application_submitted", "teacher_profile", str(profile.get("id", "")))
        return jsonify({
            "status": "success",
            "message": "Application submitted! An administrator will verify your qualifications before your profile goes live.",
            "profile": profile,
        }), 201

    @bp.route("/api/teachers/me", methods=["GET"])
    @bp.route("/api/teachers/my-application", methods=["GET"])
    def get_my_teacher_application():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        profile = db.get_teacher_profile_by_user(uid)
        return jsonify({"status": "success", "profile": profile})

    @bp.route("/api/teachers/certification", methods=["POST"])
    def upload_private_certification():
        """Uploads teacher certification into private non-static storage accessible only to owner or Admin."""
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        prof = db.get_teacher_profile_by_user(uid)
        if not prof:
            return jsonify({"status": "error", "message": "Submit a teacher application before uploading certification files."}), 404

        file_storage = request.files.get("file") or request.files.get("certification")
        if not file_storage or not getattr(file_storage, "filename", ""):
            return jsonify({"status": "error", "message": "Certification file required."}), 400

        ext = Path(os.path.basename(file_storage.filename)).suffix.lower()
        private_dir = Path("private_uploads") / "certifications"
        private_dir.mkdir(parents=True, exist_ok=True)

        if ext == ".pdf":
            raw = file_storage.read(5 * 1024 * 1024 + 1)
            if not raw.startswith(b"%PDF-") or len(raw) > 5 * 1024 * 1024:
                return jsonify({"status": "error", "message": "Invalid or oversized PDF certification (max 5MB)."}), 400
            fname = f"cert_{uid}_{secrets.token_hex(8)}.pdf"
            dest = (private_dir / fname).resolve()
            if private_dir.resolve() not in dest.parents:
                return jsonify({"status": "error", "message": "Invalid path."}), 400
            dest.write_bytes(raw)
            db.set_teacher_certification_path(uid, str(dest))
            return jsonify({"status": "success", "stored_privately": True, "filename": fname}), 201

        ok, name_or_err, _ = validate_image_upload(file_storage, private_dir)
        if not ok:
            return jsonify({"status": "error", "message": name_or_err}), 400
        dest = (private_dir / name_or_err).resolve()
        db.set_teacher_certification_path(uid, str(dest))
        return jsonify({"status": "success", "stored_privately": True, "filename": name_or_err}), 201

    @bp.route("/api/teachers/<int:teacher_profile_id>/certification", methods=["GET"])
    def view_private_certification(teacher_profile_id: int):
        """Strictly restricts certification document download to owning teacher or authenticated admin."""
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        prof = db.get_teacher_profile_by_id(teacher_profile_id, include_private=True)
        if not prof:
            return jsonify({"status": "error", "message": "Teacher profile not found."}), 404
        is_admin = bool(session.get("is_admin") or (db.get_user_by_id(uid) or {}).get("is_admin"))
        if int(prof["user_id"]) != uid and not is_admin:
            return jsonify({"status": "error", "message": "Forbidden: certification documents are private."}), 403
        cert_path = prof.get("private_cert_path")
        if not cert_path or not Path(cert_path).is_file():
            return jsonify({"status": "error", "message": "No certification document uploaded."}), 404
        return send_file(str(Path(cert_path).resolve()), as_attachment=True)

    @bp.route("/api/teachers/verify-contact", methods=["POST"])
    def verify_teacher_contact_route():
        """Issues or confirms verification tokens for teacher email or phone."""
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        prof = db.get_teacher_profile_by_user(uid)
        if not prof:
            return jsonify({"status": "error", "message": "Teacher profile not found."}), 404

        data = request.get_json(silent=True) or {}
        kind = sanitize_text(data.get("kind", "email"), 12).lower()
        if kind not in ("email", "phone"):
            return jsonify({"status": "error", "message": "kind must be 'email' or 'phone'."}), 400
        tok_type = f"teacher_{kind}_verify"
        token = str(data.get("token", "")).strip()
        if token:
            t_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            matched_uid = db.consume_auth_token(t_hash, tok_type)
            if not matched_uid or int(matched_uid) != uid:
                return jsonify({"status": "error", "message": "Invalid or expired verification code."}), 400
            db.verify_teacher_contact(uid, kind, True)
            return jsonify({"status": "success", "verified": True, "kind": kind})

        raw_code = f"{secrets.randbelow(900000) + 100000}"
        db.create_auth_token(uid, hashlib.sha256(raw_code.encode("utf-8")).hexdigest(), tok_type, ttl_minutes=30)
        delivered = False
        if kind == "email" and prof.get("verified_email"):
            delivered, _ = send_security_email(prof["verified_email"], "KI.AI Teacher Email Verification", f"Verification code: {raw_code}")
        payload: Dict[str, Any] = {"status": "success", "kind": kind, "delivered": delivered, "message": "Verification code issued."}
        if current_app.config.get("TESTING", False):
            payload["dev_verification_code"] = raw_code
        return jsonify(payload)

    @bp.route("/api/teachers/<int:teacher_profile_id>/reviews", methods=["GET", "POST"])
    def teacher_reviews_route(teacher_profile_id: int):
        """Lists or posts customer reviews strictly verified against prior customer-teacher interactions."""
        db = db_getter()
        if request.method == "GET":
            return jsonify({"status": "success", **db.list_teacher_reviews(teacher_profile_id)})

        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Sign in to review a teacher."}), 401
        data = request.get_json(silent=True) or {}
        try:
            rating = int(data.get("rating", 0))
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Numeric rating (1-5) required."}), 400
        review_text = sanitize_text(data.get("review_text", ""), 800)
        ok, msg = db.create_teacher_review(teacher_profile_id, uid, rating, review_text)
        if not ok:
            return jsonify({"status": "error", "message": msg}), 403
        return jsonify({"status": "success", "message": msg, **db.list_teacher_reviews(teacher_profile_id)}), 201

    # ==========================================
    # Approved Teacher Dashboard
    # ==========================================

    @bp.route("/api/teacher/dashboard", methods=["GET"])
    def teacher_dashboard():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        profile = db.get_teacher_profile_by_user(uid)
        if not profile or profile.get("verification_status") != "APPROVED":
            return jsonify({"status": "error", "message": "Approved teacher account required."}), 403

        full_profile = db.get_teacher_profile_by_id(profile["id"], include_private=True)
        conversations = db.list_user_dm_conversations(uid)
        appointments = db.list_appointments(uid, as_teacher=True)
        shared_reports = db.get_shared_reports_for_teacher(uid)
        notifications = db.list_notifications(uid, limit=20)
        return jsonify({
            "status": "success",
            "profile": full_profile,
            "conversations": conversations,
            "appointments": appointments,
            "shared_reports": shared_reports,
            "notifications": notifications,
        })

    @bp.route("/api/teacher/availability", methods=["POST"])
    def update_teacher_availability():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        profile = db.get_teacher_profile_by_user(uid)
        if not profile or profile.get("verification_status") != "APPROVED":
            return jsonify({"status": "error", "message": "Approved teacher profile required."}), 403
        data = request.get_json(silent=True) or {}
        slots = data.get("slots", [])
        if not isinstance(slots, list):
            return jsonify({"status": "error", "message": "Slots must be a list."}), 400
        saved = db.set_teacher_availability(profile["id"], slots)
        return jsonify({"status": "success", "availability": saved})

    @bp.route("/api/teacher/routines", methods=["POST"])
    def teacher_create_client_routine():
        """Allows an approved teacher to assign a personalized routine ONLY to an active client."""
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        profile = db.get_teacher_profile_by_user(uid)
        if not profile or profile.get("verification_status") != "APPROVED":
            return jsonify({"status": "error", "message": "Approved teacher account required."}), 403

        data = request.get_json(silent=True) or {}
        try:
            customer_id = int(data.get("customer_id", 0))
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Valid customer_id required."}), 400

        # Verify teacher actually has a conversation or appointment with this customer
        convs = db.list_user_dm_conversations(uid)
        appts = db.list_appointments(uid, as_teacher=True)
        has_relationship = any(int(c["customer_id"]) == customer_id for c in convs) or any(int(a["customer_id"]) == customer_id for a in appts)
        if not has_relationship:
            return jsonify({"status": "error", "message": "You can only create routines for customers who contacted or booked you."}), 403

        exercises = data.get("exercises", [])
        if not isinstance(exercises, list) or not exercises:
            return jsonify({"status": "error", "message": "Routine must contain at least one pose."}), 400

        title = sanitize_text(data.get("title", "Teacher Personalized Plan"), 140)
        rid = db.save_yoga_routine(
            user_id=customer_id,
            created_by_id=uid,
            title=title,
            exercises=exercises,
            goal=sanitize_text(data.get("goal", "General Fitness"), 60),
            level=sanitize_text(data.get("level", "Beginner"), 40),
            focus_area=sanitize_text(data.get("focus_area", "Teacher Guided"), 80),
            duration_minutes=int(data.get("duration_minutes", 20) or 20),
        )
        db.create_notification(customer_id, "teacher_routine", "New Teacher Yoga Plan", f"{profile['full_name']} created '{title}' for you.", "programs")
        return jsonify({"status": "success", "routine_id": rid}), 201

    # ==========================================
    # Customer-to-Teacher Direct Messaging
    # ==========================================

    @bp.route("/api/messages/conversations", methods=["GET", "POST"])
    def dm_conversations():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()

        if request.method == "GET":
            q = sanitize_text(request.args.get("q", ""), 80)
            return jsonify({"status": "success", "conversations": db.list_user_dm_conversations(uid, search=q)})

        data = request.get_json(silent=True) or {}
        try:
            teacher_profile_id = int(data.get("teacher_profile_id", 0))
            teacher_user_id = int(data.get("teacher_user_id", 0))
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid teacher identifier."}), 400

        teacher_prof = None
        if teacher_profile_id:
            teacher_prof = db.get_teacher_profile_by_id(teacher_profile_id)
        elif teacher_user_id:
            teacher_prof = db.get_teacher_profile_by_user(teacher_user_id)

        if not teacher_prof or teacher_prof.get("verification_status") != "APPROVED":
            return jsonify({"status": "error", "message": "Can only start conversations with verified approved teachers."}), 404

        if int(teacher_prof["user_id"]) == uid:
            return jsonify({"status": "error", "message": "Cannot message yourself."}), 400

        conv = db.get_or_create_dm_conversation(uid, int(teacher_prof["user_id"]))
        return jsonify({"status": "success", "conversation": conv})

    @bp.route("/api/messages/<int:conv_id>", methods=["GET", "POST"])
    def dm_messages_route(conv_id: int):
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()

        conv = db.get_dm_conversation_for_participant(conv_id, uid)
        if not conv:
            return jsonify({"status": "error", "message": "Unauthorized or conversation not found."}), 403

        if request.method == "GET":
            mark_read = request.args.get("mark_read", "1") != "0"
            page = max(1, request.args.get("page", default=1, type=int) or 1)
            per_page = min(100, max(1, request.args.get("per_page", default=50, type=int) or 50))
            offset = (page - 1) * per_page
            msgs = db.get_dm_messages(conv_id, uid, mark_read=mark_read, limit=per_page, offset=offset)
            other_uid = int(conv["teacher_id"]) if int(conv["customer_id"]) == uid else int(conv["customer_id"])
            db.update_user_presence(uid)
            other_presence = db.get_user_presence(other_uid)
            return jsonify({
                "status": "success",
                "conversation": conv,
                "messages": msgs,
                "page": page,
                "per_page": per_page,
                "other_presence": other_presence,
            })

        ip_h = hash_ip(get_client_ip(request))
        rate_ok, retry = rate_limiter.check(f"dm:{uid}:{ip_h}", max_requests=40, window_seconds=60)
        if not rate_ok:
            return jsonify({"status": "error", "message": f"Messaging rate limit reached. Retry in {retry}s."}), 429

        if conv["status"] != "active":
            return jsonify({"status": "error", "message": f"Conversation is currently blocked ({conv['status']})."}), 403

        data = request.get_json(silent=True) or {}
        body = sanitize_text(data.get("body", ""), 2000)
        att_url = sanitize_text(data.get("attachment_url", ""), 300)
        att_name = sanitize_text(data.get("attachment_name", ""), 120)
        shared_report_id = data.get("shared_report_id")

        if not body and not att_url and not shared_report_id:
            return jsonify({"status": "error", "message": "Message text or attachment required."}), 400

        msg = db.send_dm_message(
            conversation_id=conv_id,
            sender_id=uid,
            body=body or "[Attachment]",
            attachment_url=att_url,
            attachment_name=att_name,
            shared_report_id=int(shared_report_id) if shared_report_id else None,
        )
        return jsonify({"status": "success", "message": msg}), 201

    @bp.route("/api/messages/<int:conv_id>/typing", methods=["POST"])
    def dm_typing(conv_id: int):
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        conv = db.get_dm_conversation_for_participant(conv_id, uid)
        if not conv:
            return jsonify({"status": "error", "message": "Unauthorized."}), 403
        is_customer = int(conv["customer_id"]) == uid
        with db.get_connection() as conn:
            if is_customer:
                conn.execute("UPDATE customer_teacher_conversations SET customer_typing_at = CURRENT_TIMESTAMP WHERE id = ?;", (conv_id,))
            else:
                conn.execute("UPDATE customer_teacher_conversations SET teacher_typing_at = CURRENT_TIMESTAMP WHERE id = ?;", (conv_id,))
        return jsonify({"status": "success"})

    @bp.route("/api/messages/<int:conv_id>/block", methods=["POST"])
    def dm_block(conv_id: int):
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        conv = db.get_dm_conversation_for_participant(conv_id, uid)
        if not conv:
            return jsonify({"status": "error", "message": "Unauthorized."}), 403
        data = request.get_json(silent=True) or {}
        unblock = bool(data.get("unblock", False))
        new_status = "active" if unblock else ("blocked_by_customer" if int(conv["customer_id"]) == uid else "blocked_by_teacher")
        with db.get_connection() as conn:
            conn.execute("UPDATE customer_teacher_conversations SET status = ? WHERE id = ?;", (new_status, conv_id))
        return jsonify({"status": "success", "conversation_status": new_status})

    @bp.route("/api/messages/<int:conv_id>/report", methods=["POST"])
    def dm_report(conv_id: int):
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        conv = db.get_dm_conversation_for_participant(conv_id, uid)
        if not conv:
            return jsonify({"status": "error", "message": "Unauthorized."}), 403
        data = request.get_json(silent=True) or {}
        reason = sanitize_text(data.get("reason", ""), 500)
        if not reason:
            return jsonify({"status": "error", "message": "Please specify a reason for this report."}), 400
        other_uid = int(conv["teacher_id"]) if int(conv["customer_id"]) == uid else int(conv["customer_id"])
        with db.get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO conversation_reports (conversation_id, reporter_id, reported_user_id, reason, status)
                VALUES (?, ?, ?, ?, 'open');
                """,
                (conv_id, uid, other_uid, reason),
            )
            rep_id = cur.lastrowid or 0
        db.log_security_event("conversation_reported", severity="warning", user_id=uid, endpoint=f"/api/messages/{conv_id}/report", details={"report_id": rep_id})
        return jsonify({"status": "success", "report_id": rep_id, "message": "Conversation reported for safety review."}), 201

    @bp.route("/api/reports/share", methods=["POST"])
    def share_performance_report():
        """Customer voluntarily shares selected yoga stats with a verified teacher."""
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        try:
            teacher_uid = int(data.get("teacher_user_id", 0))
            conv_id = int(data.get("conversation_id", 0))
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Valid teacher_user_id required."}), 400

        if not data.get("consent"):
            return jsonify({"status": "error", "message": "Explicit consent is required to share performance reports."}), 400

        db = db_getter()
        dash = db.get_customer_dashboard_data(uid)
        include_mistakes = bool(data.get("include_mistakes", True))
        report_payload = {
            "summary": dash["stats"],
            "pose_breakdown": dash["pose_breakdown"][:10],
            "frequent_mistakes": dash["frequent_mistakes"][:5] if include_mistakes else [],
        }
        title = sanitize_text(data.get("title", "My KI.AI Practice Report"), 140)
        rep_id = db.share_performance_report(uid, teacher_uid, title, report_payload)

        if conv_id:
            db.send_dm_message(conv_id, uid, f"Shared performance report: {title}", shared_report_id=rep_id)
        return jsonify({"status": "success", "shared_report_id": rep_id}), 201

    # ==========================================
    # Appointments & Notifications & Safe Upload
    # ==========================================

    @bp.route("/api/appointments", methods=["GET", "POST"])
    def appointments_route():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        if request.method == "GET":
            as_teacher = request.args.get("role") == "teacher"
            return jsonify({"status": "success", "appointments": db.list_appointments(uid, as_teacher=as_teacher)})

        data = request.get_json(silent=True) or {}
        try:
            teacher_prof_id = int(data.get("teacher_profile_id", 0))
            teacher_uid = int(data.get("teacher_user_id", 0))
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Valid teacher ID required."}), 400

        prof = db.get_teacher_profile_by_id(teacher_prof_id) if teacher_prof_id else db.get_teacher_profile_by_user(teacher_uid)
        if not prof or prof.get("verification_status") != "APPROVED":
            return jsonify({"status": "error", "message": "Appointments require an approved teacher."}), 404

        scheduled_at = sanitize_text(data.get("scheduled_at", ""), 40)
        if not scheduled_at:
            return jsonify({"status": "error", "message": "Preferred date/time is required."}), 400

        appt_id = db.create_appointment(
            customer_id=uid,
            teacher_user_id=int(prof["user_id"]),
            scheduled_at=scheduled_at,
            duration_minutes=max(15, min(120, int(data.get("duration_minutes", 30) or 30))),
            mode=sanitize_text(data.get("mode", "online"), 16),
            notes=sanitize_text(data.get("notes", ""), 500),
        )
        return jsonify({"status": "success", "appointment_id": appt_id}), 201

    @bp.route("/api/appointments/<int:appt_id>/status", methods=["POST"])
    def update_appointment_status(appt_id: int):
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        status = sanitize_text(data.get("status", ""), 20).lower()
        db = db_getter()
        ok = db.update_appointment_status(appt_id, uid, status)
        if not ok:
            return jsonify({"status": "error", "message": "Appointment not found or invalid status."}), 404
        return jsonify({"status": "success", "status_updated": status})

    @bp.route("/api/notifications", methods=["GET"])
    def get_notifications():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "success", "notifications": [], "unread_count": 0})
        db = db_getter()
        items = db.list_notifications(uid)
        unread = sum(1 for n in items if not n.get("is_read"))
        return jsonify({"status": "success", "notifications": items, "unread_count": unread})

    @bp.route("/api/notifications/read", methods=["POST"])
    def mark_notifications_read():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        count = db.mark_notifications_read(uid)
        return jsonify({"status": "success", "marked_read": count})

    @bp.route("/api/uploads/image", methods=["POST"])
    def upload_safe_image():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        ip_h = hash_ip(get_client_ip(request))
        rate_ok, retry = rate_limiter.check(f"upload:{uid}:{ip_h}", max_requests=10, window_seconds=300)
        if not rate_ok:
            return jsonify({"status": "error", "message": f"Upload rate limit reached. Retry in {retry}s."}), 429

        file_storage = request.files.get("file")
        upload_dir = Path(current_app.static_folder) / "uploads"
        ok, msg_or_name, url = validate_image_upload(file_storage, upload_dir)
        if not ok:
            db_getter().log_security_event("malicious_or_invalid_upload", severity="warning", user_id=uid, ip_hash=ip_h, endpoint="/api/uploads/image", details={"reason": msg_or_name})
            return jsonify({"status": "error", "message": msg_or_name}), 400
        return jsonify({"status": "success", "filename": msg_or_name, "url": url}), 201

    @bp.route("/api/presence", methods=["POST"])
    def update_presence_route():
        uid = _require_auth_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        show_online = data.get("show_online_presence")
        db = db_getter()
        db.update_user_presence(uid, show_online=bool(show_online) if show_online is not None else None)
        return jsonify({"status": "success", "presence": db.get_user_presence(uid)})

    return bp
