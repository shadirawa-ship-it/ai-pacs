from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import orthanc
from ..auth import audit, current_user, require_roles
from ..config import settings
from ..db import get_db
from ..models import AuditLog, User

router = APIRouter(prefix="/api/admin", tags=["admin"])
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@router.get("/system")
def system_info(user: User = Depends(current_user)):
    info = {"dicom_aet": settings.dicom_aet, "dicom_port": settings.dicom_port,
            "dicom_host": settings.dicom_public_host, "archive_online": False}
    try:
        sysinfo = orthanc.system()
        stats = orthanc.statistics()
        info.update(archive_online=True, archive_version=sysinfo.get("Version"),
                    count_patients=stats.get("CountPatients"), count_studies=stats.get("CountStudies"),
                    count_series=stats.get("CountSeries"), count_instances=stats.get("CountInstances"),
                    disk_size_mb=stats.get("TotalDiskSizeMB"))
    except HTTPException:
        pass
    except Exception:
        pass
    return info


@router.get("/audit")
def audit_log(db: Session = Depends(get_db), _: User = Depends(require_roles("admin")),
              action: str = "", resource_id: str = "", limit: int = Query(200, ge=1, le=1000)):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if action:
        q = q.where(AuditLog.action.startswith(action))
    if resource_id:
        q = q.where(AuditLog.resource_id == resource_id)
    return [{"id": a.id, "ts": a.ts.isoformat(), "user": a.user_email, "action": a.action,
             "resource_type": a.resource_type, "resource_id": a.resource_id, "detail": a.detail,
             "ip": a.ip} for a in db.scalars(q)]


# ----- Remote DICOM nodes (modalities / workstations / other PACS) -----------

class ModalityIn(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    aet: str = Field(min_length=1, max_length=16)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)


@router.get("/modalities")
def list_modalities(_: User = Depends(current_user)):
    data = orthanc.get("/modalities", expand="")
    return [{"name": k, "aet": v.get("AET"), "host": v.get("Host"), "port": v.get("Port")}
            for k, v in sorted(data.items())]


@router.put("/modalities")
def upsert_modality(body: ModalityIn, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    orthanc.put(f"/modalities/{body.name}",
                {"AET": body.aet, "Host": body.host, "Port": body.port, "AllowEcho": True,
                 "AllowFind": True, "AllowMove": True, "AllowGet": True, "AllowStore": True})
    audit(db, request, admin, "modality.upsert", "modality", body.name, body.model_dump())
    return {"ok": True}


@router.delete("/modalities/{name}")
def delete_modality(name: str, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    if not _NAME.match(name):
        raise HTTPException(400, "Invalid name")
    orthanc.delete(f"/modalities/{name}")
    audit(db, request, admin, "modality.delete", "modality", name)
    return {"ok": True}


@router.post("/modalities/{name}/echo")
def echo_modality(name: str, _: User = Depends(require_roles("admin", "technologist"))):
    if not _NAME.match(name):
        raise HTTPException(400, "Invalid name")
    resp = orthanc.client().post(f"/modalities/{name}/echo", json={"Timeout": 5})
    return {"ok": resp.status_code == 200}
