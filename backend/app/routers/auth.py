from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import (audit, client_ip, current_user, end_session, hash_password, is_locked,
                    mfa_challenge_token, mfa_enrollment_required, optional_user,
                    read_mfa_challenge, register_failure, require_roles, restriction,
                    revoke_user_sessions, start_session, verify_password)
from ..config import settings
from ..db import get_db
from ..models import ROLES, User, utcnow
from ..security import (decrypt_field, encrypt_field, enforce_password_policy, hash_token,
                        new_recovery_codes, new_totp_secret, otpauth_uri, rate_limit, totp_step)

router = APIRouter(prefix="/api/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/users", tags=["users"])

GENERIC_LOGIN_ERROR = "Invalid email or password, or the account is temporarily locked"


class LoginIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=256)


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "active": u.active,
            "mfa_enabled": bool(u.mfa_enabled),
            "must_change_password": bool(u.must_change_password),
            "mfa_enrollment_required": mfa_enrollment_required(u),
            "locked": is_locked(u),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "session_idle_minutes": settings.session_idle_minutes}


def _login_limits(request: Request, email: str) -> None:
    rate_limit(f"login-ip:{client_ip(request)}", settings.login_rate_per_minute, 60, "sign-in attempts")
    rate_limit(f"login-user:{email}", settings.login_rate_per_minute, 60, "sign-in attempts")


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = body.email.lower().strip()
    _login_limits(request, email)
    user = db.scalar(select(User).where(User.email == email))
    ok = verify_password(body.password, user.password_hash if user else None)
    if not user or not user.active or is_locked(user) or not ok:
        if user and user.active and not is_locked(user):
            register_failure(db, user)
        audit(db, request, user, "auth.login_failed", "user", str(user.id) if user else None,
              {"email": email[:255], "locked": bool(user and is_locked(user))}, outcome="failure")
        raise HTTPException(401, GENERIC_LOGIN_ERROR)
    if user.mfa_enabled:
        return {"mfa_required": True, "mfa_token": mfa_challenge_token(user)}
    start_session(db, request, response, user)
    audit(db, request, user, "auth.login", "user", str(user.id))
    return user_out(user)


class MfaVerifyIn(BaseModel):
    mfa_token: str = Field(max_length=2000)
    code: str = Field(min_length=6, max_length=32)


def _check_second_factor(db: Session, user: User, code: str) -> str | None:
    """Return 'totp' or 'recovery' when the code is valid (consuming it), else None."""
    if user.mfa_secret:
        step = totp_step(decrypt_field(user.mfa_secret), code)
        if step is not None and step > (user.mfa_last_step or -1):  # no replay of a used code
            user.mfa_last_step = step
            db.commit()
            return "totp"
    hashed = hash_token(code.replace(" ", ""))
    codes = list(user.mfa_recovery_codes or [])
    if hashed in codes:
        codes.remove(hashed)
        user.mfa_recovery_codes = codes
        db.commit()
        return "recovery"
    return None


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, request: Request, response: Response, db: Session = Depends(get_db)):
    user = read_mfa_challenge(body.mfa_token, db)
    if user is None:
        raise HTTPException(401, "Sign-in expired; please start again")
    _login_limits(request, user.email)
    if is_locked(user):
        raise HTTPException(401, GENERIC_LOGIN_ERROR)
    method = _check_second_factor(db, user, body.code)
    if method is None:
        register_failure(db, user)
        audit(db, request, user, "auth.mfa_failed", "user", str(user.id), outcome="failure")
        raise HTTPException(401, "Invalid verification code")
    start_session(db, request, response, user)
    audit(db, request, user, "auth.login", "user", str(user.id), {"mfa": method})
    return user_out(user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db),
           user: User | None = Depends(optional_user)):
    end_session(db, request, response)
    if user:
        audit(db, request, user, "auth.logout", "user", str(user.id))
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_out(user)


@router.get("/verify", include_in_schema=False)
def verify(request: Request, user: User = Depends(current_user)):
    """Used by nginx auth_request to gate the OHIF viewer and DICOMweb.
    Read-only methods need any signed-in user; writes (STOW-RS) need an upload role."""
    method = request.headers.get("x-original-method", "GET").upper()
    if method not in ("GET", "HEAD", "OPTIONS") and user.role not in ("admin", "radiologist", "technologist"):
        raise HTTPException(403, "Insufficient role")
    return Response(status_code=204, headers={"X-User": user.email})


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


@router.post("/password")
def change_password(body: PasswordChangeIn, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    rate_limit(f"pwchange:{user.id}", 10, 3600, "password change attempts")
    if not verify_password(body.current_password, user.password_hash):
        audit(db, request, user, "auth.password_change_failed", "user", str(user.id), outcome="failure")
        raise HTTPException(400, "Current password is incorrect")
    if body.new_password == body.current_password:
        raise HTTPException(400, "New password must be different")
    enforce_password_policy(body.new_password, user.email, user.name)
    user.password_hash = hash_password(body.new_password)
    user.must_change_password, user.password_changed_at = False, utcnow()
    db.commit()
    revoke_user_sessions(db, user.id, keep_token=getattr(request.state, "session_token", None))
    audit(db, request, user, "auth.password_change", "user", str(user.id))
    return user_out(user)


# ---------------------------------------------------------------- MFA (TOTP)

@router.post("/mfa/setup")
def mfa_setup(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Start enrollment: a new secret is stored (encrypted) until confirmed with a code."""
    if user.must_change_password:
        raise HTTPException(403, "password_change_required")
    if user.mfa_enabled:
        raise HTTPException(409, "MFA is already enabled")
    secret = new_totp_secret()
    user.mfa_secret, user.mfa_last_step = encrypt_field(secret), None
    db.commit()
    audit(db, request, user, "auth.mfa_setup", "user", str(user.id))
    return {"secret": secret, "otpauth_uri": otpauth_uri(secret, user.email)}


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=32)


@router.post("/mfa/enable")
def mfa_enable(body: CodeIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    rate_limit(f"mfa-enable:{user.id}", 10, 300, "verification attempts")
    if user.mfa_enabled:
        raise HTTPException(409, "MFA is already enabled")
    if not user.mfa_secret:
        raise HTTPException(400, "Start MFA setup first")
    step = totp_step(decrypt_field(user.mfa_secret), body.code)
    if step is None:
        raise HTTPException(400, "Invalid verification code; check your device clock and try again")
    codes = new_recovery_codes()
    user.mfa_enabled, user.mfa_last_step = True, step
    user.mfa_recovery_codes = [hash_token(c) for c in codes]
    db.commit()
    audit(db, request, user, "auth.mfa_enabled", "user", str(user.id))
    return {"user": user_out(user), "recovery_codes": codes}


class MfaDisableIn(BaseModel):
    password: str = Field(max_length=256)
    code: str = Field(min_length=6, max_length=32)


@router.post("/mfa/disable")
def mfa_disable(body: MfaDisableIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(current_user)):
    rate_limit(f"mfa-disable:{user.id}", 10, 300, "attempts")
    if settings.mfa_required:
        raise HTTPException(403, "MFA is required by policy and cannot be turned off")
    if not user.mfa_enabled:
        raise HTTPException(400, "MFA is not enabled")
    if not verify_password(body.password, user.password_hash) or not _check_second_factor(db, user, body.code):
        audit(db, request, user, "auth.mfa_disable_failed", "user", str(user.id), outcome="failure")
        raise HTTPException(400, "Password or verification code is incorrect")
    user.mfa_enabled, user.mfa_secret, user.mfa_recovery_codes = False, None, None
    db.commit()
    audit(db, request, user, "auth.mfa_disabled", "user", str(user.id))
    return user_out(user)


# --------------------------------------------------------------- user admin

class UserIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=255)
    password: str = Field(max_length=256)
    role: str = "viewer"


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, max_length=256)


@users_router.get("")
def list_users(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.id))]


@users_router.post("")
def create_user(body: UserIn, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_roles("admin"))):
    if body.role not in ROLES:
        raise HTTPException(400, f"role must be one of {ROLES}")
    email = body.email.lower()
    enforce_password_policy(body.password, email, body.name)
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "A user with this email already exists")
    # Admin-chosen passwords are temporary: the user must pick their own at first sign-in
    u = User(email=email, name=body.name, role=body.role, password_hash=hash_password(body.password),
             must_change_password=True, password_changed_at=utcnow())
    db.add(u)
    db.commit()
    audit(db, request, admin, "user.create", "user", str(u.id), {"email": email, "role": body.role})
    return user_out(u)


@users_router.patch("/{user_id}")
def update_user(user_id: int, body: UserPatch, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_roles("admin"))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    revoke = False
    if body.role is not None:
        if body.role not in ROLES:
            raise HTTPException(400, f"role must be one of {ROLES}")
        if u.id == admin.id and body.role != "admin":
            raise HTTPException(400, "You cannot remove your own admin role")
        revoke = revoke or body.role != u.role
        u.role = body.role
    if body.name is not None:
        u.name = body.name
    if body.active is not None:
        if u.id == admin.id and not body.active:
            raise HTTPException(400, "You cannot deactivate yourself")
        revoke = revoke or not body.active
        u.active = body.active
    if body.password:
        enforce_password_policy(body.password, u.email, u.name)
        u.password_hash = hash_password(body.password)
        u.must_change_password, u.password_changed_at = True, utcnow()
        u.failed_logins, u.locked_until = 0, None
        revoke = True
    db.commit()
    if revoke and u.id != admin.id:
        revoke_user_sessions(db, u.id)
    audit(db, request, admin, "user.update", "user", str(u.id),
          {k: v for k, v in body.model_dump().items() if v is not None and k != "password"}
          | ({"password_reset": True} if body.password else {}))
    return user_out(u)


@users_router.post("/{user_id}/unlock")
def unlock_user(user_id: int, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_roles("admin"))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    u.failed_logins, u.locked_until = 0, None
    db.commit()
    audit(db, request, admin, "user.unlock", "user", str(u.id))
    return user_out(u)


@users_router.post("/{user_id}/mfa/reset")
def reset_user_mfa(user_id: int, request: Request, db: Session = Depends(get_db),
                   admin: User = Depends(require_roles("admin"))):
    """For a user who lost their authenticator: they must enroll again at next sign-in."""
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    u.mfa_enabled, u.mfa_secret, u.mfa_recovery_codes, u.mfa_last_step = False, None, None, None
    db.commit()
    if u.id != admin.id:
        revoke_user_sessions(db, u.id)
    audit(db, request, admin, "user.mfa_reset", "user", str(u.id))
    return user_out(u)


@users_router.post("/{user_id}/sessions/revoke")
def revoke_sessions(user_id: int, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    if not db.get(User, user_id):
        raise HTTPException(404, "User not found")
    revoke_user_sessions(db, user_id, keep_token=getattr(request.state, "session_token", None))
    audit(db, request, admin, "user.sessions_revoked", "user", str(user_id))
    return {"ok": True}


__all__ = ["router", "users_router", "restriction"]
