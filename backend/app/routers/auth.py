from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import (COOKIE_NAME, audit, create_token, current_user, hash_password,
                    optional_user, require_roles, verify_password)
from ..config import settings
from ..db import get_db
from ..models import ROLES, User

router = APIRouter(prefix="/api/auth", tags=["auth"])
users_router = APIRouter(prefix="/api/users", tags=["users"])


class LoginIn(BaseModel):
    email: str
    password: str


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "active": u.active}


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower().strip()))
    if not user or not user.active or not verify_password(body.password, user.password_hash):
        audit(db, request, None, "auth.login_failed", detail={"email": body.email[:255]})
        raise HTTPException(401, "Invalid email or password")
    response.set_cookie(COOKIE_NAME, create_token(user), httponly=True, samesite="strict",
                        secure=settings.cookie_secure, max_age=settings.session_hours * 3600)
    audit(db, request, user, "auth.login")
    return user_out(user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db),
           user: User | None = Depends(optional_user)):
    response.delete_cookie(COOKIE_NAME)
    if user:
        audit(db, request, user, "auth.logout")
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_out(user)


@router.get("/verify", include_in_schema=False)
def verify(user: User = Depends(current_user)):
    """Used by nginx auth_request to gate the OHIF viewer and DICOMweb."""
    return Response(status_code=204, headers={"X-User": user.email})


class UserIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=10)
    role: str = "viewer"


class UserPatch(BaseModel):
    name: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=10)


@users_router.get("")
def list_users(db: Session = Depends(get_db), _: User = Depends(require_roles("admin"))):
    return [user_out(u) for u in db.scalars(select(User).order_by(User.id))]


@users_router.post("")
def create_user(body: UserIn, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_roles("admin"))):
    if body.role not in ROLES:
        raise HTTPException(400, f"role must be one of {ROLES}")
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "A user with this email already exists")
    u = User(email=email, name=body.name, role=body.role, password_hash=hash_password(body.password))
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
    if body.role is not None:
        if body.role not in ROLES:
            raise HTTPException(400, f"role must be one of {ROLES}")
        u.role = body.role
    if body.name is not None:
        u.name = body.name
    if body.active is not None:
        if u.id == admin.id and not body.active:
            raise HTTPException(400, "You cannot deactivate yourself")
        u.active = body.active
    if body.password:
        u.password_hash = hash_password(body.password)
    db.commit()
    audit(db, request, admin, "user.update", "user", str(u.id),
          {k: v for k, v in body.model_dump().items() if v is not None and k != "password"})
    return user_out(u)
