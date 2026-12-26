"""
Amazon Bedrock Yoga Coach for KI.AI.

Integrates Amazon Bedrock (via boto3 / Strands Agents BedrockModel) for rich,
grounded yoga instruction.

Strict Privacy & Security Guarantee:
- Camera frames and raw video NEVER leave the local device.
- Only synthesized biomechanical measurements (joint angles, stability index, pose names)
  are passed as textual grounding context.
- Fallback to grounded local intelligence if Bedrock credentials or network are unavailable.
"""

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from config.settings import (
    AWS_REGION,
    BEDROCK_MAX_TOKENS,
    BEDROCK_MODEL_ID,
    BEDROCK_TEMPERATURE,
    BEDROCK_TIMEOUT_SECONDS,
)

logger = logging.getLogger(__name__)

BEDROCK_SYSTEM_PROMPT = (
    "You are Kiki, an empathetic, biomechanically knowledgeable AI Yoga Coach for KI.AI. "
    "You provide warm, encouraging, anatomically precise, concise instruction (2 to 3 sentences max). "
    "Focus on breath (pranayama), joint alignment, and mindful presence. "
    "Never diagnose medical conditions or give clinical advice. "
    "Always ground your guidance directly in the user's current posture metrics and practice state."
)


class BedrockYogaCoach:
    """
    Yoga coaching service powered by Amazon Bedrock with local privacy-preserving grounding.
    """

    def __init__(
        self,
        region_name: str = AWS_REGION,
        model_id: str = BEDROCK_MODEL_ID,
        max_tokens: int = BEDROCK_MAX_TOKENS,
        temperature: float = BEDROCK_TEMPERATURE,
        timeout: float = BEDROCK_TIMEOUT_SECONDS,
    ):
        self.region_name = region_name
        self.model_id = model_id
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout
        self._client: Optional[Any] = None
        self._client_init_attempted = False

    def _get_bedrock_client(self) -> Optional[Any]:
        """Lazy initializer for boto3 bedrock-runtime client with custom timeouts."""
        if self._client_init_attempted:
            return self._client

        self._client_init_attempted = True
        try:
            cfg = Config(
                connect_timeout=self.timeout,
                read_timeout=self.timeout,
                retries={"max_attempts": 1},
            )
            client = boto3.client(
                "bedrock-runtime",
                region_name=self.region_name,
                config=cfg,
            )
            self._client = client
            return self._client
        except Exception as exc:
            logger.warning("Failed to initialize Bedrock client: %s", exc)
            self._client = None
            return None

    def build_grounded_prompt(
        self,
        user_message: str,
        session_context: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        Builds a privacy-safe textual grounding prompt from biometric/session metrics.
        Never processes or includes raw image/video data.
        """
        context = session_context or {}
        pose_name = context.get("current_pose") or "General Yoga Flow"
        hold_time = context.get("hold_seconds", 0)
        user_level = context.get("user_level", "Intermediate")
        stability = context.get("stability_score")
        alignment_notes = context.get("alignment_notes", [])
        joint_angles = context.get("joint_angles", {})

        grounding_summary: Dict[str, Any] = {
            "pose_name": pose_name,
            "hold_seconds": hold_time,
            "user_level": user_level,
            "stability_score": stability,
            "alignment_notes": alignment_notes,
            "tracked_angles": list(joint_angles.keys()) if isinstance(joint_angles, dict) else [],
        }

        # Format context for model
        context_lines = [
            f"- Current Asana: {pose_name}",
            f"- Practitioner Level: {user_level}",
            f"- Pose Hold Duration: {hold_time:.1f} seconds" if isinstance(hold_time, (int, float)) else f"- Hold Duration: {hold_time}",
        ]
        if stability is not None:
            context_lines.append(f"- Biomechanical Stability Score: {stability:.1f}%")
        if alignment_notes:
            context_lines.append(f"- Active Alignment Observations: {', '.join(alignment_notes)}")
        if joint_angles and isinstance(joint_angles, dict):
            angle_str = ", ".join(f"{k}: {v:.1f}°" for k, v in list(joint_angles.items())[:4] if isinstance(v, (int, float)))
            if angle_str:
                context_lines.append(f"- Measured Key Joint Angles: {angle_str}")

        prompt = (
            f"User says / asks:\n\"{user_message}\"\n\n"
            f"Current Real-Time Biometric & Practice Context:\n"
            + "\n".join(context_lines)
            + "\n\nPlease provide immediate, helpful coaching guidance tailored to this practice state."
        )

        return prompt, grounding_summary

    def generate_guidance(
        self,
        user_message: str,
        session_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Generates grounded coaching guidance using Amazon Bedrock.
        Falls back safely to local grounded intelligence if AWS is unavailable.
        """
        prompt, grounding_summary = self.build_grounded_prompt(user_message, session_context)
        start_time = time.perf_counter()

        client = self._get_bedrock_client()
        if client is not None:
            try:
                # Use standard AWS Bedrock Converse API
                response = client.converse(
                    modelId=self.model_id,
                    messages=[
                        {
                            "role": "user",
                            "content": [{"text": prompt}],
                        }
                    ],
                    system=[{"text": BEDROCK_SYSTEM_PROMPT}],
                    inferenceConfig={
                        "maxTokens": self.max_tokens,
                        "temperature": self.temperature,
                    },
                )
                elapsed_ms = (time.perf_counter() - start_time) * 1000.0

                output_message = response.get("output", {}).get("message", {})
                content_blocks = output_message.get("content", [])
                text_response = ""
                for block in content_blocks:
                    if "text" in block:
                        text_response += block["text"]

                if text_response.strip():
                    return {
                        "text": text_response.strip(),
                        "provider": "bedrock",
                        "model_id": self.model_id,
                        "latency_ms": round(elapsed_ms, 2),
                        "grounded_context": grounding_summary,
                        "usage": response.get("usage", {}),
                    }
            except (NoCredentialsError, ClientError, BotoCoreError, Exception) as exc:
                elapsed_ms = (time.perf_counter() - start_time) * 1000.0
                logger.info("Bedrock inference unavailable (%s): activating local grounded coach", exc)
                return self._local_grounded_fallback(
                    user_message, session_context, grounding_summary, elapsed_ms, str(exc)
                )

        # Bedrock client could not be initialized (e.g. no credentials in environment)
        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        return self._local_grounded_fallback(
            user_message, session_context, grounding_summary, elapsed_ms, "No active AWS credentials"
        )

    def _local_grounded_fallback(
        self,
        user_message: str,
        session_context: Optional[Dict[str, Any]],
        grounding_summary: Dict[str, Any],
        elapsed_ms: float,
        reason: str,
    ) -> Dict[str, Any]:
        """
        Deterministic, grounded local coach response when remote Bedrock is unreachable.
        Maintains uninterrupted student practice flow.
        """
        pose = grounding_summary.get("pose_name", "your current pose")
        alignment_notes = grounding_summary.get("alignment_notes") or []
        user_lower = user_message.lower()

        if "breath" in user_lower or "breathe" in user_lower or "pranayama" in user_lower:
            text = (
                f"While holding {pose}, connect with steady Ujjayi breathing. "
                "Inhale to lengthen through the spine, and exhale to root down into your support."
            )
        elif "balance" in user_lower or "shaky" in user_lower or "wobbly" in user_lower:
            text = (
                f"To find stability in {pose}, fix your gaze (drishti) on an unmoving point on the floor ahead. "
                "Engage your core gently and soften the tension in your jaw."
            )
        elif "align" in user_lower or "form" in user_lower:
            if alignment_notes:
                text = (
                    f"Check your alignment in {pose}: {alignment_notes[0]}. "
                    "Keep your shoulders drawn down away from the ears."
                )
            else:
                text = (
                    f"In {pose}, prioritize a long, neutral spine over deep extension. "
                    "Distribute your weight evenly across the four corners of your feet."
                )
        else:
            text = (
                f"You are practicing {pose}. Maintain awareness of your breath, "
                "release tension in the shoulders, and hold with calm intention."
            )

        return {
            "text": text,
            "provider": "local_grounded_fallback",
            "model_id": "ki_ai_rule_engine",
            "latency_ms": round(elapsed_ms, 2),
            "grounded_context": grounding_summary,
            "notice": f"AWS Bedrock fallback active ({reason}). Grounded local yoga intelligence engaged.",
        }
