"""
Strands Decider 2B Client for KI.AI.

Implements the official tool-selection decision pattern using Strands Decider 2B
(/v1/systemone API) to route user intent to the appropriate KI.AI capability:
- posture_analysis
- session_planning
- yoga_coaching

Records confidence scores, probability distributions, inference latency,
and enforces strict outcome validation (ACCEPTED, LOW_CONFIDENCE, REJECTED, UNAVAILABLE).
"""

import json
import logging
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

import requests

try:
    from strands_decider.schema import (
        ChoiceAnswer,
        ChoiceQuestion,
        SystemOneRequest,
        SystemOneResponse,
    )
    HAS_STRANDS_DECIDER_SCHEMA = True
except ImportError:
    HAS_STRANDS_DECIDER_SCHEMA = False

    @dataclass
    class ChoiceQuestion:  # type: ignore[no-redef]
        type: str = "choice"
        instructions: str = ""
        criteria: Dict[str, str] = field(default_factory=dict)

    @dataclass
    class ChoiceAnswer:  # type: ignore[no-redef]
        choice: Optional[str] = None
        confidence: float = 0.0
        probabilities: Dict[str, float] = field(default_factory=dict)

    @dataclass
    class SystemOneRequest:  # type: ignore[no-redef]
        state: Dict[str, Any] = field(default_factory=dict)
        questions: Dict[str, ChoiceQuestion] = field(default_factory=dict)
        model: str = ""

        def model_dump(self) -> Dict[str, Any]:
            return asdict(self)

        def dict(self) -> Dict[str, Any]:
            return asdict(self)

    @dataclass
    class SystemOneResponse:  # type: ignore[no-redef]
        answers: Dict[str, Any] = field(default_factory=dict)
        model: str = ""

from config.settings import (
    STRANDS_DECIDER_CONFIDENCE_THRESHOLD,
    STRANDS_DECIDER_MODEL,
    STRANDS_DECIDER_TIMEOUT_SECONDS,
    STRANDS_DECIDER_URL,
)

logger = logging.getLogger(__name__)


class DecisionOutcome(str, Enum):
    ACCEPTED = "ACCEPTED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    REJECTED = "REJECTED"
    UNAVAILABLE = "UNAVAILABLE"
    SAFETY_INTERCEPT = "SAFETY_INTERCEPT"


# Fixed, whitelisted actions permitted for Decider 2B selection
VALID_ACTIONS: Set[str] = {
    "posture_analysis",
    "session_planning",
    "yoga_coaching",
}

# Rich criteria mapping provided to Decider 2B
ACTION_CRITERIA: Dict[str, str] = {
    "posture_analysis": (
        "Real-time posture assessment, joint angle checks, landmark tracking, "
        "alignment feedback, physical form correction, or biomechanical stability evaluation."
    ),
    "session_planning": (
        "Session roadmap, workout flow, routine sequence, next pose recommendations, "
        "difficulty adjustment, duration pacing, or practice progression."
    ),
    "yoga_coaching": (
        "Technique explanation, breathing guidance (pranayama), mindfulness, philosophy, "
        "verbal encouragement, anatomical cues, or conversational yoga instruction."
    ),
}

DECISION_QUESTION_ID = "action"
DECISION_INSTRUCTIONS = (
    "Select the single most appropriate action for the KI.AI Yoga Teacher system to execute "
    "based on the user's intent, current practice state, and biometrics."
)


@dataclass
class DecisionResult:
    """Structured decision output from Strands Decider 2B."""
    action: str
    outcome: str
    confidence: float
    probabilities: Dict[str, float] = field(default_factory=dict)
    latency_ms: float = 0.0
    raw_choice: Optional[str] = None
    error_message: Optional[str] = None
    model_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action,
            "outcome": self.outcome,
            "confidence": round(self.confidence, 4),
            "probabilities": {k: round(v, 4) for k, v in self.probabilities.items()},
            "latency_ms": round(self.latency_ms, 2),
            "raw_choice": self.raw_choice,
            "error_message": self.error_message,
            "model_id": self.model_id,
        }


class StrandsDeciderClient:
    """
    Client for interacting with the Strands Decider 2B System-1 inference endpoint.
    """

    def __init__(
        self,
        base_url: str = STRANDS_DECIDER_URL,
        model: str = STRANDS_DECIDER_MODEL,
        confidence_threshold: float = STRANDS_DECIDER_CONFIDENCE_THRESHOLD,
        timeout: float = STRANDS_DECIDER_TIMEOUT_SECONDS,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.confidence_threshold = confidence_threshold
        self.timeout = timeout

    def build_choice_question(self) -> ChoiceQuestion:
        """Constructs the typed ChoiceQuestion definition."""
        return ChoiceQuestion(
            type="choice",
            instructions=DECISION_INSTRUCTIONS,
            criteria=ACTION_CRITERIA,
        )

    def build_system_one_request(
        self,
        user_message: str,
        session_context: Optional[Dict[str, Any]] = None,
    ) -> SystemOneRequest:
        """
        Builds a typed SystemOneRequest for Strands Decider 2B.
        Sanitizes and includes real-time session state in the request state dict.
        """
        context_state: Dict[str, Any] = {
            "user_intent": user_message,
            "system": "KI.AI Personal AI Yoga Teacher",
        }
        if session_context:
            context_state["current_pose"] = session_context.get("current_pose", "None")
            context_state["session_state"] = session_context.get("session_state", "active")
            context_state["hold_seconds"] = session_context.get("hold_seconds", 0)
            context_state["user_level"] = session_context.get("user_level", "intermediate")
            if "stability_score" in session_context:
                context_state["stability_score"] = session_context["stability_score"]

        return SystemOneRequest(
            state=context_state,
            questions={DECISION_QUESTION_ID: self.build_choice_question()},
            model=self.model,
        )

    def decide(
        self,
        user_message: str,
        session_context: Optional[Dict[str, Any]] = None,
    ) -> DecisionResult:
        """
        Sends user message and practice state to Strands Decider 2B for action selection.
        Enforces strict confidence thresholding and choice validation.
        """
        request_obj = self.build_system_one_request(user_message, session_context)
        payload = request_obj.model_dump() if hasattr(request_obj, "model_dump") else request_obj.dict()

        endpoint_url = f"{self.base_url}/v1/systemone"
        start_time = time.perf_counter()

        try:
            response = requests.post(
                endpoint_url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=self.timeout,
            )
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0

            if response.status_code != 200:
                logger.warning(
                    "Strands Decider returned non-200 status %d: %s",
                    response.status_code,
                    response.text[:200],
                )
                return DecisionResult(
                    action="yoga_coaching",
                    outcome=DecisionOutcome.UNAVAILABLE.value,
                    confidence=0.0,
                    latency_ms=elapsed_ms,
                    error_message=f"HTTP {response.status_code}: {response.text[:120]}",
                    model_id=self.model,
                )

            data = response.json()
            return self.parse_and_validate_response(data, elapsed_ms)

        except requests.exceptions.RequestException as exc:
            elapsed_ms = (time.perf_counter() - start_time) * 1000.0
            logger.info("Strands Decider 2B service unavailable (%s): using fallback", exc)
            return DecisionResult(
                action="yoga_coaching",
                outcome=DecisionOutcome.UNAVAILABLE.value,
                confidence=0.0,
                latency_ms=elapsed_ms,
                error_message=str(exc),
                model_id=self.model,
            )

    def parse_and_validate_response(
        self,
        response_data: Dict[str, Any],
        latency_ms: float,
    ) -> DecisionResult:
        """
        Parses Decider response and validates the selected action against valid choices
        and confidence thresholds.
        """
        answers = response_data.get("answers", {})
        action_answer = answers.get(DECISION_QUESTION_ID)

        if not action_answer:
            return DecisionResult(
                action="yoga_coaching",
                outcome=DecisionOutcome.REJECTED.value,
                confidence=0.0,
                latency_ms=latency_ms,
                error_message=f"Missing '{DECISION_QUESTION_ID}' in answers payload.",
                model_id=response_data.get("model", self.model),
            )

        # Handle both dict and Pydantic object forms
        if isinstance(action_answer, dict):
            choice = action_answer.get("choice")
            confidence = float(action_answer.get("confidence", 0.0))
            probabilities = action_answer.get("probabilities", {})
        else:
            choice = getattr(action_answer, "choice", None)
            confidence = float(getattr(action_answer, "confidence", 0.0))
            probabilities = getattr(action_answer, "probabilities", {})

        if not isinstance(probabilities, dict):
            probabilities = {}

        # 1. Action Whitelist Validation
        if choice not in VALID_ACTIONS:
            logger.warning("Decider returned invalid choice '%s' not in %s", choice, VALID_ACTIONS)
            return DecisionResult(
                action="yoga_coaching",
                outcome=DecisionOutcome.REJECTED.value,
                confidence=confidence,
                probabilities=probabilities,
                latency_ms=latency_ms,
                raw_choice=choice,
                error_message=f"Invalid action '{choice}' rejected by security policy.",
                model_id=response_data.get("model", self.model),
            )

        # 2. Confidence Threshold Validation
        if confidence < self.confidence_threshold:
            logger.info(
                "Decider choice '%s' below confidence threshold (%.2f < %.2f)",
                choice,
                confidence,
                self.confidence_threshold,
            )
            return DecisionResult(
                action=choice,
                outcome=DecisionOutcome.LOW_CONFIDENCE.value,
                confidence=confidence,
                probabilities=probabilities,
                latency_ms=latency_ms,
                raw_choice=choice,
                error_message=f"Confidence {confidence:.2f} below threshold {self.confidence_threshold:.2f}",
                model_id=response_data.get("model", self.model),
            )

        # 3. Accepted
        return DecisionResult(
            action=choice,
            outcome=DecisionOutcome.ACCEPTED.value,
            confidence=confidence,
            probabilities=probabilities,
            latency_ms=latency_ms,
            raw_choice=choice,
            model_id=response_data.get("model", self.model),
        )
