"""
Gemini Live Bidirectional Native Audio & Expressive TTS Bridge for KIKI.
Provides:
  - Real Gemini Live WebSocket turns (models/gemini-2.5-flash-native-audio-preview-12-2025)
    accepting either 16kHz PCM microphone audio or text prompts grounded in live posture metrics.
  - Real Gemini expressive neural speech synthesis (models/gemini-2.5-flash-preview-tts)
    producing 24kHz PCM wrapped cleanly as playable RIFF WAV audio.
  - Strict server-side key isolation (never exposes GEMINI_API_KEY to browser/logs).
"""

import asyncio
import base64
import json
import logging
import ssl
import struct
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import certifi
import requests
import websockets

from config import settings
from security.middleware import redact_sensitive_text

logger = logging.getLogger(__name__)

DEFAULT_GEMINI_LIVE_MODEL = "gemini-2.5-flash-native-audio-preview-12-2025"
DEFAULT_GEMINI_TTS_MODEL = "gemini-2.5-flash-preview-tts"
DEFAULT_GEMINI_VOICE = "Aoede"

# Global thread-safe quota circuit breaker so HTTP 429 / RESOURCE_EXHAUSTED degrades
# immediately to text-only guidance without spamming the Gemini API.
_quota_lock = threading.Lock()
_quota_exhausted_until: float = 0.0
_quota_reason: str = ""


def mark_gemini_quota_exhausted(reason: str = "Gemini quota limit reached", cooldown_seconds: float = 120.0) -> None:
    global _quota_exhausted_until, _quota_reason
    with _quota_lock:
        _quota_exhausted_until = time.monotonic() + max(15.0, float(cooldown_seconds))
        _quota_reason = str(reason or "Gemini quota limit reached")[:160]


def is_gemini_quota_exhausted() -> Tuple[bool, str]:
    with _quota_lock:
        if _quota_exhausted_until > time.monotonic():
            return True, _quota_reason
        return False, ""


def reset_gemini_quota_state() -> None:
    global _quota_exhausted_until, _quota_reason
    with _quota_lock:
        _quota_exhausted_until = 0.0
        _quota_reason = ""


def _looks_like_quota_error(status_or_msg: Any) -> bool:
    txt = str(status_or_msg or "").lower()
    return ("429" in txt) or ("resource_exhausted" in txt) or ("quota" in txt and "exceed" in txt) or ("rate limit" in txt)


def pcm24k_to_wav(pcm_bytes: bytes, sample_rate: int = 24000, channels: int = 1, bits_per_sample: int = 16) -> bytes:
    """Wraps raw signed 16-bit little-endian PCM bytes in a standard RIFF WAV container."""
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)
    data_size = len(pcm_bytes)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )
    return header + pcm_bytes


def synthesize_gemini_tts(
    text: str,
    emotion_cue: str = "warm, calm, encouraging female yoga instructor",
    voice_name: str = DEFAULT_GEMINI_VOICE,
    timeout: float = 24.0,
) -> Tuple[bool, Optional[bytes], str]:
    """Synthesizes natural expressive speech via Gemini TTS preview API and returns WAV bytes."""
    exhausted, reason = is_gemini_quota_exhausted()
    if exhausted:
        return False, None, reason

    api_key = getattr(settings, "GEMINI_API_KEY", "").strip()
    if not api_key:
        return False, None, "GEMINI_API_KEY not configured"

    clean_txt = (text or "").strip()
    if not clean_txt:
        return False, None, "Empty speech text"
    if len(clean_txt) > 300:
        cut = clean_txt[:300]
        last_dot = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        clean_txt = cut[: last_dot + 1].strip() if last_dot >= 80 else cut.rsplit(" ", 1)[0].strip()

    model = getattr(settings, "GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL).strip() or DEFAULT_GEMINI_TTS_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = f"Speak aloud naturally in the tone of a {emotion_cue}. Read only these words cleanly:\n\n{clean_txt}"

    try:
        resp = requests.post(
            url,
            params={"key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
                    },
                },
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            err_msg = f"Gemini TTS HTTP {resp.status_code}"
            if resp.status_code == 429 or _looks_like_quota_error(resp.text[:300]):
                mark_gemini_quota_exhausted("Gemini voice quota reached — text-only mode active.")
                err_msg = "Gemini quota exceeded"
            logger.warning("Gemini TTS failed: %s", resp.text[:200])
            return False, None, err_msg

        data = resp.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        for part in parts:
            inline = part.get("inlineData", {})
            b64_data = inline.get("data", "")
            if b64_data:
                pcm_bytes = base64.b64decode(b64_data)
                mime = inline.get("mimeType", "")
                if "wav" in mime.lower():
                    return True, pcm_bytes, ""
                return True, pcm24k_to_wav(pcm_bytes, sample_rate=24000), ""
        return False, None, "Gemini TTS returned no audio data"
    except requests.Timeout:
        return False, None, "Gemini TTS request timed out"
    except Exception as exc:
        logger.warning("Gemini TTS exception: %s", exc)
        return False, None, str(exc)[:140]


async def _bidi_live_turn_async(
    api_key: str,
    live_model: str,
    system_instruction: str,
    context_prompt: str,
    user_text: str = "",
    audio_pcm16_b64: str = "",
    history: Optional[List[Dict[str, Any]]] = None,
    voice_name: str = DEFAULT_GEMINI_VOICE,
    timeout_sec: float = 20.0,
) -> Dict[str, Any]:
    mdl_name = live_model if live_model.startswith("models/") else f"models/{live_model}"
    uri = f"wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={api_key}"
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())

    pcm_chunks: List[bytes] = []
    out_transcripts: List[str] = []
    in_transcripts: List[str] = []
    text_parts: List[str] = []

    async with websockets.connect(uri, ssl=ssl_ctx, open_timeout=10, max_size=8 * 1024 * 1024) as ws:
        setup_msg = {
            "setup": {
                "model": mdl_name,
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
                    },
                },
                "outputAudioTranscription": {},
                "inputAudioTranscription": {},
                "systemInstruction": {
                    "parts": [{"text": f"{system_instruction}\n\nVERIFIED LIVE CONTEXT:\n{context_prompt}"}]
                },
            }
        }
        await ws.send(json.dumps(setup_msg))
        ack_raw = await asyncio.wait_for(ws.recv(), timeout=10.0)
        ack = json.loads(ack_raw)
        if "setupComplete" not in ack:
            return {"ok": False, "error": f"Unexpected Gemini Live handshake: {str(ack)[:160]}"}

        turns = []
        if history:
            for turn in history[-4:]:
                role = "user" if turn.get("role") == "user" else "model"
                txt = (turn.get("content") or turn.get("message") or "").strip()
                if txt:
                    turns.append({"role": role, "parts": [{"text": txt[:500]}]})

        if audio_pcm16_b64:
            if turns:
                await ws.send(json.dumps({"clientContent": {"turns": turns, "turnComplete": False}}))
            # Send audio in clean ~0.5s chunks + trailing silence pad so Gemini VAD triggers end-of-speech cleanly
            raw_audio = base64.b64decode(audio_pcm16_b64) + (b"\x00\x00" * 9600)
            step = 16000  # ~0.5s of 16kHz PCM16
            for i in range(0, len(raw_audio), step):
                chunk_b64 = base64.b64encode(raw_audio[i : i + step]).decode("ascii")
                await ws.send(json.dumps({
                    "realtimeInput": {
                        "mediaChunks": [{"mimeType": "audio/pcm;rate=16000", "data": chunk_b64}]
                    }
                }))
            # Signal end of audio stream & prompt completion cleanly
            await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
            if user_text:
                await ws.send(json.dumps({
                    "clientContent": {
                        "turns": [{"role": "user", "parts": [{"text": user_text}]}],
                        "turnComplete": True,
                    }
                }))
        else:
            turns.append({"role": "user", "parts": [{"text": user_text}]})
            await ws.send(json.dumps({"clientContent": {"turns": turns, "turnComplete": True}}))

        deadline = asyncio.get_event_loop().time() + timeout_sec
        while True:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                break
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=min(remaining, 10.0))
            except asyncio.TimeoutError:
                break
            msg = json.loads(raw)
            sc = msg.get("serverContent", {})
            if sc.get("inputTranscription", {}).get("text"):
                in_transcripts.append(sc["inputTranscription"]["text"])
            if sc.get("outputTranscription", {}).get("text"):
                out_transcripts.append(sc["outputTranscription"]["text"])
            mt = sc.get("modelTurn", {})
            for part in mt.get("parts", []):
                if part.get("text"):
                    text_parts.append(part["text"])
                inl = part.get("inlineData", {})
                if inl.get("data"):
                    pcm_chunks.append(base64.b64decode(inl["data"]))
            if sc.get("turnComplete"):
                break

    reply_text = redact_sensitive_text(("".join(out_transcripts) or "".join(text_parts)).strip())
    user_transcript = redact_sensitive_text("".join(in_transcripts).strip())
    pcm_all = b"".join(pcm_chunks)
    wav_b64 = base64.b64encode(pcm24k_to_wav(pcm_all, sample_rate=24000)).decode("ascii") if pcm_all else ""

    if not reply_text and not wav_b64:
        logger.warning("Gemini Live returned empty response (in_transcripts=%d, out_transcripts=%d, pcm_chunks=%d)", len(in_transcripts), len(out_transcripts), len(pcm_chunks))
        return {"ok": False, "error": "Gemini Live returned empty response"}

    return {
        "ok": True,
        "provider": "gemini_live",
        "model": live_model,
        "user_transcript": user_transcript or user_text,
        "reply_text": reply_text,
        "audio_wav_b64": wav_b64,
        "audio_bytes": len(pcm_all),
    }


def run_gemini_live_turn(
    system_instruction: str,
    context_prompt: str,
    user_text: str = "",
    audio_pcm16_b64: str = "",
    history: Optional[List[Dict[str, Any]]] = None,
    voice_name: str = DEFAULT_GEMINI_VOICE,
    timeout_sec: float = 22.0,
) -> Dict[str, Any]:
    """Synchronous wrapper executing a single Gemini Live Bidi audio/text turn safely."""
    exhausted, reason = is_gemini_quota_exhausted()
    if exhausted:
        return {"ok": False, "error": reason, "quota_exhausted": True}

    api_key = getattr(settings, "GEMINI_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "error": "GEMINI_API_KEY is not configured."}
    live_model = getattr(settings, "GEMINI_LIVE_MODEL", DEFAULT_GEMINI_LIVE_MODEL).strip() or DEFAULT_GEMINI_LIVE_MODEL

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(
            _bidi_live_turn_async(
                api_key=api_key,
                live_model=live_model,
                system_instruction=system_instruction,
                context_prompt=context_prompt,
                user_text=user_text,
                audio_pcm16_b64=audio_pcm16_b64,
                history=history,
                voice_name=voice_name,
                timeout_sec=timeout_sec,
            )
        )
    except Exception as exc:
        if _looks_like_quota_error(exc):
            mark_gemini_quota_exhausted("Gemini Live quota reached — text-only mode active.")
            return {"ok": False, "error": "Gemini quota exceeded", "quota_exhausted": True}
        logger.warning("Gemini Live turn failed: %s", exc)
        return {"ok": False, "error": str(exc)[:180]}
    finally:
        loop.close()
