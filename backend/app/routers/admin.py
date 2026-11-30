from __future__ import annotations

import csv
import io
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auditlog, orthanc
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


def _audit_row(a: AuditLog) -> dict:
    return {"id": a.id, "ts": a.ts.isoformat(), "user": a.user_email, "action": a.action,
            "resource_type": a.resource_type, "resource_id": a.resource_id, "detail": a.detail,
            "ip": a.ip, "outcome": a.outcome or "success"}


@router.get("/audit")
def audit_log(request: Request, db: Session = Depends(get_db),
              admin: User = Depends(require_roles("admin")),
              action: str = Query("", max_length=64), resource_id: str = Query("", max_length=128),
              user: str = Query("", max_length=255),
              limit: int = Query(200, ge=1, le=10000), format: str = Query("json", pattern="^(json|csv)$")):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if action:
        q = q.where(AuditLog.action.startswith(action))
    if resource_id:
        q = q.where(AuditLog.resource_id == resource_id)
    if user:
        q = q.where(AuditLog.user_email == user.lower())
    rows = [_audit_row(a) for a in db.scalars(q)]
    audit(db, request, admin, "audit.view", None, None,
          {"action": action, "resource_id": resource_id, "user": user, "format": format})
    if format == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(rows[0]) if rows else ["id"])
        w.writeheader()
        for r in rows:
            w.writerow({k: csv_cell(v) for k, v in r.items()})
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="audit-log.csv"'})
    return rows


def csv_cell(v):
    """Serialize a value for CSV, neutralizing spreadsheet formula injection."""
    if isinstance(v, (dict, list)):
        v = json.dumps(v, default=str)
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


@router.get("/audit/verify")
def audit_verify(request: Request, db: Session = Depends(get_db),
                 admin: User = Depends(require_roles("admin"))):
    """Check the audit trail's hash chain for tampering."""
    result = auditlog.verify_chain(db)
    audit(db, request, admin, "audit.verify", None, None, result,
          outcome="success" if result["ok"] else "failure")
    return result


@router.get("/privacy/access-report")
def access_report(request: Request, patient_id: str = Query(min_length=1, max_length=64),
                  db: Session = Depends(get_db), admin: User = Depends(require_roles("admin"))):
    """Who accessed a patient's studies, and when: supports HIPAA accounting of
    disclosures (45 CFR 164.528) and GDPR right of access (Art. 15) requests."""
    studies = orthanc.find_studies({"PatientID": patient_id.replace("*", "")}, limit=1000)
    ids = [s["ID"] for s in studies]
    rows = []
    if ids:
        q = (select(AuditLog).where(AuditLog.resource_type == "study", AuditLog.resource_id.in_(ids))
             .order_by(AuditLog.id))
        rows = [_audit_row(a) for a in db.scalars(q)]
    audit(db, request, admin, "privacy.access_report", "patient", None,
          {"studies": len(ids), "events": len(rows)})
    return {"patient_id": patient_id, "study_ids": ids, "events": rows}


# ----- Remote DICOM nodes (modalities / workstations / other PACS) -----------

class ModalityIn(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    aet: str = Field(min_length=1, max_length=16)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    # Least privilege: a node may always send images (C-STORE) and echo. Only
    # trusted workstations should also query/retrieve (C-FIND/C-MOVE/C-GET).
    allow_query_retrieve: bool = False


@router.get("/modalities")
def list_modalities(_: User = Depends(current_user)):
    data = orthanc.get("/modalities", expand="")
    return [{"name": k, "aet": v.get("AET"), "host": v.get("Host"), "port": v.get("Port"),
             "allow_query_retrieve": bool(v.get("AllowFind") or v.get("AllowMove") or v.get("AllowGet"))}
            for k, v in sorted(data.items())]


@router.put("/modalities")
def upsert_modality(body: ModalityIn, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    orthanc.put(f"/modalities/{body.name}",
                {"AET": body.aet, "Host": body.host, "Port": body.port, "AllowEcho": True,
                 "AllowStore": True, "AllowFind": body.allow_query_retrieve,
                 "AllowMove": body.allow_query_retrieve, "AllowGet": body.allow_query_retrieve,
                 "AllowFindWorklist": True, "AllowStorageCommitment": True})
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
