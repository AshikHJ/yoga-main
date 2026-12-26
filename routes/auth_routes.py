"""
Instagram-Quality Authentication, Device Session Management, 2FA, & Profile Blueprint.
Routes:
  - GET  /api/auth/csrf
  - POST /api/auth/forgot-password
  - POST /api/auth/reset-password
  - POST /api/auth/verify-email
  - POST /api/auth/resend-verification
  - GET  /api/auth/sessions
  - POST /api/auth/sessions/<session_id>/revoke
  - POST /api/auth/logout-all
  - GET  /api/auth/accounts
  - POST /api/auth/switch-account
  - POST /api/auth/2fa/setup
  - POST /api/auth/2fa/enable
  - POST /api/auth/2fa/disable
  - GET/POST /api/profile
  - POST /api/consent
  - DELETE /api/auth/account
"""

import hashlib
import json
import logging
import secrets
import time
from typing import Any, Callable, Dict, Optional

from flask import Blueprint, current_app, jsonify, request, session

from config import settings
from security.auth_service import (
    generate_backup_codes,
    generate_totp_secret,
    get_totp_uri,
    parse_device_name,
    send_security_email,
    verify_totp_code,
)
from security.middleware import (
    ensure_csrf_token,
    get_client_ip,
    hash_ip,
    sanitize_text,
)

logger = logging.getLogger(__name__)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_auth_blueprint(db_getter: Callable[[], Any], rate_limiter: Any) -> Blueprint:
    bp = Blueprint("auth_bp", __name__)

    def _current_uid() -> Optional[int]:
        uid = session.get("user_id")
        if uid is not None:
            try:
                return int(uid)
            except (ValueError, TypeError):
                return None
        return None

    @bp.route("/api/auth/csrf", methods=["GET"])
    def get_csrf():
        """Issues cryptographic CSRF token bound to server session."""
        token = ensure_csrf_token()
        return jsonify({"status": "success", "csrf_token": token})

    @bp.route("/api/auth/resend-verification", methods=["POST"])
    def resend_verification():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401

        db = db_getter()
        user = db.get_user_by_id(uid)
        if not user:
            return jsonify({"status": "error", "message": "User not found."}), 404

        ip_h = hash_ip(get_client_ip(request))
        ok_rate, retry = rate_limiter.check(f"verify:{uid}:{ip_h}", max_requests=5, window_seconds=300)
        if not ok_rate:
            return jsonify({"status": "error", "message": f"Too many requests. Retry in {retry}s."}), 429

        raw_token = secrets.token_urlsafe(32)
        db.create_auth_token(uid, _hash_token(raw_token), "email_verify", ttl_minutes=60)
        sent, mail_status = send_security_email(
            user["email"],
            "Verify your KI.AI account",
            f"Use this verification token inside KI.AI: {raw_token}\nExpires in 60 minutes.",
        )

        payload: Dict[str, Any] = {
            "status": "success",
            "message": "Verification email sent." if sent else "Verification token created (configure SMTP for automated email delivery).",
            "email_delivery": "sent" if sent else mail_status,
        }
        if not settings.IS_PRODUCTION:
            payload["dev_verification_token"] = raw_token
        return jsonify(payload)

    @bp.route("/api/auth/verify-email", methods=["POST"])
    def verify_email():
        data = request.get_json(silent=True) or {}
        raw_token = str(data.get("token", "")).strip()
        if not raw_token:
            return jsonify({"status": "error", "message": "Verification token is required."}), 400

        db = db_getter()
        uid = db.consume_auth_token(_hash_token(raw_token), "email_verify")
        if not uid:
            return jsonify({"status": "error", "message": "Invalid or expired verification token."}), 400

        db.set_user_email_verified(uid, True)
        db.log_security_event("email_verified", severity="info", user_id=uid, ip_hash=hash_ip(get_client_ip(request)), endpoint="/api/auth/verify-email")
        return jsonify({"status": "success", "message": "Email verified successfully."})

    @bp.route("/api/auth/forgot-password", methods=["POST"])
    def forgot_password():
        data = request.get_json(silent=True) or {}
        email = sanitize_text(data.get("email", ""), 160).lower()
        ip_h = hash_ip(get_client_ip(request))

        ok_rate, retry = rate_limiter.check(f"forgot:{ip_h}", max_requests=5, window_seconds=300)
        if not ok_rate:
            return jsonify({"status": "error", "message": f"Too many reset attempts. Retry in {retry}s."}), 429

        if not email or "@" not in email:
            return jsonify({"status": "error", "message": "A valid email address is required."}), 400

        db = db_getter()
        user = db.get_user_by_email(email)
        dev_tok: Optional[str] = None
        delivery_status = "accepted"

        if user:
            raw_token = secrets.token_urlsafe(32)
            db.create_auth_token(user["id"], _hash_token(raw_token), "password_reset", ttl_minutes=30)
            sent, mail_status = send_security_email(
                user["email"],
                "KI.AI Password Reset",
                f"Your KI.AI password reset token: {raw_token}\nThis token expires in 30 minutes.",
            )
            delivery_status = "sent" if sent else mail_status
            db.log_security_event("password_reset_requested", severity="info", user_id=user["id"], ip_hash=ip_h, endpoint="/api/auth/forgot-password")
            if not settings.IS_PRODUCTION:
                dev_tok = raw_token

        resp: Dict[str, Any] = {
            "status": "success",
            "message": "If an account exists for that email, reset instructions have been issued.",
            "email_delivery": delivery_status,
        }
        if dev_tok and not settings.IS_PRODUCTION:
            resp["dev_reset_token"] = dev_tok
        return jsonify(resp)

    @bp.route("/api/auth/reset-password", methods=["POST"])
    def reset_password():
        data = request.get_json(silent=True) or {}
        raw_token = str(data.get("token", "")).strip()
        new_password = str(data.get("new_password", "")).strip()

        if not raw_token or len(new_password) < 8:
            return jsonify({"status": "error", "message": "Valid token and password (min 8 characters) are required."}), 400

        db = db_getter()
        uid = db.consume_auth_token(_hash_token(raw_token), "password_reset")
        if not uid:
            return jsonify({"status": "error", "message": "Invalid or expired password reset token."}), 400

        db.update_user_password(uid, new_password)
        db.revoke_all_user_sessions(uid)
        db.log_security_event("password_reset_completed", severity="warning", user_id=uid, ip_hash=hash_ip(get_client_ip(request)), endpoint="/api/auth/reset-password")
        db.create_notification(uid, "security", "Password Changed", "Your KI.AI password was reset and all active sessions were signed out.", "profile")
        return jsonify({"status": "success", "message": "Password reset successfully. Please sign in with your new password."})

    @bp.route("/api/auth/sessions", methods=["GET"])
    def list_sessions():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        sessions = db.list_user_auth_sessions(uid)
        current_sid = session.get("auth_session_id", "")
        for s in sessions:
            s["is_current"] = (s["id"] == current_sid)
        return jsonify({"status": "success", "sessions": sessions})

    @bp.route("/api/auth/sessions/<session_id>/revoke", methods=["POST"])
    def revoke_device_session(session_id: str):
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        ok = db.revoke_auth_session(session_id, user_id=uid)
        if not ok:
            return jsonify({"status": "error", "message": "Device session not found."}), 404
        if session.get("auth_session_id") == session_id:
            session.clear()
        db.log_security_event("session_revoked", severity="info", user_id=uid, endpoint="/api/auth/sessions/revoke")
        return jsonify({"status": "success", "message": "Device session signed out."})

    @bp.route("/api/auth/logout-all", methods=["POST"])
    def logout_all_devices():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        count = db.revoke_all_user_sessions(uid)
        db.log_security_event("logout_all_devices", severity="info", user_id=uid, endpoint="/api/auth/logout-all", details={"revoked_count": count})
        session.clear()
        return jsonify({"status": "success", "revoked_count": count, "message": "Signed out from all devices."})

    @bp.route("/api/auth/accounts", methods=["GET"])
    def list_switched_accounts():
        """Lists accounts already authenticated in this browser's server-side vault (no passwords exposed)."""
        vault = session.get("account_vault", {}) or {}
        if not isinstance(vault, dict):
            return jsonify({"status": "success", "accounts": []})
        db = db_getter()
        current_uid = _current_uid()
        accounts = []
        for uid_str, auth_sid in list(vault.items()):
            try:
                u_id = int(uid_str)
            except (ValueError, TypeError):
                continue
            sess_row = db.get_auth_session(auth_sid)
            if not sess_row or int(sess_row["user_id"]) != u_id:
                continue
            u = db.get_user_by_id(u_id)
            if u:
                accounts.append({
                    "id": u["id"],
                    "name": u["name"],
                    "email": u["email"],
                    "role": u.get("role", "customer"),
                    "avatar_url": u.get("avatar_url"),
                    "is_current": u["id"] == current_uid,
                })
        return jsonify({"status": "success", "accounts": accounts})

    @bp.route("/api/auth/switch-account", methods=["POST"])
    def switch_account():
        """Switches active session between previously signed-in accounts in server-side vault."""
        data = request.get_json(silent=True) or {}
        try:
            target_uid = int(data.get("user_id", 0))
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid target account ID."}), 400

        vault = session.get("account_vault", {}) or {}
        auth_sid = vault.get(str(target_uid)) if isinstance(vault, dict) else None
        if not auth_sid:
            return jsonify({"status": "error", "message": "Target account is not signed in on this browser. Please sign in first."}), 403

        db = db_getter()
        sess_row = db.get_auth_session(auth_sid)
        if not sess_row or int(sess_row["user_id"]) != target_uid:
            return jsonify({"status": "error", "message": "Saved session expired for target account. Please sign in again."}), 401

        user = db.get_user_by_id(target_uid)
        if not user or user.get("is_suspended"):
            return jsonify({"status": "error", "message": "Target account unavailable or suspended."}), 403

        session["user_id"] = user["id"]
        session["user_email"] = user["email"]
        session["is_admin"] = bool(user.get("is_admin", 0))
        session["role"] = user.get("role") or ("admin" if session["is_admin"] else "customer")
        session["auth_session_id"] = auth_sid
        session["csrf_token"] = secrets.token_urlsafe(32)
        session.permanent = bool(sess_row.get("remember_me"))
        db.touch_auth_session(auth_sid)
        return jsonify({"status": "success", "user": user, "csrf_token": session["csrf_token"], "message": f"Switched to {user['name']}"})

    @bp.route("/api/auth/reauthenticate", methods=["POST"])
    def reauthenticate_route():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        pw = str(data.get("password", "")).strip()
        db = db_getter()
        user = db.get_user_by_id(uid)
        if not user or not pw:
            return jsonify({"status": "error", "message": "Current password is required."}), 400
        ok_pw, _, _ = db.authenticate_user(user["email"], pw)
        if not ok_pw:
            return jsonify({"status": "error", "message": "Incorrect password."}), 401
        session["last_reauth_at"] = int(time.time())
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify({"status": "success", "reauthenticated": True, "csrf_token": session["csrf_token"]})

    @bp.route("/api/auth/2fa/setup", methods=["POST"])
    def setup_2fa():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        user = db.get_user_by_id(uid)
        if not user:
            return jsonify({"status": "error", "message": "User not found."}), 404

        secret = generate_totp_secret()
        plain_codes, hashed_codes = generate_backup_codes(6)
        session["pending_totp_secret"] = secret
        session["pending_totp_backup_hashes"] = hashed_codes

        return jsonify({
            "status": "success",
            "secret": secret,
            "otpauth_uri": get_totp_uri(user["email"], secret),
            "backup_codes": plain_codes,
        })

    @bp.route("/api/auth/2fa/enable", methods=["POST"])
    def enable_2fa():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        code = str(data.get("code", "")).strip()
        pending_secret = session.get("pending_totp_secret")
        pending_backups = session.get("pending_totp_backup_hashes", [])
        if not pending_secret:
            return jsonify({"status": "error", "message": "Start 2FA setup before verifying code."}), 400
        if not verify_totp_code(pending_secret, code):
            return jsonify({"status": "error", "message": "Invalid 6-digit authenticator code."}), 400

        db = db_getter()
        db.configure_user_totp(uid, pending_secret, True, pending_backups)
        session.pop("pending_totp_secret", None)
        session.pop("pending_totp_backup_hashes", None)
        db.log_security_event("2fa_enabled", severity="info", user_id=uid, ip_hash=hash_ip(get_client_ip(request)), endpoint="/api/auth/2fa/enable")
        db.create_notification(uid, "security", "Two-Factor Auth Enabled", "TOTP two-factor authentication is now active on your account.", "profile")
        return jsonify({"status": "success", "totp_enabled": True, "message": "Two-factor authentication enabled."})

    @bp.route("/api/auth/2fa/disable", methods=["POST"])
    def disable_2fa():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        code = str(data.get("code", "")).strip()
        password = str(data.get("password", "")).strip()

        db = db_getter()
        sec = db.get_user_security_details(uid)
        if not sec:
            return jsonify({"status": "error", "message": "User not found."}), 404

        verified = False
        if sec.get("totp_enabled") and sec.get("totp_secret") and code:
            verified = verify_totp_code(sec["totp_secret"], code)
        elif password:
            ok_pw, _, _ = db.authenticate_user(sec["email"], password)
            verified = ok_pw

        if not verified:
            return jsonify({"status": "error", "message": "Provide a valid 2FA code or your current password to disable 2FA."}), 400

        db.configure_user_totp(uid, None, False, [])
        db.log_security_event("2fa_disabled", severity="warning", user_id=uid, ip_hash=hash_ip(get_client_ip(request)), endpoint="/api/auth/2fa/disable")
        return jsonify({"status": "success", "totp_enabled": False, "message": "Two-factor authentication disabled."})

    @bp.route("/api/profile", methods=["GET", "POST"])
    def user_profile_route():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        db = db_getter()
        if request.method == "GET":
            user = db.get_user_by_id(uid)
            ext = db.get_user_profile_extended(uid)
            prefs = db.get_user_preferences(uid)
            mem_prefs = db.get_memory_preferences(uid)
            return jsonify({"status": "success", "user": user, "profile": ext, "preferences": prefs, "memory_preferences": mem_prefs})

        data = request.get_json(silent=True) or {}
        name = sanitize_text(data.get("name"), 100) if data.get("name") else None
        age = int(data["age"]) if data.get("age") is not None else None
        experience = sanitize_text(data.get("experience"), 40) if data.get("experience") else None
        goal = sanitize_text(data.get("goal"), 60) if data.get("goal") else None

        db.update_user_profile(uid, name=name, age=age, experience=experience, goal=goal)
        ext = db.upsert_user_profile_extended(uid, {
            "bio": sanitize_text(data.get("bio", ""), 500),
            "location": sanitize_text(data.get("location", ""), 120),
            "preferred_language": sanitize_text(data.get("preferred_language", "en"), 10),
            "mobility_limitations": sanitize_text(data.get("mobility_limitations", ""), 400),
            "body_proportions_note": sanitize_text(data.get("body_proportions_note", ""), 300),
            "experience_years": float(data.get("experience_years", 0.0) or 0.0),
            "daily_goal_minutes": int(data.get("daily_goal_minutes", 20) or 20),
        })
        user = db.get_user_by_id(uid)
        return jsonify({"status": "success", "user": user, "profile": ext})

    @bp.route("/api/consent", methods=["POST"])
    def record_consent_route():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        ctype = sanitize_text(data.get("consent_type", ""), 64)
        granted = bool(data.get("granted", False))
        if not ctype:
            return jsonify({"status": "error", "message": "consent_type required."}), 400
        db = db_getter()
        db.record_user_consent(uid, ctype, granted, ip_hash=hash_ip(get_client_ip(request)))
        return jsonify({"status": "success", "consent_type": ctype, "granted": granted})

    @bp.route("/api/auth/account", methods=["DELETE"])
    def delete_account_route():
        uid = _current_uid()
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        data = request.get_json(silent=True) or {}
        confirm_text = str(data.get("confirm", "")).strip()
        if confirm_text != "DELETE":
            return jsonify({"status": "error", "message": "Type DELETE to confirm permanent account deletion."}), 400

        db = db_getter()
        user = db.get_user_by_id(uid)
        if not user:
            return jsonify({"status": "error", "message": "Account not found."}), 404

        pw = str(data.get("password", "")).strip()
        recent_auth = (time.time() - float(session.get("last_reauth_at") or 0)) <= 600.0
        if user.get("auth_provider", "local") == "local":
            if pw:
                ok_pw, _, _ = db.authenticate_user(user["email"], pw)
                if not ok_pw:
                    return jsonify({"status": "error", "message": "Password verification failed for account deletion."}), 403
            elif not recent_auth:
                return jsonify({"status": "error", "message": "Recent password authentication is required before deleting your account."}), 403

        db.log_audit_action(uid, user.get("role", "customer"), "account_deleted", "user", str(uid))
        db.delete_user_account(uid)
        session.clear()
        return jsonify({"status": "success", "message": "Account and personal data permanently deleted."})

    return bp
