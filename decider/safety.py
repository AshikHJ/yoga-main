"""
Safety Guardrail for KI.AI Yoga Agent.

Enforces a non-negotiable physical safety health layer.
Any mention of physical pain, injury, strain, dizziness, or sharp discomfort
immediately intercepts execution and commands PAUSE_AND_REST before invoking
any AI decider or generative model.
"""

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

PAIN_AND_INJURY_PATTERNS = [
    r"\b(hurt|hurts|hurting)\b",
    r"\b(pain|painful|sharp pain|twinge|burning pain)\b",
    r"\b(injur(y|ed|ing|ies))\b",
    r"\b(strain(ed|ing|s)?)\b",
    r"\b(sprain(ed|ing|s)?)\b",
    r"\b(pull(ed)?\s+a\s+muscle|pulled\s+muscle)\b",
    r"\b(tweak(ed)?|tweaked\s+my\b)",
    r"\b(pop(ped)?|cracking\s+pain)\b",
    r"\b(discomfort|aching|throbbing)\b",
    r"\b(dizzy|dizziness|lightheaded|vertigo)\b",
    r"\b(nausea|nauseous)\b",
    r"\b(pinched\s+nerve|numbness|tingling)\b",
    r"\b(chest\s+pain|shortness\s+of\s+breath)\b",
]

COMPILED_PAIN_REGEX = re.compile(
    "|".join(PAIN_AND_INJURY_PATTERNS),
    re.IGNORECASE
)

DEFAULT_REST_GUIDANCE = (
    "Please stop immediately, come out of the pose gently, and rest in Child's Pose (Balasana) "
    "or lie flat on your back in Savasana. Breathe slowly and evenly. Never push through pain or sharp discomfort. "
    "If severe pain, swelling, or numbness persists, please consult a healthcare professional."
)


@dataclass
class SafetyEvaluation:
    """Represents the output of the physical safety guardrail."""
    is_safe: bool
    action: Optional[str] = None
    trigger_keyword: Optional[str] = None
    reason: Optional[str] = None
    guidance: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_safe": self.is_safe,
            "action": self.action,
            "trigger_keyword": self.trigger_keyword,
            "reason": self.reason,
            "guidance": self.guidance,
        }


def evaluate_safety(
    user_message: str,
    session_context: Optional[Dict[str, Any]] = None
) -> SafetyEvaluation:
    """
    Evaluates whether a user prompt indicates pain, injury, or physical distress.
    
    Returns SafetyEvaluation with action='PAUSE_AND_REST' if unsafe, which
    CANNOT be overridden by Decider 2B or Amazon Bedrock.
    """
    if not user_message:
        return SafetyEvaluation(is_safe=True)

    match = COMPILED_PAIN_REGEX.search(user_message)
    if match:
        matched_text = match.group(0).lower()
        return SafetyEvaluation(
            is_safe=False,
            action="PAUSE_AND_REST",
            trigger_keyword=matched_text,
            reason=f"Physical distress or injury signal detected ('{matched_text}').",
            guidance=DEFAULT_REST_GUIDANCE,
        )

    # Check session_context flags if provided
    if session_context:
        if session_context.get("pain_reported") or session_context.get("force_pause"):
            return SafetyEvaluation(
                is_safe=False,
                action="PAUSE_AND_REST",
                trigger_keyword="session_pain_flag",
                reason="Active session flagged pain or safety distress.",
                guidance=DEFAULT_REST_GUIDANCE,
            )

    return SafetyEvaluation(is_safe=True)
