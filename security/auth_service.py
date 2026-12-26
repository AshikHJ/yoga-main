"""
Authentication Security Utilities for KI.AI.
Includes RFC 6238 TOTP Two-Factor Authentication, Backup Codes,
Device Identification, and Optional SMTP Transactional Emails.
"""

import base64
import hashlib
import hmac
import logging
import os
import secrets
import smtplib
import struct
import time
from email.message import EmailMessage
from typing import List, Optional, Tuple
from urllib.parse import quote

logger = logging.getLogger(__name__)


def generate_totp_secret() -> str:
    """Generates a cryptographically random 160-bit Base32 TOTP secret."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def get_totp_uri(email: str, secret: str, issuer: str = "KI.AI Yoga") -> str:
    """Constructs standard otpauth:// URI compatible with Google Authenticator / Authy."""
    label = quote(f"{issuer}:{email}")
    iss = quote(issuer)
    return f"otpauth://totp/{label}?secret={secret}&issuer={iss}&algorithm=SHA1&digits=6&period=30"


def _hotp(secret: str, counter: int, digits: int = 6) -> str:
    padded = secret.upper() + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10 ** digits)).zfill(digits)


def verify_totp_code(secret: str, code: str, valid_window: int = 1, current_time: Optional[float] = None) -> bool:
    """Verifies a 6-digit TOTP code against secret with +/- valid_window 30s drift."""
    if not secret or not code:
        return False
    clean_code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(clean_code) != 6:
        return False
    now = current_time if current_time is not None else time.time()
    counter = int(now // 30)
    for delta in range(-valid_window, valid_window + 1):
        expected = _hotp(secret, counter + delta)
        if hmac.compare_digest(expected, clean_code):
            return True
    return False


def generate_backup_codes(count: int = 6) -> Tuple[List[str], List[str]]:
    """Generates plain recovery codes to show once + SHA-256 hashes for DB storage."""
    plain: List[str] = []
    hashed: List[str] = []
    for _ in range(count):
        raw = secrets.token_hex(4).upper()
        formatted = f"{raw[:4]}-{raw[4:]}"
        plain.append(formatted)
        hashed.append(hashlib.sha256(formatted.encode("utf-8")).hexdigest())
    return plain, hashed


def parse_device_name(user_agent: str) -> str:
    """Produces a clean human-readable device summary from User-Agent."""
    ua = (user_agent or "").lower()
    browser = "Browser"
    if "edg" in ua:
        browser = "Edge"
    elif "chrome" in ua and "chromium" not in ua:
        browser = "Chrome"
    elif "safari" in ua and "chrome" not in ua:
        browser = "Safari"
    elif "firefox" in ua:
        browser = "Firefox"
    elif "curl" in ua or "python" in ua:
        browser = "API Client"

    os_name = "Unknown Device"
    if "iphone" in ua:
        os_name = "iPhone"
    elif "ipad" in ua:
        os_name = "iPad"
    elif "android" in ua:
        os_name = "Android"
    elif "mac os" in ua or "macintosh" in ua:
        os_name = "macOS"
    elif "windows" in ua:
        os_name = "Windows"
    elif "linux" in ua:
        os_name = "Linux"

    return f"{browser} on {os_name}"


def send_security_email(to_email: str, subject: str, body_text: str) -> Tuple[bool, str]:
    """
    Sends transactional verification/reset/alert email if SMTP is configured.
    Never fakes email delivery — accurately reports configured vs unconfigured status.
    """
    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_port = int(os.environ.get("SMTP_PORT", "587") or 587)
    smtp_user = os.environ.get("SMTP_USER", "").strip()
    smtp_pass = os.environ.get("SMTP_PASS", "").strip()
    from_addr = os.environ.get("SMTP_FROM", smtp_user or "no-reply@ki.ai").strip()

    if not smtp_host or not smtp_user or not smtp_pass:
        return False, "SMTP_NOT_CONFIGURED"

    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = from_addr
        msg["To"] = to_email
        msg.set_content(body_text)

        with smtplib.SMTP(smtp_host, smtp_port, timeout=8) as server:
            server.starttls()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
        return True, "SENT"
    except Exception as exc:
        logger.warning("Failed to send security email to %s: %s", to_email, exc)
        return False, f"SMTP_ERROR: {exc}"
