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

from coach.kiki import KikiCharacterState, clean_spoken_text, detect_language, determine_kiki_state
from coach.kiki_actions import extract_validated_kiki_actions
from coach.kiki_live import is_gemini_quota_exhausted, run_gemini_live_turn, synthesize_gemini_tts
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
            snap = db.prepare_kiki_turn_snapshot(
                conv_id, uid, title=raw_msg[:60], language=lang, user_message=raw_msg, history_limit=10
            )
        except PermissionError as p_err:
            return jsonify({"status": "forbidden", "message": str(p_err)}), 403

        history = snap["history"]
        daily_tok = snap["daily_tokens"]
        engine = coach_getter(uid)
        provider_info = kiki_service.get_provider_status()
        is_llm_connected = bool(provider_info.get("connected") or provider_info.get("external_llm_connected"))

        # Enforce daily AI token spending limit per user
        from config import settings as cfg_settings
        daily_limit = int(getattr(cfg_settings, "AI_DAILY_TOKEN_LIMIT", 100000))
        if daily_tok >= daily_limit:
            return jsonify({"status": "error", "message": "Daily AI token spending limit reached for today."}), 429

        # Check security & safety guardrails synchronously first
        injected, _ = detect_prompt_injection(raw_msg)
        is_pain = any(kw in raw_msg.lower() for kw in kiki_service.PAIN_KEYWORDS)
        is_score_q = any(q in raw_msg.lower() for q in ["why is my score", "score low", "what is wrong", "my score", "why did i"])
        wants_routine = any(kw in raw_msg.lower() for kw in ["create a routine", "make me a routine", "build a routine", "save a routine", "personalized routine"])
        live_posture = data.get("live_posture") if isinstance(data.get("live_posture"), dict) else None
        if not live_posture and data.get("current_pose"):
            live_posture = {"pose_name": sanitize_text(data.get("current_pose", ""), 80), "is_body_visible": False}
        poses_catalog = db.get_all_poses() if hasattr(db, "get_all_poses") else []
        validated_actions = [] if (injected or is_pain) else extract_validated_kiki_actions(
            raw_msg,
            catalog_poses=poses_catalog,
            current_page=sanitize_text((live_posture or {}).get("current_page", "home"), 40),
            confirmed=bool(data.get("confirm_action")),
        )

        def generate():
            start_t = time.perf_counter()
            yield ": stream-open\n\n"
            try:
                if wants_routine and not injected and not is_pain:
                    plan_res = kiki_service.execute_authorized_tool("recommend_yoga_routine", uid, {"save_routine": True})
                    poses_list = ", ".join(p["name"] for p in plan_res.get("poses", []))
                    routine_note = (
                        f"I created and saved your personalized **{plan_res.get('title')}** "
                        f"({plan_res.get('duration_minutes')} min, {plan_res.get('level')}): {poses_list}.\n\n"
                        "Open **Progress -> My Saved & Custom Routines** to launch it anytime!"
                    )
                    db.append_ai_message_fast(conv_id, uid, "assistant", routine_note, provider="authorized_tool", intent="routine_created")
                    yield f"data: {json.dumps({'delta': routine_note, 'conversation_id': conv_id, 'provider': 'authorized_tool', 'routine_id': plan_res.get('saved_routine_id'), 'character_state': KikiCharacterState.CELEBRATING.value, 'done': True})}\n\n"
                    return

                if injected or is_pain or is_score_q or not is_llm_connected:
                    res = kiki_service.process_query(
                        user_message=raw_msg,
                        user_id=uid,
                        engine=engine,
                        history=history,
                        language=lang,
                        live_posture=live_posture,
                        preloaded_snapshot=snap,
                    )
                    full_text = res.get("response", "")
                    est_tokens = max(20, (len(raw_msg) + len(full_text)) // 4)
                    db.append_ai_message_fast(
                        conv_id, uid, "assistant", full_text,
                        provider=res.get("ai_provider", "local"),
                        model=res.get("model", ""),
                        intent=res.get("intent", "general"),
                    )
                    db.log_api_usage("/api/kiki/chat/stream", "POST", 200, (time.perf_counter() - start_t) * 1000.0, user_id=uid, provider=res.get("ai_provider", "local"), tokens_used=est_tokens)
                    yield f"data: {json.dumps({'delta': full_text, 'conversation_id': conv_id, 'provider': res.get('ai_provider'), 'provider_status': res.get('provider_status'), 'character_state': res.get('character_state'), 'speak_text': res.get('speak_text'), 'safety_alert': res.get('safety_alert', False), 'follow_up_questions': res.get('follow_up_questions', []), 'done': True})}\n\n"
                    return

                # Stream real tokens from configured Gemini / OpenAI API with preloaded 0-DB-cost context
                context_prompt, ctx_data = kiki_service._build_grounded_context_prompt(
                    uid, engine, lang, live_posture=live_posture, preloaded_snapshot=snap
                )
                if validated_actions:
                    act_names = ", ".join(a["type"] for a in validated_actions)
                    context_prompt = f"{context_prompt}\nValidated UI Actions Pending Execution: {act_names}. Confirm briefly and warmly."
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
                q_exhausted, _ = is_gemini_quota_exhausted()
                if stream_err or not full_text:
                    fallback = kiki_service.answer_grounded_yoga_query(raw_msg, ctx_data["current_pose_name"], uid, language=lang)
                    full_text = fallback["response"]
                    if stream_err:
                        note = "Gemini quota reached — continuing in text-only reference mode" if q_exhausted else f"AI note: {stream_err} — showing verified yoga reference"
                        full_text = f"*({note})*\n\n{full_text}"
                    yield f"data: {json.dumps({'delta': full_text, 'conversation_id': conv_id, 'provider': 'local_grounded_engine', 'provider_status': 'quota_exhausted' if q_exhausted else 'degraded', 'error': stream_err, 'done': False})}\n\n"

                est_tokens = max(25, (len(raw_msg) + len(full_text)) // 4)
                db.append_ai_message_fast(
                    conv_id, uid, "assistant", full_text,
                    provider=used_provider if not stream_err else "local_grounded_engine",
                    model=used_model,
                    intent="general_dialogue",
                )
                db.log_api_usage("/api/kiki/chat/stream", "POST", 200, (time.perf_counter() - start_t) * 1000.0, user_id=uid, provider=used_provider, tokens_used=est_tokens)
                final_status = "quota_exhausted" if q_exhausted else ("degraded" if stream_err else "connected")
                yield f"data: {json.dumps({'delta': '', 'conversation_id': conv_id, 'provider': used_provider if not stream_err else 'local_grounded_engine', 'provider_status': final_status, 'quota_exhausted': q_exhausted, 'actions': validated_actions, 'character_state': KikiCharacterState.CORRECT_POSE.value, 'speak_text': clean_spoken_text(full_text), 'done': True})}\n\n"
            except Exception as exc:
                logger.exception("SSE generation failed in /api/kiki/chat/stream")
                err_txt = f"I hit a temporary snag generating that response ({str(exc)[:100]}). Please click Retry."
                yield f"data: {json.dumps({'delta': err_txt, 'conversation_id': conv_id, 'provider': 'error', 'error': str(exc)[:120], 'done': True})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @bp.route("/api/kiki/tts", methods=["POST"])
    def kiki_expressive_tts():
        """Synthesizes natural expressive Kiki speech using Gemini native audio TTS (audio/wav)."""
        data = request.get_json(silent=True) or {}
        try:
            uid = int(data.get("user_id") or session.get("user_id") or 1)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403

        raw_txt = sanitize_text(data.get("text", ""), max_length=600)
        spoken = clean_spoken_text(raw_txt)
        if not spoken:
            return jsonify({"status": "error", "message": "Text is required for speech synthesis."}), 400

        state = sanitize_text(data.get("character_state", "speaking"), max_length=32).lower()
        emotion_map = {
            "celebrating": "joyful, proud, warm encouraging female yoga instructor",
            "correct_pose": "warm, approving, serene female yoga instructor",
            "adjust_pose": "gentle, patient, supportive female yoga instructor",
            "incorrect_pose": "calm, attentive, encouraging female yoga instructor",
            "error": "calm, clear, reassuring female yoga instructor",
        }
        cue = emotion_map.get(state, "warm, calm, expressive female yoga instructor")
        tts_ok, wav_bytes, tts_err = synthesize_gemini_tts(spoken, emotion_cue=cue)
        if not tts_ok or not wav_bytes:
            return jsonify({"status": "fallback", "message": tts_err or "Gemini TTS unavailable", "use_browser_tts": True}), 200

        import base64
        return jsonify({
            "status": "success",
            "provider": "gemini_tts",
            "mime_type": "audio/wav",
            "audio_wav_b64": base64.b64encode(wav_bytes).decode("ascii"),
            "spoken_text": spoken,
        })

    @bp.route("/api/kiki/live/turn", methods=["POST"])
    def kiki_gemini_live_turn():
        """
        Genuine two-way Gemini Live conversation turn:
        accepts 16kHz PCM16 microphone audio or text + real-time MediaPipe posture state,
        returns Gemini Live native female audio (WAV) + captions + emotional state.
        """
        data = request.get_json(silent=True) or {}
        raw_msg = sanitize_text(data.get("message", ""), max_length=1000)
        audio_b64 = str(data.get("audio_pcm16_b64") or "").strip()
        if not raw_msg and not audio_b64:
            return jsonify({"status": "error", "message": "Speak into the microphone or type a message."}), 400
        if len(audio_b64) > 3_500_000:
            return jsonify({"status": "error", "message": "Audio clip too long. Please keep voice turns under 30 seconds."}), 400

        try:
            uid = int(data.get("user_id") or session.get("user_id") or 1)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403

        ip_h = hash_ip(get_client_ip(request))
        rate_ok, retry = rate_limiter.check(f"kiki_live:{uid}:{ip_h}", max_requests=25, window_seconds=60)
        if not rate_ok:
            return jsonify({"status": "error", "message": f"Rate limit exceeded. Retry in {retry}s."}), 429

        db = db_getter()
        conv_id = sanitize_text(data.get("conversation_id") or f"conv_{uid}_{uuid.uuid4().hex[:8]}", 64)
        lang = detect_language(raw_msg or "hi", data.get("language"))
        try:
            snap = db.prepare_kiki_turn_snapshot(
                conv_id, uid, title=(raw_msg or "Live Voice Yoga Chat")[:60], language=lang, user_message="", history_limit=8
            )
        except PermissionError as p_err:
            return jsonify({"status": "forbidden", "message": str(p_err)}), 403

        history = snap["history"]
        engine = coach_getter(uid)
        live_posture = data.get("live_posture") if isinstance(data.get("live_posture"), dict) else None
        context_prompt, ctx_data = kiki_service._build_grounded_context_prompt(
            uid, engine, lang, live_posture=live_posture, preloaded_snapshot=snap
        )

        # Expressive concise system prompt tailored for two-way voice conversation
        live_sys = (
            f"{kiki_service._system_instruction(lang)}\n"
            "VOICE CONVERSATION STYLE: You are speaking aloud face-to-face as Kiki, an encouraging, empathetic, warm human-sounding yoga instructor. "
            "Keep spoken replies natural, concise (2-3 conversational sentences, no Markdown asterisks or bullet lists), and reference verified live posture angles/scores when camera tracking is active."
        )

        # Screen typed input synchronously for pain/injection before external call
        injected, _ = detect_prompt_injection(raw_msg) if raw_msg else (False, None)
        is_pain = bool(raw_msg and any(kw in raw_msg.lower() for kw in kiki_service.PAIN_KEYWORDS))
        if injected or is_pain:
            fb_res = kiki_service.process_query(
                user_message=raw_msg, user_id=uid, engine=engine, history=history, language=lang,
                live_posture=live_posture, preloaded_snapshot=snap,
            )
            reply_txt = fb_res.get("response", "")
            spoken = clean_spoken_text(reply_txt)
            tts_ok, wav_bytes, _ = synthesize_gemini_tts(spoken, emotion_cue="gentle, caring female yoga teacher")
            import base64 as _b64
            wav_b64 = _b64.b64encode(wav_bytes).decode("ascii") if (tts_ok and wav_bytes) else ""
            db.append_ai_message_fast(conv_id, uid, "user", raw_msg)
            db.append_ai_message_fast(conv_id, uid, "assistant", reply_txt, provider=fb_res.get("ai_provider", "local"), intent=fb_res.get("intent", "safety"))
            return jsonify({
                "status": "success",
                "provider": "safety_guardrail",
                "provider_status": "connected",
                "conversation_id": conv_id,
                "user_transcript": raw_msg,
                "reply_text": reply_txt,
                "spoken_text": spoken,
                "audio_wav_b64": wav_b64,
                "voice_unavailable": not bool(wav_b64),
                "actions": [],
                "character_state": fb_res.get("character_state", KikiCharacterState.CONFUSED.value),
                "follow_up_questions": fb_res.get("follow_up_questions", []),
            })

        poses_catalog = db.get_all_poses() if hasattr(db, "get_all_poses") else []
        pre_actions = extract_validated_kiki_actions(
            raw_msg,
            catalog_poses=poses_catalog,
            current_page=sanitize_text((live_posture or {}).get("current_page", "home"), 40),
            confirmed=bool(data.get("confirm_action")),
        )
        if pre_actions:
            context_prompt = f"{context_prompt}\nValidated UI Actions Pending Execution: {', '.join(a['type'] for a in pre_actions)}."

        t0 = time.perf_counter()
        live_res = run_gemini_live_turn(
            system_instruction=live_sys,
            context_prompt=context_prompt,
            user_text=raw_msg,
            audio_pcm16_b64=audio_b64,
            history=history,
        )

        if live_res.get("ok"):
            user_t = live_res.get("user_transcript") or raw_msg or "(Voice query)"
            reply_t = live_res.get("reply_text") or "Take a slow steady breath and check your alignment."
            actions = pre_actions or extract_validated_kiki_actions(
                user_t,
                catalog_poses=poses_catalog,
                current_page=sanitize_text((live_posture or {}).get("current_page", "home"), 40),
                confirmed=bool(data.get("confirm_action")),
            )
            # Determine emotional state from live camera metrics + response sentiment
            char_state = KikiCharacterState.CORRECT_POSE.value
            if ctx_data.get("has_real_tracking"):
                sc = float(ctx_data.get("overall_score") or 0.0)
                st_str = str(ctx_data.get("pose_status") or "").upper()
                if st_str == "WRONG_POSE" or sc < 60:
                    char_state = KikiCharacterState.INCORRECT_POSE.value
                elif st_str == "ADJUST" or sc < 80:
                    char_state = KikiCharacterState.ADJUST_POSE.value
                elif sc >= 85:
                    char_state = KikiCharacterState.CELEBRATING.value
            db.append_ai_message_fast(conv_id, uid, "user", user_t)
            db.append_ai_message_fast(
                conv_id, uid, "assistant", reply_t,
                provider="gemini_live", model=live_res.get("model", ""), intent="live_voice_dialogue",
            )
            est_tok = max(35, (len(user_t) + len(reply_t)) // 3)
            db.log_api_usage("/api/kiki/live/turn", "POST", 200, (time.perf_counter() - t0) * 1000.0, user_id=uid, provider="gemini_live", tokens_used=est_tok)
            return jsonify({
                "status": "success",
                "provider": "gemini_live",
                "provider_status": "connected",
                "model": live_res.get("model", ""),
                "conversation_id": conv_id,
                "user_transcript": user_t,
                "reply_text": reply_t,
                "spoken_text": clean_spoken_text(reply_t),
                "audio_wav_b64": live_res.get("audio_wav_b64", ""),
                "voice_unavailable": not bool(live_res.get("audio_wav_b64")),
                "actions": actions,
                "character_state": char_state,
                "follow_up_questions": [
                    "Check my current alignment",
                    "How should I breathe here?",
                    "What is the next pose?",
                ],
            })

        # Honest text-only fallback when Gemini Live is unavailable or quota-exhausted (NEVER uses legacy OS/browser TTS)
        q_exhausted = bool(live_res.get("quota_exhausted") or is_gemini_quota_exhausted()[0])
        logger.warning("Gemini Live turn fell back to text-only (%s): %s", "quota_exhausted" if q_exhausted else "degraded", live_res.get("error", "unknown"))
        fb_query = raw_msg or "How should I improve my posture?"
        fb = kiki_service.process_query(
            user_message=fb_query, user_id=uid, engine=engine, history=history, language=lang,
            live_posture=live_posture, preloaded_snapshot=snap,
        )
        fb_txt = fb.get("response", "")
        fb_spoken = clean_spoken_text(fb_txt)
        db.append_ai_message_fast(conv_id, uid, "user", fb_query)
        db.append_ai_message_fast(conv_id, uid, "assistant", fb_txt, provider="local_grounded_fallback", intent="fallback")
        return jsonify({
            "status": "success",
            "provider": "local_grounded_fallback",
            "provider_status": "quota_exhausted" if q_exhausted else "degraded",
            "quota_exhausted": q_exhausted,
            "voice_unavailable": True,
            "fallback_reason": live_res.get("error", "Gemini Live unavailable — text-only mode active."),
            "conversation_id": conv_id,
            "user_transcript": fb_query,
            "reply_text": fb_txt,
            "spoken_text": fb_spoken,
            "audio_wav_b64": "",
            "actions": pre_actions,
            "character_state": fb.get("character_state", KikiCharacterState.CONFUSED.value),
            "follow_up_questions": fb.get("follow_up_questions", []),
        })

    # Per-user coaching event cooldown tracker (conserves Gemini quota)
    _coach_event_ts: Dict[str, float] = {}
    _COACH_EVENT_COOLDOWNS = {
        "page_greet": 120.0,
        "session_start": 6.0,
        "pose_intro": 8.0,
        "wrong_pose": 10.0,
        "alignment_adjust": 10.0,
        "alignment_good": 18.0,
        "hold_paused": 12.0,
        "hold_resumed": 12.0,
        "transition": 4.0,
        "session_complete": 6.0,
    }

    @bp.route("/api/kiki/coach-event", methods=["POST"])
    def kiki_gemini_coach_event():
        """
        Single-roundtrip Gemini Live semantic coaching event generator.
        Replaces all legacy browser/pyttsx3 cue generators with natural Gemini Live
        audio+text while enforcing cooldowns and strict quota/text-only fallback.
        """
        data = request.get_json(silent=True) or {}
        event_type = sanitize_text(data.get("event_type", ""), 40).lower()
        if event_type not in _COACH_EVENT_COOLDOWNS:
            return jsonify({"status": "error", "message": "Invalid coaching event type."}), 400

        try:
            uid = int(data.get("user_id") or session.get("user_id") or 1)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid user ID."}), 400
        ok, err = access_checker(uid)
        if not ok:
            return jsonify({"status": "forbidden", "message": err}), 403

        pose_name = sanitize_text(data.get("pose_name", ""), 80)
        details = sanitize_text(data.get("details", ""), 240)
        current_page = sanitize_text(data.get("current_page", "home"), 40)
        conv_id = sanitize_text(data.get("conversation_id") or f"conv_{uid}_live", 64)
        lang = detect_language("", data.get("language"))

        ev_key = f"{uid}:{event_type}:{pose_name.lower()}"
        now_m = time.monotonic()
        cooldown = _COACH_EVENT_COOLDOWNS[event_type]
        if now_m - _coach_event_ts.get(ev_key, 0.0) < cooldown:
            return jsonify({"status": "throttled", "suppressed": True, "event_type": event_type}), 200
        _coach_event_ts[ev_key] = now_m

        db = db_getter()
        try:
            snap = db.prepare_kiki_turn_snapshot(
                conv_id, uid, title="Kiki Live Practice", language=lang, user_message="", history_limit=6
            )
        except PermissionError as p_err:
            return jsonify({"status": "forbidden", "message": str(p_err)}), 403

        engine = coach_getter(uid)
        live_posture = data.get("live_posture") if isinstance(data.get("live_posture"), dict) else {}
        live_posture["current_page"] = current_page
        context_prompt, ctx_data = kiki_service._build_grounded_context_prompt(
            uid, engine, lang, live_posture=live_posture, preloaded_snapshot=snap
        )

        # Deterministic concise text cue (used honestly when Gemini is unconfigured or quota-exhausted)
        user_name = (snap.get("summary") or {}).get("name") or "Practitioner"
        local_text_map = {
            "page_greet": f"Welcome back, {user_name}. You are on {current_page} — ask me to start today's session, explore poses, or guide your practice.",
            "session_start": f"Let's begin {pose_name or 'your practice'}. Step cleanly into view and find a steady breath.",
            "pose_intro": f"Next is {pose_name}. Settle gently into the posture and breathe evenly.",
            "wrong_pose": f"{details or f'Adjust into {pose_name}.'}",
            "alignment_adjust": f"{details or f'Refine your alignment in {pose_name}.'}",
            "alignment_good": f"Strong alignment in {pose_name}. Hold steady and keep breathing.",
            "hold_paused": f"Hold timer paused{': ' + details if details else ''}.",
            "hold_resumed": "Alignment restored — hold timer resumed.",
            "transition": f"Great focus. Next pose: {pose_name or 'completion'}.",
            "session_complete": f"Session complete, {user_name}. {details or 'Well done today!'}",
        }
        fallback_txt = local_text_map.get(event_type, details or "Stay mindful and breathe steadily.")

        q_exhausted, q_reason = is_gemini_quota_exhausted()
        p_status = kiki_service.get_provider_status()
        if q_exhausted or not p_status.get("live_audio_supported"):
            return jsonify({
                "status": "success",
                "provider": "text_only_grounded",
                "provider_status": "quota_exhausted" if q_exhausted else p_status.get("state", "unconfigured"),
                "quota_exhausted": q_exhausted,
                "voice_unavailable": True,
                "event_type": event_type,
                "conversation_id": conv_id,
                "reply_text": fallback_txt,
                "spoken_text": "",
                "audio_wav_b64": "",
                "character_state": "adjust_pose" if event_type in ("wrong_pose", "alignment_adjust") else ("celebrating" if event_type == "session_complete" else "idle"),
            })

        event_prompts = {
            "page_greet": f"Greet {user_name} naturally as Kiki on the {current_page} page in 1-2 warm sentences and mention their goal or next helpful step.",
            "session_start": f"Welcome {user_name} to today's yoga practice starting with {pose_name}. Give a concise encouraging cue to begin.",
            "pose_intro": f"Introduce {pose_name} concisely: briefly explain how to enter and breathe in 1-2 natural spoken sentences.",
            "wrong_pose": f"Kindly let the practitioner know the camera sees something else instead of {pose_name} and invite them gently into {pose_name} in 1-2 sentences. Details: {details}",
            "alignment_adjust": f"Give ONE clear, supportive posture adjustment for {pose_name} based ONLY on verified context ({details}) in 1-2 sentences.",
            "alignment_good": f"Encourage the practitioner calmly on good alignment in {pose_name} and remind them to keep breathing in 1 brief sentence.",
            "hold_paused": f"Gently let them know their hold paused ({details or 'realign carefully'}) in 1 calm sentence.",
            "hold_resumed": f"Warmly affirm they are back in {pose_name} and holding steady in 1 brief sentence.",
            "transition": f"Celebrate finishing the previous hold and cue moving into {pose_name} smoothly in 1-2 sentences.",
            "session_complete": f"Congratulate {user_name} warmly on finishing their practice ({details}) in 2 encouraging sentences.",
        }
        live_sys = (
            f"{kiki_service._system_instruction(lang)}\n"
            "VOICE EVENT STYLE: Speak naturally like an attentive live human yoga teacher. 1-2 sentences max, no asterisks or lists."
        )
        t0 = time.perf_counter()
        live_res = run_gemini_live_turn(
            system_instruction=live_sys,
            context_prompt=context_prompt,
            user_text=event_prompts[event_type],
            history=snap["history"],
            timeout_sec=14.0,
        )
        if live_res.get("ok"):
            reply_t = live_res.get("reply_text") or fallback_txt
            db.log_api_usage("/api/kiki/coach-event", "POST", 200, (time.perf_counter() - t0) * 1000.0, user_id=uid, provider="gemini_live", tokens_used=max(20, len(reply_t) // 3))
            char_st = "idle"
            if event_type in ("session_complete",):
                char_st = "celebrating"
            elif event_type in ("alignment_good", "hold_resumed"):
                char_st = "correct_pose"
            elif event_type in ("wrong_pose",):
                char_st = "incorrect_pose"
            elif event_type in ("alignment_adjust", "hold_paused"):
                char_st = "adjust_pose"
            return jsonify({
                "status": "success",
                "provider": "gemini_live",
                "provider_status": "connected",
                "voice_unavailable": not bool(live_res.get("audio_wav_b64")),
                "event_type": event_type,
                "conversation_id": conv_id,
                "reply_text": reply_t,
                "spoken_text": clean_spoken_text(reply_t),
                "audio_wav_b64": live_res.get("audio_wav_b64", ""),
                "character_state": char_st,
            })

        q_now = bool(live_res.get("quota_exhausted") or is_gemini_quota_exhausted()[0])
        return jsonify({
            "status": "success",
            "provider": "text_only_grounded",
            "provider_status": "quota_exhausted" if q_now else "degraded",
            "quota_exhausted": q_now,
            "voice_unavailable": True,
            "event_type": event_type,
            "conversation_id": conv_id,
            "reply_text": fallback_txt,
            "spoken_text": "",
            "audio_wav_b64": "",
            "character_state": "adjust_pose" if event_type in ("wrong_pose", "alignment_adjust") else "idle",
        })

    return bp
