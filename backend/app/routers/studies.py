from __future__ import annotations

import io
import logging
import os
import re
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import orthanc
from ..auth import audit, current_user, require_roles
from ..config import settings
from ..db import get_db
from ..models import AIAnalysis, ChatMessage, Report, User

router = APIRouter(prefix="/api", tags=["studies"])
log = logging.getLogger("pacs.studies")
MAX_ZIP_ENTRIES = 50_000
MAX_ZIP_RATIO = 200  # compressed-to-uncompressed ratio above this looks like a zip bomb

_DATE = re.compile(r"^\d{8}$")


def _wild(v: str) -> str:
    v = v.strip().replace("*", "")
    return f"*{v}*" if v else ""


def study_summary(s: dict) -> dict:
    t = s.get("MainDicomTags", {})
    p = s.get("PatientMainDicomTags", {})
    rt = s.get("RequestedTags", {})
    mods = rt.get("ModalitiesInStudy", "")
    return {
        "id": s["ID"],
        "study_uid": t.get("StudyInstanceUID", ""),
        "patient_name": p.get("PatientName", "").replace("^", " ").strip(),
        "patient_id": p.get("PatientID", ""),
        "patient_birth_date": p.get("PatientBirthDate", ""),
        "patient_sex": p.get("PatientSex", ""),
        "study_date": t.get("StudyDate", ""),
        "study_time": t.get("StudyTime", ""),
        "description": t.get("StudyDescription", ""),
        "accession": t.get("AccessionNumber", ""),
        "referring_physician": t.get("ReferringPhysicianName", "").replace("^", " ").strip(),
        "institution": t.get("InstitutionName", ""),
        "modalities": [m for m in mods.split("\\") if m] if isinstance(mods, str) else mods,
        "series_count": len(s.get("Series", [])),
        "instance_count": int(rt.get("NumberOfStudyRelatedInstances", 0) or 0),
        "last_update": s.get("LastUpdate", ""),
    }


def _attach_status(db: Session, studies: list[dict]) -> list[dict]:
    ids = [s["id"] for s in studies]
    if not ids:
        return studies
    reports = {r.study_id: r.status for r in db.scalars(select(Report).where(Report.study_id.in_(ids)))}
    latest = (select(AIAnalysis.study_id, func.max(AIAnalysis.id).label("mid"))
              .where(AIAnalysis.study_id.in_(ids)).group_by(AIAnalysis.study_id).subquery())
    ai_rows = db.execute(select(AIAnalysis.study_id, AIAnalysis.status, AIAnalysis.critical,
                                AIAnalysis.alert_ack_at, AIAnalysis.trigger)
                         .join(latest, AIAnalysis.id == latest.c.mid)).all()
    ai = {sid: (st, bool(crit), ack is not None, trig or "manual")
          for sid, st, crit, ack, trig in ai_rows}
    for s in studies:
        s["report_status"] = reports.get(s["id"])
        (s["ai_status"], s["ai_critical"], s["ai_alert_acknowledged"],
         s["ai_trigger"]) = ai.get(s["id"], (None, False, False, None))
    return studies


def priority_key(s: dict) -> tuple:
    """Unacknowledged AI critical alerts first, then unsigned studies, then newest."""
    unacked_critical = s.get("ai_critical") and not s.get("ai_alert_acknowledged")
    return (0 if unacked_critical else 1, 0 if s.get("report_status") != "final" else 1)


@router.get("/studies")
def search_studies(
    request: Request,
    db: Session = Depends(get_db), user: User = Depends(current_user),
    patient_name: str = Query("", max_length=128), patient_id: str = Query("", max_length=64),
    accession: str = Query("", max_length=64), description: str = Query("", max_length=128),
    modality: str = Query("", max_length=64), date_from: str = Query("", max_length=8),
    date_to: str = Query("", max_length=8),
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
    sort: str = Query("date", pattern="^(date|priority)$"),
):
    q: dict[str, str] = {}
    if patient_name:
        q["PatientName"] = _wild(patient_name)
    if patient_id:
        q["PatientID"] = _wild(patient_id)
    if accession:
        q["AccessionNumber"] = _wild(accession)
    if description:
        q["StudyDescription"] = _wild(description)
    if modality:
        mods = [m.strip().upper() for m in modality.split(",") if m.strip().isalnum()]
        if mods:
            q["ModalitiesInStudy"] = "\\".join(mods)
    if date_from or date_to:
        for d in (date_from, date_to):
            if d and not _DATE.match(d):
                raise HTTPException(400, "Dates must be YYYYMMDD")
        q["StudyDate"] = f"{date_from}-{date_to}"
    results = orthanc.find_studies(q, limit=limit, since=offset)
    studies = [study_summary(s) for s in results]
    studies.sort(key=lambda s: (s["study_date"], s["study_time"]), reverse=True)
    studies = _attach_status(db, studies)
    if sort == "priority":
        studies.sort(key=priority_key)  # stable: keeps newest-first within each group
    if q and not request.headers.get("x-pacs-background"):  # patient lookups are PHI queries
        audit(db, request, user, "study.search", None, None,
              {"filters": {k: v for k, v in q.items()}, "results": len(studies)})
    return studies


@router.get("/studies/{study_id}")
def get_study(study_id: str, request: Request, db: Session = Depends(get_db),
              user: User = Depends(current_user)):
    s = study_summary(orthanc.study(study_id))
    series = []
    for se in orthanc.study_series(study_id):
        t = se.get("MainDicomTags", {})
        inst = se.get("Instances", [])
        series.append({
            "id": se["ID"], "series_uid": t.get("SeriesInstanceUID", ""),
            "number": t.get("SeriesNumber", ""), "modality": t.get("Modality", ""),
            "description": t.get("SeriesDescription", ""), "body_part": t.get("BodyPartExamined", ""),
            "instance_count": len(inst), "first_instance": inst[0] if inst else None,
        })
    series.sort(key=lambda x: int(x["number"]) if str(x["number"]).isdigit() else 0)
    s["series"] = series
    audit(db, request, user, "study.view", "study", study_id)
    return _attach_status(db, [s])[0]


@router.get("/series/{series_id}/instances")
def get_series_instances(series_id: str, user: User = Depends(current_user)):
    out = []
    for i in orthanc.series_instances(series_id):
        t = i.get("MainDicomTags", {})
        out.append({"id": i["ID"], "number": t.get("InstanceNumber", ""),
                    "frames": int(t.get("NumberOfFrames", "1") or 1)})
    return out


@router.get("/instances/{instance_id}/preview")
def instance_preview(instance_id: str, frame: int = Query(0, ge=0),
                     user: User = Depends(current_user)):
    data, ctype = orthanc.get_bytes(f"/instances/{instance_id}/frames/{frame}/preview")
    return Response(content=data, media_type=ctype,
                    headers={"Cache-Control": "private, max-age=600"})


@router.get("/instances/{instance_id}/tags")
def instance_tags(instance_id: str, user: User = Depends(current_user)):
    return orthanc.instance_tags(instance_id)


@router.post("/upload")
async def upload(request: Request, files: list[UploadFile] = File(...),
                 db: Session = Depends(get_db),
                 user: User = Depends(require_roles("admin", "radiologist", "technologist"))):
    """Upload DICOM files (or .zip archives of DICOM files) into the archive."""
    results = {"stored": 0, "already_stored": 0, "failed": 0, "studies": set(), "errors": []}
    limit = settings.max_upload_mb * 1024 * 1024

    def store(name: str, data: bytes) -> None:
        if len(data) < 132 or (data[128:132] != b"DICM" and not name.lower().endswith(".dcm")):
            # Not a Part-10 file; Orthanc may still accept raw datasets ending in .dcm
            results["failed"] += 1
            results["errors"].append(f"{name}: not a DICOM file")
            return
        r = orthanc.store_instance(data)
        status = r.get("Status")
        if status == "Success":
            results["stored"] += 1
        elif status == "AlreadyStored":
            results["already_stored"] += 1
        else:
            results["failed"] += 1
            results["errors"].append(f"{name}: {r.get('Error', status)}")
            return
        if r.get("ParentStudy"):
            results["studies"].add(r["ParentStudy"])

    total = 0
    for f in files:
        data = await f.read(limit + 1)
        total += len(data)
        if len(data) > limit or total > limit:
            results["failed"] += 1
            results["errors"].append(f"{f.filename}: upload larger than {settings.max_upload_mb} MB")
            continue
        if zipfile.is_zipfile(io.BytesIO(data)):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    infos = [i for i in zf.infolist()
                             if not i.is_dir() and i.file_size and "__MACOSX" not in i.filename]
                    unpacked = sum(i.file_size for i in infos)
                    if len(infos) > MAX_ZIP_ENTRIES or unpacked > limit or \
                            any(i.compress_size and i.file_size / i.compress_size > MAX_ZIP_RATIO
                                for i in infos):
                        results["failed"] += 1
                        results["errors"].append(f"{f.filename}: archive too large or suspicious")
                        continue
                    for info in infos:
                        store(info.filename, zf.read(info))
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
                results["failed"] += 1
                results["errors"].append(f"{f.filename}: unreadable or encrypted zip")
        else:
            store(f.filename or "file", data)

    results["studies"] = sorted(results["studies"])
    results["errors"] = results["errors"][:50]
    audit(db, request, user, "study.upload", "study", None,
          {k: results[k] for k in ("stored", "already_stored", "failed", "studies")})
    return results


@router.get("/studies/{study_id}/archive")
def download_study(study_id: str, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_roles("admin", "radiologist"))):
    audit(db, request, user, "study.download", "study", study_id)
    c = orthanc.client()
    req = c.build_request("GET", orthanc.safe_path(f"/studies/{study_id}/archive"))
    resp = c.send(req, stream=True)
    if resp.status_code != 200:
        resp.close()
        raise HTTPException(502, "Archive error")
    return StreamingResponse(resp.iter_bytes(), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="study-{study_id[:8]}.zip"'},
                             background=None)


@router.delete("/studies/{study_id}")
def delete_study(study_id: str, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("admin"))):
    s = study_summary(orthanc.study(study_id))
    orthanc.delete(f"/studies/{study_id}")
    purged = purge_derived_data(db, study_id)
    audit(db, request, user, "study.delete", "study", study_id,
          {"study_uid": s["study_uid"], "accession": s["accession"], "purged": purged})
    return {"ok": True}


def purge_derived_data(db: Session, study_id: str) -> dict:
    """Remove data derived from a deleted study (AI analyses, AI chat, cached
    de-identified renders). Signed reports are kept: they are part of the legal
    medical record and fall under the retention policy, not study deletion."""
    analyses = list(db.scalars(select(AIAnalysis).where(AIAnalysis.study_id == study_id)))
    instance_ids = {img.get("instance_id") for a in analyses for img in (a.images or [])
                    if isinstance(img, dict)}
    chats = list(db.scalars(select(ChatMessage).where(ChatMessage.study_id == study_id)))
    for row in analyses + chats:
        db.delete(row)
    draft = db.scalar(select(Report).where(Report.study_id == study_id, Report.status != "final"))
    if draft:
        db.delete(draft)
    db.commit()
    removed = 0
    if os.path.isdir(settings.ai_cache_dir):
        for name in os.listdir(settings.ai_cache_dir):
            if name.split("_")[0] in instance_ids:
                try:
                    os.remove(os.path.join(settings.ai_cache_dir, name))
                    removed += 1
                except OSError:
                    pass
    return {"ai_analyses": len(analyses), "chat_messages": len(chats),
            "draft_report": bool(draft), "cached_images": removed}


class SendIn(BaseModel):
    modality: str


@router.post("/studies/{study_id}/send")
def send_study(study_id: str, body: SendIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_roles("admin", "radiologist", "technologist"))):
    """C-STORE the study to a registered remote DICOM node (workstation, other PACS)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", body.modality):
        raise HTTPException(400, "Invalid modality name")
    r = orthanc.post(f"/modalities/{body.modality}/store",
                     json={"Resources": [study_id], "Synchronous": True}, timeout=600)
    audit(db, request, user, "study.send", "study", study_id, {"modality": body.modality})
    return r
