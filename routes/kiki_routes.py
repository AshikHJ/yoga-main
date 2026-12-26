"""
Kiki Conversational AI, Streaming, & Customer Memory Blueprint.
Routes:
  - GET  /api/kiki/status
  - POST /api/kiki/chat/stream
  - GET  /api/kiki/conversations
  - GET  /api/kiki/conversations/<conv_id>
  - GET/POST/DELETE /api/kiki/memory
"""

import json
import logging
import time
import uuid
from typing import Any, Callable, Dict

from flask import Blueprint, Response, jsonify, request, session, stream_with_context

from coach.kiki import KikiCharacterState, clean_spoken_text, detect_language
from security.middleware import detect_prompt_injection, get_client_ip, hash_ip, sanitize_text

logger = logging.getLogger(__name__)


def create_kiki_blueprint(
    db_getter: Callable[[], Any],
    kiki_service: Any,
    coach_getter: Callable[[int], Any],
    access_checker: Callable[[int], Any],
    rate_limiter: Any,
) -> Blueprint:
    bp = Blueprint("kiki_bp", __name__)

    @bp.route("/api/kiki/status", methods=["GET"])
    def kiki_provider_status():
        """Returns truthful 4-state LLM status (unconfigured | configured | connected | degraded)."""
        verify = request.args.get("verify", "0").strip().lower() in {"1", "true", "yes"}
        return jsonify({
            "status": "success",
            "provider": kiki_service.get_provider_status(verify=verify),
        })

    @bp.route("/api/kiki/conversations", methods=["GET"])
    def list_kiki_conversations():
        uid = session.get("user_id") or request.args.get("user_id", 1)
        try:
            uid = int(uid)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403
        db = db_getter()
        return jsonify({"status": "success", "conversations": db.get_ai_conversations(uid)})

    @bp.route("/api/kiki/conversations/<conv_id>", methods=["GET"])
    def get_kiki_conversation_messages(conv_id: str):
        uid = session.get("user_id") or request.args.get("user_id", 1)
        try:
            uid = int(uid)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403
        db = db_getter()
        msgs = db.get_ai_messages(conv_id, uid)
        return jsonify({"status": "success", "conversation_id": conv_id, "messages": msgs})

    @bp.route("/api/kiki/memory", methods=["GET", "POST", "DELETE"])
    def kiki_memory_route():
        uid = session.get("user_id") or (request.get_json(silent=True) or {}).get("user_id") or request.args.get("user_id")
        if not uid:
            return jsonify({"status": "error", "message": "Authentication required."}), 401
        uid = int(uid)
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403

        db = db_getter()
        if request.method == "GET":
            return jsonify({
                "status": "success",
                "preferences": db.get_memory_preferences(uid),
                "memories": db.get_customer_memories(uid),
            })

        if request.method == "DELETE":
            mem_id = request.args.get("memory_id", type=int)
            count = db.delete_customer_memories(uid, memory_id=mem_id)
            return jsonify({"status": "success", "deleted_count": count})

        data = request.get_json(silent=True) or {}
        if "memory_consent" in data or "store_discomfort_notes" in data or "preferred_language" in data:
            prefs = db.set_memory_preferences(
                uid,
                memory_consent=data.get("memory_consent"),
                store_discomfort_notes=data.get("store_discomfort_notes"),
                preferred_language=data.get("preferred_language"),
            )
        else:
            prefs = db.get_memory_preferences(uid)

        saved = False
        if data.get("memory_key") and data.get("memory_value"):
            saved = db.save_customer_memory(
                uid,
                sanitize_text(data["memory_key"], 80),
                sanitize_text(data["memory_value"], 400),
                category=sanitize_text(data.get("category", "preference"), 40),
            )

        return jsonify({
            "status": "success",
            "saved": saved,
            "preferences": prefs,
            "memories": db.get_customer_memories(uid),
        })

    @bp.route("/api/kiki/chat/stream", methods=["POST"])
    def kiki_chat_stream():
        """
        Server-Sent Events (SSE) streaming endpoint for Kiki AI.
        Enforces rate limiting, prompt injection screening, user-scoped DB persistence,
        and real token streaming when Gemini/OpenAI is configured.
        """
        data = request.get_json(silent=True) or {}
        raw_msg = sanitize_text(data.get("message", ""), max_length=1000)
        if not raw_msg:
            return jsonify({"status": "error", "message": "Message cannot be empty."}), 400

        try:
            uid = int(data.get("user_id") or session.get("user_id") or 1)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400

        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403

        ip_h = hash_ip(get_client_ip(request))
        rate_ok, retry = rate_limiter.check(f"kiki:{uid}:{ip_h}", max_requests=25, window_seconds=60)
        if not rate_ok:
            return jsonify({"status": "error", "message": f"Rate limit exceeded. Retry in {retry}s."}), 429

        db = db_getter()
        conv_id = sanitize_text(data.get("conversation_id") or f"conv_{uid}_{uuid.uuid4().hex[:8]}", 64)
        lang = detect_language(raw_msg, data.get("language"))

        try:
            db.ensure_ai_conversation(conv_id, uid, title=raw_msg[:60], language=lang)
        except PermissionError as p_err:
            return jsonify({"status": "forbidden", "message": str(p_err)}), 403

        history = db.get_ai_messages(conv_id, uid, limit=12)
        db.append_ai_message(conv_id, uid, "user", raw_msg)

        engine = coach_getter(uid)
        provider_info = kiki_service.get_provider_status()
        is_llm_connected = bool(provider_info.get("connected") or provider_info.get("external_llm_connected"))

        # Enforce daily AI token spending limit per user
        from config import settings as cfg_settings
        daily_tok = db.get_daily_ai_token_usage(uid) if hasattr(db, "get_daily_ai_token_usage") else 0
        daily_limit = int(getattr(cfg_settings, "AI_DAILY_TOKEN_LIMIT", 100000))
        if daily_tok >= daily_limit:
            return jsonify({"status": "error", "message": "Daily AI token spending limit reached for today."}), 429

        # Check security & safety guardrails synchronously first
        injected, _ = detect_prompt_injection(raw_msg)
        is_pain = any(kw in raw_msg.lower() for kw in kiki_service.PAIN_KEYWORDS)
        is_score_q = any(q in raw_msg.lower() for q in ["why is my score", "score low", "what is wrong", "my score", "why did i"])
        wants_routine = any(kw in raw_msg.lower() for kw in ["create a routine", "make me a routine", "build a routine", "save a routine", "personalized routine"])

        def generate():
            start_t = time.perf_counter()
            if wants_routine and not injected and not is_pain:
                plan_res = kiki_service.execute_authorized_tool("recommend_yoga_routine", uid, {"save_routine": True})
                poses_list = ", ".join(p["name"] for p in plan_res.get("poses", []))
                routine_note = (
                    f"I created and saved your personalized **{plan_res.get('title')}** "
                    f"({plan_res.get('duration_minutes')} min, {plan_res.get('level')}): {poses_list}.\n\n"
                    "Open **Progress -> My Saved & Custom Routines** to launch it anytime!"
                )
                db.append_ai_message(conv_id, uid, "assistant", routine_note, provider="authorized_tool", intent="routine_created")
                yield f"data: {json.dumps({'delta': routine_note, 'conversation_id': conv_id, 'provider': 'authorized_tool', 'routine_id': plan_res.get('saved_routine_id'), 'character_state': KikiCharacterState.CELEBRATING.value, 'done': True})}\n\n"
                return

            if injected or is_pain or is_score_q or not is_llm_connected:
                res = kiki_service.process_query(
                    user_message=raw_msg,
                    user_id=uid,
                    engine=engine,
                    history=history,
                    language=lang,
                )
                full_text = res.get("response", "")
                est_tokens = max(20, (len(raw_msg) + len(full_text)) // 4)
                db.append_ai_message(
                    conv_id, uid, "assistant", full_text,
                    provider=res.get("ai_provider", "local"),
                    model=res.get("model", ""),
                    intent=res.get("intent", "general"),
                )
                db.log_api_usage("/api/kiki/chat/stream", "POST", 200, (time.perf_counter() - start_t) * 1000.0, user_id=uid, provider=res.get("ai_provider", "local"), tokens_used=est_tokens)
                yield f"data: {json.dumps({'delta': full_text, 'conversation_id': conv_id, 'provider': res.get('ai_provider'), 'provider_status': res.get('provider_status'), 'character_state': res.get('character_state'), 'speak_text': res.get('speak_text'), 'safety_alert': res.get('safety_alert', False), 'follow_up_questions': res.get('follow_up_questions', []), 'done': True})}\n\n"
                return

            # Stream real tokens from configured Gemini / OpenAI API
            context_prompt, ctx_data = kiki_service._build_grounded_context_prompt(uid, engine, lang)
            full_parts = []
            stream_err = None
            used_provider = provider_info.get("provider") or provider_info.get("active_provider") or "gemini"
            used_model = provider_info.get("model", "")

            for chunk in kiki_service.stream_external_llm(raw_msg, context_prompt, history=history, language=lang):
                if isinstance(chunk, str):
                    delta = chunk
                else:
                    if chunk.get("error"):
                        stream_err = chunk["error"]
                        break
                    delta = chunk.get("delta", "")
                if delta:
                    full_parts.append(delta)
                    yield f"data: {json.dumps({'delta': delta, 'conversation_id': conv_id, 'provider': used_provider, 'done': False})}\n\n"

            full_text = "".join(full_parts).strip()
            if stream_err or not full_text:
                fallback = kiki_service.answer_grounded_yoga_query(raw_msg, ctx_data["current_pose_name"], uid, language=lang)
                full_text = fallback["response"]
                if stream_err:
                    full_text = f"*(AI stream note: {stream_err} — showing verified yoga reference)*\n\n{full_text}"
                yield f"data: {json.dumps({'delta': full_text, 'conversation_id': conv_id, 'provider': 'local_grounded_engine', 'provider_status': 'degraded', 'error': stream_err, 'done': False})}\n\n"

            est_tokens = max(25, (len(raw_msg) + len(full_text)) // 4)
            db.append_ai_message(
                conv_id, uid, "assistant", full_text,
                provider=used_provider if not stream_err else "local_grounded_engine",
                model=used_model,
                intent="general_dialogue",
            )
            db.log_api_usage("/api/kiki/chat/stream", "POST", 200, (time.perf_counter() - start_t) * 1000.0, user_id=uid, provider=used_provider, tokens_used=est_tokens)
            yield f"data: {json.dumps({'delta': '', 'conversation_id': conv_id, 'provider': used_provider, 'provider_status': 'connected' if not stream_err else 'degraded', 'character_state': KikiCharacterState.CORRECT_POSE.value, 'speak_text': clean_spoken_text(full_text), 'done': True})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return bp
