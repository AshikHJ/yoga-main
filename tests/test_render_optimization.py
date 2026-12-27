"""Regression tests verifying lightweight Render production packaging and lazy optional imports."""

import builtins
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_render_requirements_excludes_heavy_gpu_desktop_and_dev_packages():
    req_render = (ROOT / "requirements-render.txt").read_text(encoding="utf-8")
    req_default = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    render_yaml = (ROOT / "render.yaml").read_text(encoding="utf-8")

    forbidden = [
        "strands-decider",
        "strands-agents",
        "torch",
        "torchvision",
        "nvidia-",
        "triton",
        "PySide6",
        "mediapipe",
        "opencv-python",
        "matplotlib",
        "pandas",
        "scikit-learn",
        "boto3",
        "botocore",
        "pytest",
        "pyttsx3",
    ]
    active_lines = [
        ln.strip().lower()
        for ln in req_render.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    joined = "\n".join(active_lines)
    for pkg in forbidden:
        assert not re.search(rf"^\s*{re.escape(pkg.lower())}\b", joined, re.MULTILINE), (
            f"Heavy/non-render dependency '{pkg}' must not appear in requirements-render.txt"
        )

    assert "-r requirements-render.txt" in req_default
    assert "requirements-render.txt" in render_yaml


def test_essential_render_packages_pinned():
    req_render = (ROOT / "requirements-render.txt").read_text(encoding="utf-8")
    required = [
        "Flask==",
        "Flask-Cors==",
        "Werkzeug==",
        "gunicorn==",
        "requests==",
        "certifi==",
        "websockets==",
        "python-dotenv==",
        "psycopg2-binary==",
        "argon2-cffi==",
        "bleach==",
        "Pillow==",
        "numpy==",
    ]
    for pkg in required:
        assert pkg in req_render, f"Missing pinned production dependency prefix: {pkg}"


def test_bedrock_and_decider_degrade_gracefully_without_aws_or_strands(monkeypatch):
    from decider.bedrock_coach import BedrockYogaCoach
    from decider.decider_client import DecisionOutcome, StrandsDeciderClient
    from decider.orchestrator import YogaAgentOrchestrator

    real_import = builtins.__import__

    def blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        top = name.split(".")[0]
        if top in {"boto3", "botocore", "strands_decider"}:
            raise ImportError(f"Simulated absent optional package: {name}")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", blocked_import)

    coach = BedrockYogaCoach()
    guidance = coach.generate_guidance(
        "How do I align my spine in Tadasana?",
        {"current_pose": "Tadasana", "user_level": "Beginner", "hold_seconds": 12},
    )
    assert guidance["provider"] == "local_grounded_fallback"
    assert "Tadasana" in guidance["text"]

    client = StrandsDeciderClient(base_url="http://127.0.0.1:9")
    decision = client.decide("How do I hold Warrior II?", {"current_pose": "Warrior II"})
    assert decision.outcome == DecisionOutcome.UNAVAILABLE.value

    orch = YogaAgentOrchestrator(decider_client=client, bedrock_coach=coach)
    res_safe = orch.process("How do I align my spine?", {"current_pose": "Tadasana"})
    assert res_safe["action"] in {"posture_analysis", "session_planning", "yoga_coaching"}

    res_pain = orch.process("My knee hurts sharply", {"current_pose": "Warrior II"})
    assert res_pain["action"] == "PAUSE_AND_REST"
