from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import select

from .auth import hash_password
from .config import settings
from .db import Base, SessionLocal, engine
from .models import User
from .routers import admin, ai, auth, reports, studies

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("pacs")


def startup() -> None:
    Base.metadata.create_all(engine)
    if settings.jwt_secret.startswith("dev-only"):
        log.warning("JWT_SECRET is not set; using an insecure development secret")
    with SessionLocal() as db:
        if db.scalar(select(User).limit(1)) is None:
            if not settings.admin_password:
                log.warning("No users exist and ADMIN_PASSWORD is empty; set it to create the first admin")
                return
            db.add(User(email=settings.admin_email.lower(), name="Administrator", role="admin",
                        password_hash=hash_password(settings.admin_password)))
            db.commit()
            log.info("Created initial admin user %s", settings.admin_email)


@asynccontextmanager
async def lifespan(_: FastAPI):
    startup()
    yield


app = FastAPI(title="AI PACS API", version="0.1.0", docs_url="/api/docs",
              openapi_url="/api/openapi.json", redoc_url=None, lifespan=lifespan)

for r in (auth.router, auth.users_router, studies.router, ai.router, reports.router, admin.router):
    app.include_router(r)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}
