"""
Local Defensive OWASP & Static AST Security Audit for KI.AI.
Note: Complements (does not replace) bandit / pip-audit / external OWASP ZAP scans when deployed.
"""

import ast
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

SECRET_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{30,}"), "Hardcoded Google API Key"),
    (re.compile(r"sk-[A-Za-z0-9]{20,}"), "Hardcoded OpenAI Secret Key"),
    (re.compile(r"rzp_live_[A-Za-z0-9]{10,}"), "Hardcoded Razorpay Live Key"),
    (re.compile(r"postgres(?:ql)?://[^:\s]+:[^@\s]+@"), "Hardcoded PostgreSQL Password URI"),
]

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "backups", "private_uploads"}


def scan_python_ast(py_files):
    findings = []
    for path in py_files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            findings.append({"file": str(path), "line": exc.lineno, "severity": "MEDIUM", "issue": f"SyntaxError: {exc}"})
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id in {"eval", "exec"} and "scripts/security_audit" not in str(path):
                    findings.append({"file": str(path), "line": node.lineno, "severity": "HIGH", "issue": f"Dangerous builtin {fn.id}()"})
                if isinstance(fn, ast.Attribute) and fn.attr in {"loads", "load"}:
                    mod = getattr(fn.value, "id", "")
                    if mod == "pickle":
                        findings.append({"file": str(path), "line": node.lineno, "severity": "HIGH", "issue": "Unsafe pickle deserialization"})
                    if mod == "yaml" and not any(kw.arg == "Loader" for kw in node.keywords):
                        findings.append({"file": str(path), "line": node.lineno, "severity": "MEDIUM", "issue": "yaml.load without SafeLoader"})
                if isinstance(fn, ast.Attribute) and fn.attr in {"run", "Popen", "call"} and getattr(fn.value, "id", "") == "subprocess":
                    if any(kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True for kw in node.keywords):
                        findings.append({"file": str(path), "line": node.lineno, "severity": "HIGH", "issue": "subprocess with shell=True"})
    return findings


def scan_secrets(all_files):
    findings = []
    for path in all_files:
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix.lower() not in {".py", ".js", ".html", ".css", ".yml", ".yaml", ".env", ".json", ".md"}:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for pat, desc in SECRET_PATTERNS:
            for match in pat.finditer(text):
                if "u:p@" in match.group(0):
                    continue
                findings.append({"file": str(path), "severity": "CRITICAL", "issue": desc})
    return findings


def check_flask_runtime_headers():
    from web_app import app
    app.config["TESTING"] = True
    with app.test_client() as c:
        r = c.get("/healthz")
        required = ["Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy"]
        missing = [h for h in required if h not in r.headers]
        return {"healthz_status": r.status_code, "missing_headers": missing}


if __name__ == "__main__":
    root = Path(".")
    py_files = [p for p in root.rglob("*.py") if not any(part in SKIP_DIRS for part in p.parts)]
    all_files = [p for p in root.rglob("*") if p.is_file() and not any(part in SKIP_DIRS for part in p.parts)]

    ast_findings = scan_python_ast(py_files)
    secret_findings = scan_secrets(all_files)
    header_check = check_flask_runtime_headers()
    res = {
        "python_files_scanned": len(py_files),
        "ast_findings": ast_findings,
        "secret_findings": secret_findings,
        "runtime_security_headers": header_check,
    }
    print(json.dumps(res, indent=2))
