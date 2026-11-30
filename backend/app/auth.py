"""Authentication: server-side sessions (opaque token in an httpOnly cookie),
idle and absolute timeouts, account lockout, MFA gating, role checks, audit."""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import auditlog
from .config import settings
from .db import get_db
from .models import User, UserSession
from .security import hash_token

COOKIE_NAME = "__Host-pacs_session" if settings.cookie_secure else "pacs_session"
_ALG = "HS256"
# Requests that must not count as user activity (background polling)
BACKGROUND_HEADER = "x-pacs-background"
# Endpoints a user may reach while their account still needs a password change
# or MFA enrollment.
RESTRICTED_ALLOW = {
    "/api/auth/me", "/api/auth/logout", "/api/auth/password",
    "/api/auth/mfa/setup", "/api/auth/mfa/enable",
}
_DUMMY_HASH = bcrypt.hashpw(b"timing-equalizer", bcrypt.gensalt()).decode()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------ passwords

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    try:
        return bcrypt.checkpw(password.encode()[:72], (hashed or _DUMMY_HASH).encode()) \
            and hashed is not None
    except ValueError:
        return False


def is_locked(user: User) -> bool:
    until = _aware(user.locked_until)
    return until is not None and until > _now()


def register_failure(db: Session, user: User) -> None:
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= settings.login_max_failures:
        user.locked_until = _now() + timedelta(minutes=settings.lockout_minutes)
        user.failed_logins = 0
    db.commit()


def mfa_enrollment_required(user: User) -> bool:
    return settings.mfa_required and not user.mfa_enabled


def restriction(user: User) -> str | None:
    if user.must_change_password:
        return "password_change_required"
    if mfa_enrollment_required(user):
        return "mfa_enrollment_required"
    return None


# ------------------------------------------------------------------- sessions

def start_session(db: Session, request: Request, response: Response, user: User) -> None:
    token = secrets.token_urlsafe(32)
    now = _now()
    db.add(UserSession(token_hash=hash_token(token), user_id=user.id, created_at=now,
                       last_seen_at=now, expires_at=now + timedelta(hours=settings.session_hours),
                       ip=client_ip(request),
                       user_agent=(request.headers.get("user-agent") or "")[:255]))
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now
    db.commit()
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="strict", path="/",
                        secure=settings.cookie_secure, max_age=settings.session_hours * 3600)


def end_session(db: Session, request: Request, response: Response) -> None:
    token = _token(request)
    if token:
        db.execute(update(UserSession).where(UserSession.token_hash == hash_token(token))
                   .values(revoked_at=_now()))
        db.commit()
    response.delete_cookie(COOKIE_NAME, path="/", secure=settings.cookie_secure,
                           httponly=True, samesite="strict")


def revoke_user_sessions(db: Session, user_id: int, keep_token: str | None = None) -> None:
    q = update(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    if keep_token:
        q = q.where(UserSession.token_hash != hash_token(keep_token))
    db.execute(q.values(revoked_at=_now()))
    db.commit()


def _token(request: Request) -> str | None:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    return token or None


def _session_user(request: Request, db: Session) -> User | None:
    token = _token(request)
    if not token:
        return None
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    if sess is None or sess.revoked_at is not None:
        return None
    now = _now()
    idle_limit = _aware(sess.last_seen_at) + timedelta(minutes=settings.session_idle_minutes)
    if now > _aware(sess.expires_at) or now > idle_limit:
        sess.revoked_at = now
        db.commit()
        user = db.get(User, sess.user_id)
        auditlog.record(db, user_id=sess.user_id, user_email=user.email if user else None,
                        action="auth.session_expired", resource_type="user",
                        resource_id=str(sess.user_id), detail=None, ip=client_ip(request))
        return None
    user = db.get(User, sess.user_id)
    if not user or not user.active:
        return None
    # Touch on user activity only (throttled), so background polling does not
    # keep an unattended workstation logged in.
    if not request.headers.get(BACKGROUND_HEADER) and (now - _aware(sess.last_seen_at)).total_seconds() > 30:
        sess.last_seen_at = now
        db.commit()
    request.state.session_token = token
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = _session_user(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    reason = restriction(user)
    if reason and request.url.path not in RESTRICTED_ALLOW:
        raise HTTPException(status.HTTP_403_FORBIDDEN, reason)
    return user


def optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    return _session_user(request, db)


def require_roles(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return user

    return dep


# --------------------------------------------- short-lived MFA challenge token

def mfa_challenge_token(user: User) -> str:
    now = _now()
    return jwt.encode({"sub": str(user.id), "purpose": "mfa", "iat": now,
                       "exp": now + timedelta(minutes=5), "pwd": user.password_hash[-16:]},
                      settings.jwt_secret, algorithm=_ALG)


def read_mfa_challenge(token: str, db: Session) -> User | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[_ALG])
    except jwt.PyJWTError:
        return None
    if payload.get("purpose") != "mfa":
        return None
    user = db.get(User, int(payload["sub"]))
    if not user or not user.active or user.password_hash[-16:] != payload.get("pwd"):
        return None
    return user


# ---------------------------------------------------------------------- audit

def client_ip(request: Request) -> str | None:
    # nginx overwrites X-Forwarded-For with the real peer address and uvicorn's
    # proxy-headers support turns it into request.client, so a client-supplied
    # X-Forwarded-For cannot spoof the audited address.
    return request.client.host if request.client else None


def audit(db: Session, request: Request | None, user: User | None, action: str,
          resource_type: str | None = None, resource_id: str | None = None,
          detail: dict | None = None, outcome: str = "success") -> None:
    auditlog.record(db, user_id=user.id if user else None, user_email=user.email if user else None,
                    action=action, resource_type=resource_type, resource_id=resource_id,
                    detail=detail, ip=client_ip(request) if request else None, outcome=outcome)
