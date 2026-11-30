from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import select

from . import auditlog
from .auth import hash_password
from .config import settings
from .db import Base, SessionLocal, add_missing_columns, engine
from . import orders as order_service
from .models import ReportTemplate, User, utcnow
from .templates_seed import DEFAULT_TEMPLATES
from .security import SecurityHeadersMiddleware, check_production_config
from .ai import triage
from .integrations import mllp
from .routers import admin, ai, auth, orders, reports, studies

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("pacs")


def _audit_app(action: str) -> None:
    with SessionLocal() as db:
        auditlog.record(db, user_id=None, user_email=None, action=action, resource_type=None,
                        resource_id=None, detail={"environment": settings.environment}, ip=None)


def startup() -> None:
    check_production_config()
    Base.metadata.create_all(engine)
    for col in add_missing_columns():
        log.info("Added column %s", col)
    auditlog.install_db_guards(engine)
    with SessionLocal() as db:
        try:
            n = order_service.resync_worklist(db)
            if settings.worklist_dir:
                log.info("Modality worklist: %s scheduled order(s) in %s", n, settings.worklist_dir)
        except OSError as e:
            log.warning("Modality worklist folder not writable: %s", e)
        if db.scalar(select(ReportTemplate).limit(1)) is None:
            db.add_all(ReportTemplate(**t) for t in DEFAULT_TEMPLATES)
            db.commit()
        if db.scalar(select(User).limit(1)) is None:
            if not settings.admin_password:
                log.warning("No users exist and ADMIN_PASSWORD is empty; set it to create the first admin")
            else:
                # The bootstrap password lives in .env, so it must be replaced at first sign-in
                db.add(User(email=settings.admin_email.lower(), name="Administrator", role="admin",
                            password_hash=hash_password(settings.admin_password),
                            must_change_password=True, password_changed_at=utcnow()))
                db.commit()
                log.info("Created initial admin user")
    _audit_app("app.start")


@asynccontextmanager
async def lifespan(_: FastAPI):
    startup()
    if triage.needed():
        triage.start()
    if settings.hl7_mllp_enabled:
        mllp.start()
    yield
    mllp.stop()
    triage.stop()
    _audit_app("app.stop")


_docs = settings.api_docs_enabled
app = FastAPI(title="AI PACS API", version="0.1.0", docs_url="/api/docs" if _docs else None,
              openapi_url="/api/openapi.json" if _docs else None, redoc_url=None, lifespan=lifespan)
app.add_middleware(SecurityHeadersMiddleware)

for r in (auth.router, auth.users_router, studies.router, ai.router, reports.router,
          reports.templates_router, admin.router, orders.router, orders.integrations_router):
    app.include_router(r)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}
