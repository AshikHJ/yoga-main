"""
Tests for Strands Decider 2B & Amazon Bedrock Integration (AWS Hackathon).

Validates:
1. Physical safety health layer (PAUSE_AND_REST non-negotiable intercept).
2. Strands Decider 2B tool-selection decision pattern & strict outcome validation
   (ACCEPTED, LOW_CONFIDENCE, REJECTED, UNAVAILABLE).
3. Genuine execution path branching (posture_analysis, session_planning, yoga_coaching).
4. Amazon Bedrock grounded prompt construction, Converse API handling, and graceful offline fallback.
5. Flask API endpoint POST /api/agent/decide (input validation, rate/length limits, session grounding).
"""

from unittest.mock import MagicMock, patch

import pytest
import requests
from botocore.exceptions import ClientError, NoCredentialsError

from decider.bedrock_coach import BedrockYogaCoach
from decider.decider_client import (
    ACTION_CRITERIA,
    DecisionOutcome,
    DecisionResult,
    StrandsDeciderClient,
    VALID_ACTIONS,
)
from decider.orchestrator import YogaAgentOrchestrator
from decider.safety import DEFAULT_REST_GUIDANCE, evaluate_safety
from web_app import app, db


# ==============================================================================
# 1. Physical Safety Guardrail Tests
# ==============================================================================

class TestSafetyGuardrail:
    """Verifies that pain and injury signals are intercepted immediately."""

    @pytest.mark.parametrize(
        "pain_phrase,keyword",
        [
            ("Ouch, my knee hurts when I bend it", "hurts"),
            ("I feel sharp pain in my lower back", "sharp pain"),
            ("I think I injured my hamstring", "injured"),
            ("I strained my neck looking up", "strained"),
            ("I sprained my ankle yesterday", "sprained"),
            ("I pulled a muscle in warrior pose", "pulled a muscle"),
            ("I tweaked my shoulder", "tweaked"),
            ("I feel dizzy and lightheaded", "dizzy"),
            ("I have nausea right now", "nausea"),
            ("There is a pinched nerve in my spine", "pinched nerve"),
        ],
    )
    def test_pain_keywords_trigger_pause_and_rest(self, pain_phrase, keyword):
        eval_result = evaluate_safety(pain_phrase)
        assert eval_result.is_safe is False
        assert eval_result.action == "PAUSE_AND_REST"
        assert keyword in eval_result.trigger_keyword.lower()
        assert eval_result.guidance == DEFAULT_REST_GUIDANCE

    def test_benign_yoga_questions_pass_safety(self):
        safe_phrases = [
            "How do I improve my balance in Tree Pose?",
            "What pose comes next in the sequence?",
            "Can you check my left knee angle?",
            "Focus on deep ujjayi breathing",
            "I want a challenging 20-minute flow",
        ]
        for phrase in safe_phrases:
            res = evaluate_safety(phrase)
            assert res.is_safe is True
            assert res.action is None

    def test_session_context_pain_flag_triggers_safety(self):
        res = evaluate_safety("I want to continue", session_context={"pain_reported": True})
        assert res.is_safe is False
        assert res.action == "PAUSE_AND_REST"


# ==============================================================================
# 2. Strands Decider 2B Client Tests
# ==============================================================================

class TestStrandsDeciderClient:
    """Validates the Decider 2B request building, API calling, and strict validation."""

    def test_whitelisted_actions_and_criteria_defined(self):
        assert VALID_ACTIONS == {"posture_analysis", "session_planning", "yoga_coaching"}
        for action in VALID_ACTIONS:
            assert action in ACTION_CRITERIA
            assert len(ACTION_CRITERIA[action]) > 20

    def test_build_system_one_request_structure(self):
        client = StrandsDeciderClient()
        req = client.build_system_one_request(
            user_message="Check my hip alignment",
            session_context={"current_pose": "Warrior I", "hold_seconds": 12.5},
        )
        assert req.state["user_intent"] == "Check my hip alignment"
        assert req.state["current_pose"] == "Warrior I"
        assert req.state["hold_seconds"] == 12.5
        assert "action" in req.questions
        assert req.questions["action"].type == "choice"

    @patch("requests.post")
    def test_decide_accepted_high_confidence(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "model": "StrandsAgents/strands-decider-2B-qwen3.5-v1-2610",
            "answers": {
                "action": {
                    "type": "choice",
                    "choice": "posture_analysis",
                    "confidence": 0.94,
                    "probabilities": {
                        "posture_analysis": 0.94,
                        "yoga_coaching": 0.04,
                        "session_planning": 0.02,
                    },
                }
            },
        }
        mock_post.return_value = mock_resp

        client = StrandsDeciderClient(confidence_threshold=0.60)
        res = client.decide("Is my back knee straight?")

        assert res.outcome == DecisionOutcome.ACCEPTED.value
        assert res.action == "posture_analysis"
        assert res.confidence == 0.94
        assert res.probabilities["posture_analysis"] == 0.94
        assert res.latency_ms > 0

    @patch("requests.post")
    def test_decide_low_confidence(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "model": "StrandsAgents/strands-decider-2B-qwen3.5-v1-2610",
            "answers": {
                "action": {
                    "type": "choice",
                    "choice": "session_planning",
                    "confidence": 0.42,
                    "probabilities": {"session_planning": 0.42, "yoga_coaching": 0.38, "posture_analysis": 0.20},
                }
            },
        }
        mock_post.return_value = mock_resp

        client = StrandsDeciderClient(confidence_threshold=0.60)
        res = client.decide("Maybe something else?")

        assert res.outcome == DecisionOutcome.LOW_CONFIDENCE.value
        assert res.action == "session_planning"
        assert res.confidence == 0.42

    @patch("requests.post")
    def test_decide_rejected_invalid_action(self, mock_post):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "model": "StrandsAgents/strands-decider-2B-qwen3.5-v1-2610",
            "answers": {
                "action": {
                    "type": "choice",
                    "choice": "unauthorized_command_execution",
                    "confidence": 0.99,
                    "probabilities": {},
                }
            },
        }
        mock_post.return_value = mock_resp

        client = StrandsDeciderClient()
        res = client.decide("Run shell script")

        assert res.outcome == DecisionOutcome.REJECTED.value
        assert res.action == "yoga_coaching"  # safe fallback
        assert "rejected by security policy" in res.error_message

    @patch("requests.post", side_effect=requests.exceptions.ConnectionError("Connection refused"))
    def test_decide_service_unavailable(self, mock_post):
        client = StrandsDeciderClient()
        res = client.decide("Hello coach")

        assert res.outcome == DecisionOutcome.UNAVAILABLE.value
        assert res.action == "yoga_coaching"
        assert "Connection refused" in res.error_message


# ==============================================================================
# 3. Amazon Bedrock Yoga Coach Tests
# ==============================================================================

class TestBedrockYogaCoach:
    """Validates prompt construction, privacy safeguards, and Converse API interaction."""

    def test_prompt_construction_privacy_preservation(self):
        coach = BedrockYogaCoach()
        prompt, summary = coach.build_grounded_prompt(
            user_message="How do I breathe in this pose?",
            session_context={
                "current_pose": "Warrior II",
                "hold_seconds": 18.0,
                "stability_score": 92.5,
                "joint_angles": {"left_knee": 94.2, "torso_inclination": 3.1},
                "raw_camera_frame": b"\xff\xd8\xff...",  # Simulation of raw camera bytes
            },
        )
        assert "Warrior II" in prompt
        assert "18.0" in prompt
        assert "94.2" in prompt
        # Crucial privacy assertion: raw camera bytes are excluded
        assert "raw_camera_frame" not in summary
        assert "raw_camera_frame" not in prompt

    def test_converse_api_success(self):
        coach = BedrockYogaCoach()
        mock_client = MagicMock()
        mock_client.converse.return_value = {
            "output": {
                "message": {
                    "content": [{"text": "Ground into your front heel and expand your chest outward with ease."}]
                }
            },
            "usage": {"inputTokens": 45, "outputTokens": 18},
        }
        coach._client = mock_client
        coach._client_init_attempted = True

        res = coach.generate_guidance("Give me a tip", {"current_pose": "Warrior II"})
        assert res["provider"] == "bedrock"
        assert "Ground into your front heel" in res["text"]
        assert res["latency_ms"] >= 0

    def test_converse_api_error_triggers_grounded_fallback(self):
        coach = BedrockYogaCoach()
        mock_client = MagicMock()
        mock_client.converse.side_effect = NoCredentialsError()
        coach._client = mock_client
        coach._client_init_attempted = True

        res = coach.generate_guidance("Help with balance", {"current_pose": "Tree Pose"})
        assert res["provider"] == "local_grounded_fallback"
        assert "Tree Pose" in res["text"]
        assert "drishti" in res["text"] or "balance" in res["text"].lower()
        assert "Bedrock fallback active" in res["notice"]


# ==============================================================================
# 4. Orchestrator Branching & Execution Tests
# ==============================================================================

class TestYogaAgentOrchestrator:
    """Verifies that Decider 2B choices genuinely trigger distinct execution paths."""

    def test_safety_intercept_bypasses_decider_and_bedrock(self):
        mock_decider = MagicMock()
        mock_bedrock = MagicMock()
        orchestrator = YogaAgentOrchestrator(decider_client=mock_decider, bedrock_coach=mock_bedrock)

        res = orchestrator.process("My knee is in severe pain")

        assert res["action"] == "PAUSE_AND_REST"
        assert res["outcome"] == DecisionOutcome.SAFETY_INTERCEPT.value
        assert res["safety"]["is_safe"] is False
        assert mock_decider.decide.called is False
        assert mock_bedrock.generate_guidance.called is False

    def test_execution_path_posture_analysis(self):
        mock_decider = MagicMock()
        mock_decider.decide.return_value = DecisionResult(
            action="posture_analysis",
            outcome=DecisionOutcome.ACCEPTED.value,
            confidence=0.95,
            probabilities={"posture_analysis": 0.95},
            latency_ms=15.0,
        )
        orchestrator = YogaAgentOrchestrator(decider_client=mock_decider, db=db)

        context = {
            "current_pose": "Tree Pose",
            "joint_angles": {"left_knee": 85.0, "torso": 5.0},
        }
        res = orchestrator.process("Am I bending my knee correctly?", context)

        assert res["action"] == "posture_analysis"
        assert res["outcome"] == DecisionOutcome.ACCEPTED.value
        assert res["execution"]["tool"] == "posture_analysis"
        assert res["execution"]["pose_name"] == "Tree Pose"
        assert "feedback_messages" in res["execution"]

    def test_execution_path_session_planning(self):
        mock_decider = MagicMock()
        mock_decider.decide.return_value = DecisionResult(
            action="session_planning",
            outcome=DecisionOutcome.ACCEPTED.value,
            confidence=0.91,
            probabilities={"session_planning": 0.91},
            latency_ms=18.0,
        )
        orchestrator = YogaAgentOrchestrator(decider_client=mock_decider, db=db)

        res = orchestrator.process("What pose should I do next?", {"current_pose": "Warrior II"})

        assert res["action"] == "session_planning"
        assert res["outcome"] == DecisionOutcome.ACCEPTED.value
        assert res["execution"]["tool"] == "session_planning"
        assert len(res["execution"]["next_poses"]) > 0

    def test_execution_path_yoga_coaching(self):
        mock_decider = MagicMock()
        mock_decider.decide.return_value = DecisionResult(
            action="yoga_coaching",
            outcome=DecisionOutcome.ACCEPTED.value,
            confidence=0.88,
            probabilities={"yoga_coaching": 0.88},
            latency_ms=20.0,
        )
        mock_bedrock = MagicMock()
        mock_bedrock.generate_guidance.return_value = {
            "text": "Inhale deeply, creating length through the spine.",
            "provider": "bedrock",
            "model_id": "anthropic.claude-3-5-sonnet-20241022-v2:0",
            "latency_ms": 110.0,
        }
        orchestrator = YogaAgentOrchestrator(decider_client=mock_decider, bedrock_coach=mock_bedrock)

        res = orchestrator.process("Give me breathing advice")

        assert res["action"] == "yoga_coaching"
        assert res["execution"]["tool"] == "yoga_coaching"
        assert "Inhale deeply" in res["execution"]["guidance"]

    def test_low_confidence_applies_fallback_with_transparent_reporting(self):
        mock_decider = MagicMock()
        mock_decider.decide.return_value = DecisionResult(
            action="posture_analysis",
            outcome=DecisionOutcome.LOW_CONFIDENCE.value,
            confidence=0.45,
            probabilities={"posture_analysis": 0.45, "yoga_coaching": 0.40},
            latency_ms=25.0,
        )
        orchestrator = YogaAgentOrchestrator(decider_client=mock_decider)

        res = orchestrator.process("Is my form okay?")

        assert res["outcome"] == DecisionOutcome.LOW_CONFIDENCE.value
        assert res["fallback_applied"] is True
        assert res["action"] == "posture_analysis"
        assert res["decider"]["confidence"] == 0.45


# ==============================================================================
# 5. Flask Route POST /api/agent/decide Tests
# ==============================================================================

class TestAgentDecideEndpoint:
    """Verifies HTTP status codes, payload validation, and responses of /api/agent/decide."""

    @pytest.fixture
    def client(self):
        import secrets
        from web_app import db
        app.config["TESTING"] = True
        email = f"decider_{secrets.token_hex(4)}@ki-test.local"
        ok, _, u = db.register_user(
            name="Decider User",
            email=email,
            password="StrongDecider!99",
            terms_accepted=True,
        )
        assert ok and u is not None
        uid = u["id"]
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user_id"] = uid
            try:
                yield client
            finally:
                db.delete_user_account(uid)

    def test_reject_non_json(self, client):
        resp = client.post("/api/agent/decide", data="not json", content_type="text/plain")
        assert resp.status_code == 400
        data = resp.get_json()
        assert data["status"] == "error"

    def test_reject_empty_message(self, client):
        resp = client.post("/api/agent/decide", json={"message": "   "})
        assert resp.status_code == 400
        data = resp.get_json()
        assert "message" in data["message"].lower()

    def test_reject_oversized_message(self, client):
        long_msg = "yoga " * 300  # 1500 chars > 1000 limit
        resp = client.post("/api/agent/decide", json={"message": long_msg})
        assert resp.status_code == 400
        data = resp.get_json()
        assert "exceeds maximum allowed length" in data["message"]

    def test_safety_intercept_endpoint(self, client):
        resp = client.post("/api/agent/decide", json={"message": "My hamstring hurts badly"})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["action"] == "PAUSE_AND_REST"
        assert data["outcome"] == DecisionOutcome.SAFETY_INTERCEPT.value
        assert data["safety"]["is_safe"] is False
        assert "Child's Pose" in data["execution"]["instruction"]

    @patch("decider.decider_client.StrandsDeciderClient.decide")
    def test_successful_decision_flow(self, mock_decide, client):
        mock_decide.return_value = DecisionResult(
            action="yoga_coaching",
            outcome=DecisionOutcome.ACCEPTED.value,
            confidence=0.92,
            probabilities={"yoga_coaching": 0.92, "posture_analysis": 0.05, "session_planning": 0.03},
            latency_ms=12.5,
        )

        resp = client.post(
            "/api/agent/decide",
            json={
                "message": "How do I ground through my feet in Mountain Pose?",
                "context": {"current_pose": "Mountain Pose (Tadasana)"},
            },
        )
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "success"
        assert data["action"] == "yoga_coaching"
        assert data["outcome"] == DecisionOutcome.ACCEPTED.value
        assert data["confidence"] == 0.92
        assert "execution" in data
        assert "decider" in data
        assert "grounding" in data
        assert data["grounding"]["current_pose"] == "Mountain Pose (Tadasana)"
