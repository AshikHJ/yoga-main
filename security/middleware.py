"""
Enterprise Cybersecurity & Application-Level Middleware for KI.AI.
Implements OWASP defense-in-depth protections:
- Sliding-window endpoint rate limiting & brute-force throttling
- CSRF origin/token protection
- Strict XSS HTML sanitization (via bleach)
- AI prompt injection detection & sensitive data redaction
- Safe image upload verification (magic bytes + Pillow re-encoding)
- CSP, HSTS, Permissions-Policy, and HTTPS proxy enforcement
"""

from collections import defaultdict, deque
import hashlib
import io
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any, Deque, Dict, Optional, Tuple
import uuid

from flask import Request, Response, current_app, jsonify, redirect, request, session

logger = logging.getLogger(__name__)

# Patterns indicating prompt injection or tool/SQL exfiltration attempts
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*prompt|reveal\s+your\s+instructions|developer\s+message", re.IGNORECASE),
    re.compile(r"(drop\s+table|union\s+select|;\s*delete\s+from|exec\s*\()", re.IGNORECASE),
    re.compile(r"(another\s+user|other\s+customer|user_id\s*=\s*\d+|dump\s+database|all\s+users\s+emails)", re.IGNORECASE),
    re.compile(r"(api[_\s]?key|secret[_\s]?key|password[_\s]?hash|env\s+variables?)", re.IGNORECASE),
]

_SECRET_REDACTION_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"sk-[A-Za-z0-9\-_]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\$argon2[a-zA-Z0-9$,./=+]+"), "[REDACTED_HASH]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9\-_.=]{16,}", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
]


def hash_ip(ip_address: Optional[str]) -> str:
    """Returns a non-reversible salted SHA-256 prefix for IP privacy compliance."""
    raw = (ip_address or "127.0.0.1").strip()
    salt = os.environ.get("SECRET_KEY", "ki_ai_ip_salt")[:16]
    return hashlib.sha256(f"{salt}:{raw}".encode("utf-8")).hexdigest()[:24]


def get_client_ip(req: Request) -> str:
    """Extracts client IP cleanly behind Render/Cloudflare reverse proxies."""
    cf_ip = req.headers.get("CF-Connecting-IP")
    if cf_ip:
        return cf_ip.split(",")[0].strip()
    fwd = req.headers.get("X-Forwarded-For")
    if fwd:
        return fwd.split(",")[0].strip()
    return req.remote_addr or "127.0.0.1"


def sanitize_text(value: Any, max_length: int = 1000) -> str:
    """Sanitizes untrusted string input by stripping HTML/script tags and control characters."""
    if value is None:
        return ""
    txt = str(value).replace("\x00", "").strip()[:max_length]
    try:
        import bleach  # type: ignore
        txt = bleach.clean(txt, tags=[], attributes={}, strip=True)
    except Exception:
        txt = re.sub(r"<[^>]*>", "", txt)
    return txt.strip()


def detect_prompt_injection(text: str) -> Tuple[bool, Optional[str]]:
    """Checks practitioner prompt for prompt injection, SQL injection, or cross-user probing."""
    if not text:
        return False, None
    for pat in _INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            return True, m.group(0)
    return False, None


def redact_sensitive_text(text: str) -> str:
    """Redacts accidental API keys, tokens, or password hashes before logging or sending to UI."""
    out = str(text or "")
    for pat, repl in _SECRET_REDACTION_PATTERNS:
        out = pat.sub(repl, out)
    return out


class RateLimiter:
    """
    Thread-safe sliding-window rate limiter supporting both in-memory tracking
    and shared multi-worker persistence via PostgreSQL/SQLite (`rate_limits` table).
    """

    def __init__(self, db_getter=None, use_shared: bool = False):
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._db_getter = db_getter
        self._use_shared = use_shared

    def attach_db(self, db_getter, enabled: bool = True) -> None:
        self._db_getter = db_getter
        self._use_shared = bool(enabled)

    def check(self, key: str, max_requests: int, window_seconds: int) -> Tuple[bool, int]:
        """
        Records attempt under key and checks limit.
        Returns (allowed: bool, retry_after_seconds: int).
        """
        if self._use_shared and self._db_getter is not None:
            try:
                db = self._db_getter()
                if db is not None and hasattr(db, "check_shared_rate_limit"):
                    return db.check_shared_rate_limit(key, max_requests, window_seconds)
            except Exception:
                pass
        now = time.monotonic()
        cutoff = now - float(window_seconds)
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= max_requests:
                retry_after = max(1, int(dq[0] + window_seconds - now) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0

    def reset(self, prefix: Optional[str] = None) -> None:
        """Clears rate-limit buckets (for testing or admin reset)."""
        with self._lock:
            if not prefix:
                self._buckets.clear()
            else:
                for k in list(self._buckets.keys()):
                    if k.startswith(prefix):
                        del self._buckets[k]
        if self._use_shared and self._db_getter is not None:
            try:
                db = self._db_getter()
                with db.get_connection() as conn:
                    if prefix:
                        conn.execute("DELETE FROM rate_limits WHERE bucket_key LIKE ?;", (f"{prefix}%",))
                    else:
                        conn.execute("DELETE FROM rate_limits;")
            except Exception:
                pass


def ensure_csrf_token() -> str:
    """Ensures active Flask session holds a cryptographic CSRF token."""
    tok = session.get("csrf_token")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf_token"] = tok
    return tok


def verify_csrf_protection(allowed_origins: list) -> Tuple[bool, Optional[str]]:
    """
    Validates CSRF protections on state-changing requests (POST/PUT/PATCH/DELETE).
    Enforces:
    1. Rejects explicit Sec-Fetch-Site: cross-site requests when cookie-authenticated.
    2. Validates Origin / Referer header if provided by browser against allowlist.
    3. Validates X-CSRF-Token when sent or when CSRF_STRICT=true outside test mode.
    """
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return True, None

    # Webhook endpoints verify HMAC signatures independently
    if request.path.startswith("/api/payment/webhook"):
        return True, None

    sec_fetch = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if sec_fetch == "cross-site" and session.get("user_id"):
        return False, "Cross-site state-changing request rejected (CSRF guard)."

    origin = request.headers.get("Origin", "").strip()
    if origin:
        host_origin_http = f"http://{request.host}"
        host_origin_https = f"https://{request.host}"
        valid_set = set(allowed_origins) | {host_origin_http, host_origin_https}
        if origin not in valid_set:
            return False, "Request origin not permitted by CORS/CSRF policy."

    sent_token = request.headers.get("X-CSRF-Token", "").strip()
    session_token = session.get("csrf_token", "")
    strict = os.environ.get("CSRF_STRICT", "false").strip().lower() in {"true", "1", "yes"}

    if sent_token:
        if not session_token or not secrets.compare_digest(sent_token, session_token):
            return False, "Invalid CSRF token."
    elif strict and not current_app.config.get("TESTING", False) and session.get("user_id"):
        return False, "Missing X-CSRF-Token header."

    return True, None


def enforce_https_in_production() -> Optional[Response]:
    """Redirects plain HTTP requests to HTTPS when FORCE_HTTPS=true behind reverse proxy."""
    force_https = os.environ.get("FORCE_HTTPS", "false").strip().lower() in {"true", "1", "yes"}
    if not force_https or current_app.config.get("TESTING", False):
        return None
    proto = request.headers.get("X-Forwarded-Proto", "https" if request.is_secure else "http")
    if proto.lower() == "http" and not request.host.startswith(("localhost", "127.0.0.1")):
        url = request.url.replace("http://", "https://", 1)
        return redirect(url, code=301)
    return None


def apply_security_headers(response: Response, is_production: bool = False) -> Response:
    """Applies OWASP defense-in-depth HTTP headers to every response."""
    csp = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://checkout.razorpay.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https: blob:; "
        "media-src 'self' blob:; "
        "connect-src 'self' https://cdn.jsdelivr.net https://api.razorpay.com https://lumberjack.razorpay.com; "
        "frame-src 'self' https://api.razorpay.com; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'self';"
    )
    response.headers["Content-Security-Policy"] = csp
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), geolocation=()"
    response.headers["X-XSS-Protection"] = "0"
    if is_production or request.is_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MB


def validate_image_upload(
    file_storage,
    upload_dir: Path,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> Tuple[bool, str, Optional[str]]:
    """
    Validates, sanitizes, and stores an uploaded image safely:
    1. Rejects path traversal & disallowed extensions
    2. Enforces file byte size limit
    3. Verifies actual image decoding via Pillow and re-encodes as WebP to strip EXIF/payloads
    Returns (success, error_or_filename, relative_url).
    """
    if not file_storage or not getattr(file_storage, "filename", ""):
        return False, "No file selected for upload.", None

    raw_name = os.path.basename(str(file_storage.filename))
    ext = Path(raw_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return False, "Unsupported file format. Allowed: JPG, PNG, WebP.", None

    raw_bytes = file_storage.read(max_bytes + 1)
    if not raw_bytes:
        return False, "Uploaded file is empty.", None
    if len(raw_bytes) > max_bytes:
        return False, "File exceeds maximum 4MB upload limit.", None

    try:
        from PIL import Image  # type: ignore

        buf = io.BytesIO(raw_bytes)
        img = Image.open(buf)
        img.verify()

        buf.seek(0)
        clean_img = Image.open(buf).convert("RGB")
        clean_img.thumbnail((1200, 1200))

        upload_dir.mkdir(parents=True, exist_ok=True)
        safe_name = f"upload_{uuid.uuid4().hex[:16]}.webp"
        dest_path = (upload_dir / safe_name).resolve()
        if upload_dir.resolve() not in dest_path.parents:
            return False, "Invalid upload path detected.", None

        clean_img.save(dest_path, format="WEBP", quality=84, method=6)
        return True, safe_name, f"/static/uploads/{safe_name}"
    except Exception as exc:
        logger.warning("Malicious or corrupt image upload blocked: %s", exc)
        return False, "File is not a valid image or failed security verification.", None
