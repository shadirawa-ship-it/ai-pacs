"""Security primitives: password policy, TOTP (MFA), field encryption, rate
limiting, security headers and fail-closed production checks.

Kept dependency-light on purpose: TOTP is RFC 6238 on the standard library,
encryption is AES-256-GCM from `cryptography`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import struct
import threading
import time
from collections import defaultdict, deque
from urllib.parse import quote

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware

from .config import settings

log = logging.getLogger("pacs.security")

# --------------------------------------------------------------------------
# Password policy (NIST SP 800-63B / OWASP ASVS V2.1): length over composition,
# block common and context-specific passwords, allow long passphrases.
# --------------------------------------------------------------------------

_COMMON = {
    "password", "password1", "password12", "password123", "password1234", "passw0rd",
    "123456789012", "1234567890", "qwertyuiop", "qwerty123456", "iloveyou", "letmein",
    "welcome", "welcome1", "welcome123", "admin", "admin123", "administrator", "changeme",
    "change-me", "changeme123", "secret", "trustno1", "monkey", "dragon", "football",
    "baseball", "sunshine", "princess", "starwars", "whatever", "superman", "hospital",
    "radiology", "radiologist", "pacs", "pacs1234", "orthanc", "doctor", "medicine",
    "nurse", "patient", "summer2026", "winter2026", "spring2026", "autumn2026", "p@ssw0rd",
    "p@ssword", "abc123456789", "aaaaaaaaaaaa", "111111111111", "000000000000",
}


def password_problems(password: str, email: str = "", name: str = "") -> list[str]:
    """Return human-readable reasons a password is not acceptable (empty = OK)."""
    problems: list[str] = []
    if len(password) < settings.password_min_length:
        problems.append(f"must be at least {settings.password_min_length} characters")
    if len(password) > 256:
        problems.append("must be at most 256 characters")
    low = password.lower()
    stripped = low.rstrip("0123456789!@#$%^&*?.")
    if low in _COMMON or stripped in _COMMON or "change-me" in low or "changeme" in low:
        problems.append("is too common")
    if len(set(password)) < 5:
        problems.append("uses too few distinct characters")
    local = email.split("@")[0].lower() if email else ""
    if len(local) >= 4 and local in low:
        problems.append("must not contain your email name")
    for part in (name or "").lower().split():
        if len(part) >= 4 and part in low:
            problems.append("must not contain your name")
            break
    return problems


def enforce_password_policy(password: str, email: str = "", name: str = "") -> None:
    problems = password_problems(password, email, name)
    if problems:
        raise HTTPException(400, "Password " + "; ".join(problems))


# --------------------------------------------------------------------------
# TOTP (RFC 6238) for multi-factor authentication
# --------------------------------------------------------------------------

TOTP_STEP = 30
TOTP_DIGITS = 6


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _b32(secret: str) -> bytes:
    return base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)


def totp(secret: str, at: float | None = None) -> str:
    counter = int((time.time() if at is None else at) // TOTP_STEP)
    digest = hmac.new(_b32(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** TOTP_DIGITS
    return str(code).zfill(TOTP_DIGITS)


def totp_step(secret: str, code: str, window: int = 1, at: float | None = None) -> int | None:
    """Return the matching time step for `code` (±window steps), else None."""
    code = "".join(ch for ch in code if ch.isdigit())
    if len(code) != TOTP_DIGITS:
        return None
    now = time.time() if at is None else at
    for drift in range(-window, window + 1):
        t = now + drift * TOTP_STEP
        if hmac.compare_digest(totp(secret, t), code):
            return int(t // TOTP_STEP)
    return None


def otpauth_uri(secret: str, account: str) -> str:
    issuer = settings.mfa_issuer
    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}"
            f"&issuer={quote(issuer)}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP}")


def new_recovery_codes(n: int = 10) -> list[str]:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return ["-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(2))
            for _ in range(n)]


def hash_token(value: str) -> str:
    """One-way hash for high-entropy values (session tokens, recovery codes)."""
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()


# --------------------------------------------------------------------------
# Field encryption (AES-256-GCM) for secrets stored in the database
# --------------------------------------------------------------------------

def _field_key() -> bytes:
    material = (settings.field_encryption_key or settings.jwt_secret).encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"ai-pacs-field-encryption",
                info=b"v1").derive(material)


def encrypt_field(plaintext: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(_field_key()).encrypt(nonce, plaintext.encode(), b"ai-pacs")
    return "v1:" + base64.urlsafe_b64encode(nonce + ct).decode()


def decrypt_field(token: str) -> str:
    if not token.startswith("v1:"):
        raise ValueError("unknown ciphertext version")
    raw = base64.urlsafe_b64decode(token[3:])
    return AESGCM(_field_key()).decrypt(raw[:12], raw[12:], b"ai-pacs").decode()


# --------------------------------------------------------------------------
# In-process sliding-window rate limiter (one API replica; nginx limits too)
# --------------------------------------------------------------------------

class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_s: float) -> bool:
        """Record a hit; return False when `key` is over `limit` within `window_s`."""
        if limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 50_000:  # bound memory under a spray of keys
                for k in [k for k, v in self._hits.items() if not v][:10_000]:
                    del self._hits[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def rate_limit(key: str, limit: int, window_s: float, what: str = "requests") -> None:
    if not limiter.hit(key, limit, window_s):
        raise HTTPException(429, f"Too many {what}; please wait and try again",
                            headers={"Retry-After": str(int(window_s))})


# --------------------------------------------------------------------------
# Response headers for API responses (nginx adds the browser-facing set too)
# --------------------------------------------------------------------------

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if request.url.path.startswith("/api/") and "cache-control" not in h:
            # Responses carry PHI: never store them in shared/browser caches
            h["Cache-Control"] = "no-store"
            h["Pragma"] = "no-cache"
        if not request.url.path.startswith("/api/docs"):
            h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        return response


# --------------------------------------------------------------------------
# Fail-closed configuration checks
# --------------------------------------------------------------------------

_WEAK_MARKERS = ("change-me", "changeme", "dev-only", "example", "password", "secret")


def config_problems() -> list[str]:
    s = settings
    problems: list[str] = []
    if len(s.jwt_secret) < 32 or any(m in s.jwt_secret.lower() for m in _WEAK_MARKERS):
        problems.append("JWT_SECRET must be a random value of at least 32 characters")
    if s.field_encryption_key and len(s.field_encryption_key) < 32:
        problems.append("FIELD_ENCRYPTION_KEY must be at least 32 characters")
    if not s.cookie_secure:
        problems.append("COOKIE_SECURE must be true (serve the site over HTTPS)")
    if not s.public_url.startswith("https://"):
        problems.append("PUBLIC_URL must start with https://")
    if s.orthanc_password in ("", "change-me") or "change-me" in s.orthanc_password:
        problems.append("ORTHANC_PASSWORD must be changed from the example value")
    if s.admin_password and password_problems(s.admin_password, s.admin_email):
        problems.append("ADMIN_PASSWORD does not meet the password policy")
    if s.ai_mock:
        problems.append("AI_MOCK must be false in production")
    if s.alert_webhook_url and not s.alert_webhook_url.startswith("https://"):
        problems.append("ALERT_WEBHOOK_URL must use https://")
    if not s.mfa_required:
        problems.append("MFA_REQUIRED must be true")
    if s.session_idle_minutes > 30:
        problems.append("SESSION_IDLE_MINUTES should be 30 or less")
    return problems


def check_production_config() -> None:
    """Refuse to start in production with insecure settings; warn otherwise."""
    problems = config_problems()
    if settings.anthropic_api_key and not settings.ai_baa_confirmed and settings.production:
        log.warning("AI is disabled: set AI_BAA_CONFIRMED=true once a BAA/DPA with the AI "
                    "provider is in place")
    if not problems:
        return
    if settings.production:
        raise RuntimeError("Insecure production configuration:\n  - " + "\n  - ".join(problems))
    for p in problems:
        log.warning("Not production-ready: %s", p)
