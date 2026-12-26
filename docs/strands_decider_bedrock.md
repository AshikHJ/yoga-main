# Strands Decider 2B & Amazon Bedrock Integration — KI.AI

This document serves as the architectural reference, developer manual, and hackathon asset for the **Strands Decider 2B** and **Amazon Bedrock** integration inside **KI.AI (Personal AI Yoga Teacher)** for the **AWS Agent Experience Hackathon**.

---

## 1. Executive Summary & Architecture

Real-time physical yoga coaching requires a hybrid cognitive architecture:
1. **Ultra-Low Latency System-1 Decision Routing (< 50ms):** When a practitioner speaks or transitions between postures, the agent must instantaneously categorize the intent without burning high-cost LLM tokens or suffering multi-second time-to-first-token delays.
2. **Deep System-2 Generative Reasoning:** For verbal cues, anatomical adjustments, and breathwork explanations, the system requires a high-empathy, biomechanically grounded foundation model via **Amazon Bedrock**.
3. **Hard Physical Safety Intercept:** Physical health cannot be delegated to an LLM's non-deterministic temperature sampling. Any physical pain, dizziness, or injury signal must trigger an unconditional `PAUSE_AND_REST` intercept.
4. **Privacy-Preserving Local Biometrics:** Camera video frames and MediaPipe landmark streams **never leave the user's local machine**. Only lightweight textual summaries of joint angles and stability indices are shared with remote services.

```mermaid
flowchart TD
    User["Practitioner Voice / Chat & Practice State"] --> SafetyCheck{"Safety Guardrail\n(Pain / Injury Filter)"}
    
    SafetyCheck -- "Pain Detected\n(hurt, pain, strain)" --> Pause["Command: PAUSE_AND_REST\nEnter Child's Pose (Balasana)\n(Bypasses all models)"]
    
    SafetyCheck -- "Safe Intent" --> Decider["Strands Decider 2B\n(System-1 Tool Router)\nPOST /v1/systemone"]
    
    Decider --> ThresholdCheck{"Confidence Check\n(Threshold >= 0.60)"}
    
    ThresholdCheck -- "High Confidence" --> RouteAction{"Selected Action"}
    ThresholdCheck -- "Low Confidence / Offline" --> FallbackRoute["Grounded Heuristic Fallback\n(Transparent outcome reporting)"]
    
    RouteAction -- "posture_analysis" --> ToolPosture["KI.AI Posture Checker\n(Joint angles, symmetry, alignment score)"]
    RouteAction -- "session_planning" --> ToolPlanner["KI.AI Session Planner\n(Adaptive routine sequencing, pacing)"]
    RouteAction -- "yoga_coaching" --> BedrockCoach["Amazon Bedrock Model\n(Grounded in real-time posture metrics)\nClaude 3.5 Sonnet / Nova"]
    
    FallbackRoute --> RouteAction
    
    ToolPosture --> ClientResponse["Unified JSON API Response\n(Latency, Probabilities, Execution Data)"]
    ToolPlanner --> ClientResponse
    BedrockCoach --> ClientResponse
    Pause --> ClientResponse
```

---

## 2. Tool-Selection Decision Pattern

The integration uses the official **Strands Decider 2B** typed decision interface with `ChoiceQuestion` and `SystemOneRequest`:

### Action Whitelist & Criteria

| Action Key | Criteria Description | Executing Engine |
| :--- | :--- | :--- |
| `posture_analysis` | Real-time posture assessment, joint angle checks, landmark tracking, alignment feedback, physical form correction, or biomechanical stability evaluation. | `PostureChecker` + local angle evaluator |
| `session_planning` | Session roadmap, workout flow, routine sequence, next pose recommendations, difficulty adjustment, duration pacing, or practice progression. | `PoseRecommender` + `SessionPlanner` |
| `yoga_coaching` | Technique explanation, breathing guidance (pranayama), mindfulness, philosophy, verbal encouragement, anatomical cues, or conversational yoga instruction. | `BedrockYogaCoach` (Amazon Bedrock) |

### Strict Outcome Enums

Every decision cycle validates the outcome into one of five states:
- `ACCEPTED`: Selected action is whitelisted AND `confidence >= STRANDS_DECIDER_CONFIDENCE_THRESHOLD` (default: 0.60).
- `LOW_CONFIDENCE`: Selected action is whitelisted BUT `confidence < 0.60`. Fallback is applied and flagged.
- `REJECTED`: Model returned an action outside the whitelisted set.
- `UNAVAILABLE`: Local Decider 2B HTTP endpoint timed out or is offline. System engages graceful deterministic intent fallback.
- `SAFETY_INTERCEPT`: Pain or injury detected; model inference bypassed entirely.

---

## 3. Serving Strands Decider 2B Locally

Strands Decider 2B runs locally on developer hardware or edge servers.

### Installation

```bash
pip install strands-decider strands-agents torch transformers accelerate
```

### Apple Silicon Mac (M1/M2/M3/M4) with MLX Acceleration

On macOS with Apple Silicon, MLX provides the highest throughput and lowest latency:

```bash
strands-decider serve StrandsAgents/strands-decider-2B-qwen3.5-v1-2610 \
  --device mlx \
  --port 8000
```

### NVIDIA CUDA or CPU Fallback

```bash
# NVIDIA GPU
strands-decider serve StrandsAgents/strands-decider-2B-qwen3.5-v1-2610 \
  --device cuda \
  --port 8000

# CPU Fallback
strands-decider serve StrandsAgents/strands-decider-2B-qwen3.5-v1-2610 \
  --device cpu \
  --port 8000
```

Verify the endpoint is responding:
```bash
curl -X POST http://localhost:8000/v1/systemone \
  -H "Content-Type: application/json" \
  -d '{
    "state": {"user_intent": "Is my right knee angle correct?"},
    "questions": {
      "action": {
        "type": "choice",
        "instructions": "Select appropriate action",
        "criteria": {
          "posture_analysis": "Angle and alignment check",
          "session_planning": "Next pose planning",
          "yoga_coaching": "Verbal coaching"
        }
      }
    }
  }'
```

---

## 4. Amazon Bedrock Configuration

The coach uses Amazon Bedrock via the AWS standard Converse API or `strands.models.bedrock.BedrockModel`.

### IAM Permissions

Ensure the AWS IAM role or credentials have:
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "bedrock:InvokeModel",
        "bedrock:Converse"
      ],
      "Resource": "arn:aws:bedrock:*::foundation-model/*"
    }
  ]
}
```

### Environment Configuration (`.env`)

```ini
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=your_access_key
AWS_SECRET_ACCESS_KEY=your_secret_key
BEDROCK_MODEL_ID=anthropic.claude-3-5-sonnet-20241022-v2:0
BEDROCK_MAX_TOKENS=400
BEDROCK_TEMPERATURE=0.3
BEDROCK_TIMEOUT_SECONDS=10.0
```

### Privacy & Grounding Protocol

- **Local Video:** Video streams from OpenCV/WebRTC are processed strictly in browser memory and local Python memory.
- **Biometric Grounding:** Only scalar features (e.g. `current_pose: "Warrior I"`, `left_knee: 94.2°`, `stability_score: 88.5%`) are formatted into the Bedrock prompt.
- **Offline Resilience:** If AWS Bedrock credentials are missing or the service is temporarily unreachable, `BedrockYogaCoach` seamlessly falls back to KI.AI's internal grounded yoga knowledge engine with zero downtime or crashed requests.

---

## 5. API Reference: `POST /api/agent/decide`

### Request

```http
POST /api/agent/decide HTTP/1.1
Content-Type: application/json

{
  "message": "Am I bending my front knee too deep in Warrior II?",
  "context": {
    "current_pose": "Warrior II (Virabhadrasana II)",
    "hold_seconds": 14.5,
    "user_level": "Intermediate",
    "joint_angles": {
      "front_knee": 82.0,
      "back_knee": 178.0,
      "torso_inclination": 2.5
    }
  }
}
```

### Successful Response (`200 OK`)

```json
{
  "status": "success",
  "action": "posture_analysis",
  "outcome": "ACCEPTED",
  "confidence": 0.9421,
  "probabilities": {
    "posture_analysis": 0.9421,
    "yoga_coaching": 0.0412,
    "session_planning": 0.0167
  },
  "latency_ms": 38.4,
  "fallback_applied": false,
  "safety": {
    "is_safe": true,
    "action": null,
    "trigger_keyword": null
  },
  "decider": {
    "action": "posture_analysis",
    "outcome": "ACCEPTED",
    "confidence": 0.9421,
    "latency_ms": 28.1,
    "model_id": "StrandsAgents/strands-decider-2B-qwen3.5-v1-2610"
  },
  "execution": {
    "tool": "posture_analysis",
    "status": "COMPLETED",
    "pose_name": "Warrior II (Virabhadrasana II)",
    "overall_score": 88.0,
    "is_valid": true,
    "feedback_messages": [
      "Good alignment in Warrior II (Virabhadrasana II). Keep your pelvis level and ribs soft."
    ],
    "joint_feedback": [
      {"joint": "front_knee", "angle": 82.0, "status": "TRACKED"},
      {"joint": "back_knee", "angle": 178.0, "status": "TRACKED"}
    ]
  },
  "grounding": {
    "current_pose": "Warrior II (Virabhadrasana II)",
    "hold_seconds": 14.5,
    "user_level": "Intermediate",
    "session_state": "active",
    "stability_score": null
  }
}
```

### Safety Intercept Response (`200 OK`)

```json
{
  "status": "success",
  "action": "PAUSE_AND_REST",
  "outcome": "SAFETY_INTERCEPT",
  "confidence": 1.0,
  "probabilities": {
    "PAUSE_AND_REST": 1.0
  },
  "latency_ms": 0.45,
  "safety": {
    "is_safe": false,
    "action": "PAUSE_AND_REST",
    "trigger_keyword": "hurts",
    "reason": "Physical distress or injury signal detected ('hurts').",
    "guidance": "Please stop immediately, come out of the pose gently, and rest in Child's Pose (Balasana) or lie flat on your back in Savasana. Breathe slowly and evenly. Never push through pain or sharp discomfort."
  },
  "decider": null,
  "execution": {
    "tool": "safety_guardrail",
    "status": "HALTED_FOR_SAFETY",
    "instruction": "Please stop immediately, come out of the pose gently, and rest in Child's Pose (Balasana)...",
    "action_required": "Enter Balasana (Child's Pose) immediately. Rest and breathe."
  }
}
```

---

## 6. Standalone Reusable Code Snippet

Developers can easily reuse this module in any multi-agent or Python yoga application:

```python
"""
Reusable standalone snippet: Strands Decider 2B + Amazon Bedrock for AI Coaching.
"""
from decider import StrandsDeciderClient, BedrockYogaCoach, YogaAgentOrchestrator

# Initialize the orchestrator with custom configuration
orchestrator = YogaAgentOrchestrator(
    decider_client=StrandsDeciderClient(
        base_url="http://localhost:8000",
        confidence_threshold=0.60
    ),
    bedrock_coach=BedrockYogaCoach(
        model_id="anthropic.claude-3-5-sonnet-20241022-v2:0",
        region_name="us-east-1"
    )
)

# 1. Normal Coaching Query
response = orchestrator.process(
    user_message="How do I deepen my breathing while maintaining balance?",
    session_context={
        "current_pose": "Tree Pose (Vrksasana)",
        "hold_seconds": 22.0,
        "stability_score": 91.2
    }
)
print("Decided Action:", response["action"])
print("Outcome:", response["outcome"])
print("Execution Result:", response["execution"])

# 2. Safety Intercept Query
safety_response = orchestrator.process(
    user_message="My knee hurts when I press it into the thigh",
    session_context={"current_pose": "Tree Pose"}
)
print("Safety Action:", safety_response["action"])  # 'PAUSE_AND_REST'
print("Safety Guidance:", safety_response["safety"]["guidance"])
```

---

## 7. Verification & Automated Test Suite

All components are covered by unit and integration tests:

```bash
# Run Decider & Bedrock test suite
pytest tests/test_strands_decider_bedrock.py -v

# Run entire KI.AI test suite
pytest
```

**Results:**
- `31/31` tests passed in `test_strands_decider_bedrock.py`.
- `174/174` tests passed across the entire repository.
