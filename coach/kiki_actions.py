"""
Validated Website Action Allowlist & Function-Calling Schema for Gemini KIKI.
Enforces strict safety constraints:
- Never permits arbitrary SQL, shell commands, URL redirects, or admin escalation.
- Only allows approved UI views, pose lookups against real catalog data, and practice controls.
- Sensitive/destructive actions (ending an active practice session early) require confirmation.
"""

import re
from typing import Any, Dict, List, Optional

ALLOWED_NAV_VIEWS = frozenset({
    "home",
    "library",
    "programs",
    "progress",
    "teachers",
    "messages",
    "profile",
    "session-intro",
})

ALLOWED_DIFFICULTIES = frozenset({"Beginner", "Intermediate", "Advanced"})
ALLOWED_PRACTICE_COMMANDS = frozenset({"pause", "resume", "skip", "explain_pose"})
CONFIRM_REQUIRED_ACTIONS = frozenset({"end_session"})

KIKI_FUNCTION_DECLARATIONS: List[Dict[str, Any]] = [
    {
        "name": "navigate",
        "description": "Navigate the authenticated user to an approved KI.AI page.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "view": {
                    "type": "STRING",
                    "enum": sorted(ALLOWED_NAV_VIEWS),
                }
            },
            "required": ["view"],
        },
    },
    {
        "name": "start_today_session",
        "description": "Open and start today's recommended AI yoga session.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "start_surya_namaskar",
        "description": "Start the 12-step Surya Namaskar (Sun Salutation) guided flow.",
        "parameters": {"type": "OBJECT", "properties": {}},
    },
    {
        "name": "filter_poses",
        "description": "Open the Pose Library filtered by difficulty or search keyword.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "difficulty": {"type": "STRING", "enum": ["Beginner", "Intermediate", "Advanced", ""]},
                "query": {"type": "STRING"},
            },
        },
    },
    {
        "name": "open_pose",
        "description": "Open a verified yoga pose guide from the database.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"pose_name": {"type": "STRING"}},
            "required": ["pose_name"],
        },
    },
    {
        "name": "practice_control",
        "description": "Pause, resume, skip, or explain the current pose during Practice Studio.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "command": {"type": "STRING", "enum": ["pause", "resume", "skip", "explain_pose"]}
            },
            "required": ["command"],
        },
    },
    {
        "name": "end_session",
        "description": "End the active yoga practice session after explicit user confirmation.",
        "parameters": {
            "type": "OBJECT",
            "properties": {"confirmed": {"type": "BOOLEAN"}},
        },
    },
]

_CONFIRM_RE = re.compile(r"\b(yes|confirm|sure|please end|yes end|end it now|go ahead)\b", re.I)


def validate_kiki_action(
    action: Dict[str, Any],
    catalog_poses: Optional[List[Dict[str, Any]]] = None,
    confirmed: bool = False,
) -> Optional[Dict[str, Any]]:
    """Validates an action dict against the strict website allowlist."""
    if not isinstance(action, dict):
        return None
    name = str(action.get("type") or action.get("name") or "").strip().lower()
    args = action.get("args") if isinstance(action.get("args"), dict) else action

    if name == "navigate":
        view = str(args.get("view") or "").strip().lower()
        if view in ALLOWED_NAV_VIEWS:
            return {"type": "navigate", "view": view, "requires_confirmation": False}
        return None

    if name in {"start_today_session", "start_surya_namaskar"}:
        return {"type": name, "requires_confirmation": False}

    if name == "filter_poses":
        diff = str(args.get("difficulty") or "").strip().title()
        if diff not in ALLOWED_DIFFICULTIES:
            diff = ""
        query = re.sub(r"[^A-Za-z0-9 \-]", "", str(args.get("query") or ""))[:40].strip()
        return {"type": "filter_poses", "difficulty": diff, "query": query, "requires_confirmation": False}

    if name == "open_pose":
        target = str(args.get("pose_name") or "").strip().lower()
        if not target or not catalog_poses:
            return None
        for p in catalog_poses:
            pname = str(p.get("name") or "").strip()
            psans = str(p.get("sanskrit_name") or "").strip()
            if pname.lower() == target or psans.lower() == target or target in pname.lower():
                return {
                    "type": "open_pose",
                    "pose_id": int(p["id"]),
                    "pose_name": pname,
                    "requires_confirmation": False,
                }
        return None

    if name == "practice_control":
        cmd = str(args.get("command") or "").strip().lower()
        if cmd in ALLOWED_PRACTICE_COMMANDS:
            return {"type": "practice_control", "command": cmd, "requires_confirmation": False}
        return None

    if name == "end_session":
        is_conf = bool(confirmed or args.get("confirmed"))
        return {
            "type": "end_session",
            "requires_confirmation": not is_conf,
            "confirmed": is_conf,
            "confirmation_prompt": "Would you like me to end your current yoga session now?",
        }

    return None


def extract_validated_kiki_actions(
    user_text: str,
    catalog_poses: Optional[List[Dict[str, Any]]] = None,
    current_page: str = "home",
    confirmed: bool = False,
) -> List[Dict[str, Any]]:
    """
    Matches natural user requests to strictly validated, safe website actions.
    Never extracts admin, shell, URL, or database mutations.
    """
    txt = (user_text or "").strip().lower()
    if not txt:
        return []
    is_confirmed = bool(confirmed or _CONFIRM_RE.search(txt))
    candidates: List[Dict[str, Any]] = []

    # Practice session lifecycle controls
    if any(p in txt for p in ("end my session", "end the session", "stop my session", "finish my session", "quit session")):
        candidates.append({"type": "end_session", "confirmed": is_confirmed})
    elif any(p in txt for p in ("pause my session", "pause session", "pause practice", "pause this pose")):
        candidates.append({"type": "practice_control", "command": "pause"})
    elif any(p in txt for p in ("resume my session", "resume session", "resume practice", "continue session")):
        candidates.append({"type": "practice_control", "command": "resume"})
    elif any(p in txt for p in ("skip this pose", "skip pose", "next pose", "skip exercise")):
        candidates.append({"type": "practice_control", "command": "skip"})
    elif any(p in txt for p in ("explain this pose", "explain the pose", "pose details", "how do i do this pose")):
        candidates.append({"type": "practice_control", "command": "explain_pose"})

    # Practice / Session launch
    elif any(p in txt for p in ("surya namaskar", "suryanamaskar", "sun salutation")):
        candidates.append({"type": "start_surya_namaskar"})
    elif any(p in txt for p in ("start today", "start my session", "begin today", "start practice", "today's yoga session", "today's session")):
        candidates.append({"type": "start_today_session"})

    # Poses / Library / Filter
    elif any(p in txt for p in ("beginner yoga pose", "beginner pose", "show beginner")):
        candidates.append({"type": "filter_poses", "difficulty": "Beginner", "query": ""})
    elif any(p in txt for p in ("intermediate yoga pose", "intermediate pose", "show intermediate")):
        candidates.append({"type": "filter_poses", "difficulty": "Intermediate", "query": ""})
    elif any(p in txt for p in ("advanced yoga pose", "advanced pose", "show advanced")):
        candidates.append({"type": "filter_poses", "difficulty": "Advanced", "query": ""})

    # Named navigation targets (strict allowlist)
    elif any(p in txt for p in ("my dashboard", "open dashboard", "go home", "overview")):
        candidates.append({"type": "navigate", "view": "home"})
    elif any(p in txt for p in ("yoga progress", "my progress", "previous practice", "my history", "show progress")):
        candidates.append({"type": "navigate", "view": "progress"})
    elif any(p in txt for p in ("find a yoga teacher", "yoga teacher", "find teacher", "show teachers", "appointment")):
        candidates.append({"type": "navigate", "view": "teachers"})
    elif any(p in txt for p in ("show programs", "open programs", "learning level")):
        candidates.append({"type": "navigate", "view": "programs"})
    elif any(p in txt for p in ("my messages", "open messages", "teacher chat")):
        candidates.append({"type": "navigate", "view": "messages"})
    elif any(p in txt for p in ("open settings", "my profile", "account settings")):
        candidates.append({"type": "navigate", "view": "profile"})
    elif any(p in txt for p in ("yoga library", "pose library", "explore poses")):
        candidates.append({"type": "navigate", "view": "library"})

    # Catalog pose opening (strict match against real database catalog)
    if not candidates and catalog_poses and any(w in txt for w in ("open ", "show ", "practice ", "go to ")):
        for p in catalog_poses:
            pname = str(p.get("name") or "").strip().lower()
            base = pname.split("(")[0].strip()
            if (pname and pname in txt) or (base and len(base) >= 4 and base in txt):
                candidates.append({"type": "open_pose", "pose_name": p["name"]})
                break

    validated: List[Dict[str, Any]] = []
    for c in candidates[:2]:
        v = validate_kiki_action(c, catalog_poses=catalog_poses, confirmed=is_confirmed)
        if v:
            validated.append(v)
    return validated
