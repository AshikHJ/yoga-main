"""
KI.AI Strands Decider 2B & Amazon Bedrock Integration Package.

Provides:
- StrandsDeciderClient: Real-time System-1 tool selection via Strands Decider 2B (/v1/systemone)
- BedrockYogaCoach: Grounded generative instruction via Amazon Bedrock (privacy-safe, frames local)
- YogaAgentOrchestrator: Multi-stage pipeline with hard physical safety guardrail
- evaluate_safety: Pain & injury interceptor triggering PAUSE_AND_REST
"""

from decider.bedrock_coach import BedrockYogaCoach
from decider.decider_client import (
    ACTION_CRITERIA,
    DecisionOutcome,
    DecisionResult,
    StrandsDeciderClient,
    VALID_ACTIONS,
)
from decider.orchestrator import YogaAgentOrchestrator
from decider.safety import SafetyEvaluation, evaluate_safety

__all__ = [
    "StrandsDeciderClient",
    "BedrockYogaCoach",
    "YogaAgentOrchestrator",
    "evaluate_safety",
    "SafetyEvaluation",
    "DecisionResult",
    "DecisionOutcome",
    "VALID_ACTIONS",
    "ACTION_CRITERIA",
]
