"""Order handling shared by the web UI, HL7 v2 and FHIR: create, update, cancel,
keep the modality worklist in step, and link arriving studies to their order."""
from __future__ import annotations

import logging
import os
import re
import secrets
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import worklist
from .config import settings
from .models import Order

log = logging.getLogger("pacs.orders")

PRIORITIES = ("routine", "urgent", "stat")
EDITABLE = ("patient_id", "issuer", "patient_name", "patient_birth_date", "patient_sex", "modality",
            "station_aet", "scheduled_at", "procedure_code", "procedure_description",
            "requested_procedure_id", "referring_physician", "reason", "priority", "placer_order")

# Words in a procedure name that identify the modality, checked in order.
_MODALITY_WORDS = [
    (r"\bPET\b|\bPET/CT\b", "PT"),
    (r"\bCTA?\b|COMPUTED TOMOGRAPHY", "CT"),
    (r"\bMR[IA]?\b|MAGNETIC", "MR"),
    (r"\bUS\b|ULTRASOUND|SONO|DOPPLER|ECHO", "US"),
    (r"MAMMO|\bMG\b|TOMOSYNTHESIS", "MG"),
    (r"ANGIO|\bCATH|CORONARY|\bXA\b|FLUORO", "XA"),
    (r"\bNM\b|NUCLEAR|SCINT|BONE SCAN|SPECT|\bMIBI\b|\bMDP\b", "NM"),
    (r"X-?RAY|\bXR\b|RADIOGRAPH|\bCR\b|\bDX\b|\bCXR\b", "CR"),
]


def guess_modality(text: str) -> str:
    up = (text or "").upper()
    for pat, mod in _MODALITY_WORDS:
        if re.search(pat, up):
            return mod
    return ""


def dicom_name(family: str, given: str = "", middle: str = "") -> str:
    parts = [p.strip() for p in (family, given, middle)]
    while parts and not parts[-1]:
        parts.pop()
    return "^".join(parts)


def clean_date(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits[:8] if len(digits) >= 8 else ""


def new_accession(db: Session) -> str:
    for _ in range(20):
        acc = datetime.now().strftime("%y%m%d") + f"{secrets.randbelow(10**6):06d}"
        if db.scalar(select(Order.id).where(Order.accession == acc)) is None:
            return acc
    raise RuntimeError("could not allocate an accession number")


def _normalize(data: dict) -> dict:
    out = {k: v for k, v in data.items() if k in EDITABLE and v is not None}
    for k in ("modality", "station_aet", "patient_sex"):
        if k in out:
            out[k] = str(out[k]).strip().upper()
    if "patient_sex" in out and out["patient_sex"] not in ("M", "F", "O"):
        out["patient_sex"] = ""
    if "patient_birth_date" in out:
        out["patient_birth_date"] = clean_date(out["patient_birth_date"])
    if "priority" in out:
        p = str(out["priority"]).lower()
        out["priority"] = p if p in PRIORITIES else "routine"
    if not out.get("modality") and data.get("procedure_description"):
        out["modality"] = guess_modality(data["procedure_description"])
    return out


def create_or_update(db: Session, data: dict, source: str, user_id: int | None = None) -> tuple[Order, bool]:
    """Create an order, or update the one with the same accession. Returns (order, created)."""
    acc = (data.get("accession") or "").strip()
    fields = _normalize(data)
    existing = db.scalar(select(Order).where(Order.accession == acc)) if acc else None
    if existing:
        if existing.status in ("completed", "cancelled") and data.get("status") != "scheduled":
            raise ValueError(f"order {acc} is {existing.status}")
        for k, v in fields.items():
            setattr(existing, k, v)
        if data.get("status") == "scheduled":
            existing.status = "scheduled"
        o, created = existing, False
    else:
        if not fields.get("modality"):
            raise ValueError("modality is required (or a procedure name that names it)")
        if not fields.get("patient_id") or not fields.get("patient_name"):
            raise ValueError("patient ID and name are required")
        fields.setdefault("scheduled_at", datetime.now().replace(microsecond=0))
        o = Order(accession=acc or new_accession(db), source=source, created_by=user_id,
                  study_instance_uid=(data.get("study_instance_uid") or worklist.new_study_uid()),
                  status="scheduled", **fields)
        if not o.requested_procedure_id:
            o.requested_procedure_id = o.accession
        db.add(o)
        created = True
    db.commit()
    db.refresh(o)
    worklist.sync(o)
    return o, created


def set_status(db: Session, o: Order, status: str) -> Order:
    o.status = status
    db.commit()
    worklist.sync(o)
    return o


def find(db: Session, accession: str = "", placer: str = "") -> Order | None:
    if accession:
        o = db.scalar(select(Order).where(Order.accession == accession))
        if o:
            return o
    if placer:
        return db.scalar(select(Order).where(Order.placer_order == placer).order_by(Order.id.desc()))
    return None


def link_study(db: Session, study_id: str, study_uid: str, accession: str) -> Order | None:
    """Mark the matching open order completed when its images arrive."""
    conds = [Order.study_instance_uid == study_uid] if study_uid else []
    if accession:
        conds.append(Order.accession == accession)
    if not conds:
        return None
    o = db.scalar(select(Order).where(or_(*conds), Order.status.in_(("scheduled", "in_progress")))
                  .order_by(Order.id.desc()))
    if not o:
        return None
    o.study_id = study_id
    set_status(db, o, "completed")
    log.info("Study %s completed order %s", study_id, o.accession)
    return o


def order_for_study(db: Session, study_id: str) -> Order | None:
    return db.scalar(select(Order).where(Order.study_id == study_id).order_by(Order.id.desc()))


def resync_worklist(db: Session) -> int:
    """Rewrite the worklist folder from the database (on start-up)."""
    folder = settings.worklist_dir
    if not folder:
        return 0
    os.makedirs(folder, exist_ok=True)
    scheduled = list(db.scalars(select(Order).where(Order.status == "scheduled")))
    keep = {worklist.wl_filename(o.accession) for o in scheduled}
    for name in os.listdir(folder):
        if name.endswith((".wl", ".tmp")) and name not in keep:
            os.remove(os.path.join(folder, name))
    for o in scheduled:
        worklist.write(o)
    return len(scheduled)


def order_out(o: Order) -> dict:
    return {"id": o.id, "accession": o.accession, "patient_id": o.patient_id, "issuer": o.issuer,
            "patient_name": o.patient_name, "patient_birth_date": o.patient_birth_date,
            "patient_sex": o.patient_sex, "modality": o.modality, "station_aet": o.station_aet,
            "scheduled_at": o.scheduled_at.isoformat(timespec="minutes"),
            "procedure_code": o.procedure_code, "procedure_description": o.procedure_description,
            "requested_procedure_id": o.requested_procedure_id,
            "referring_physician": o.referring_physician, "reason": o.reason, "priority": o.priority,
            "status": o.status, "study_instance_uid": o.study_instance_uid, "study_id": o.study_id,
            "placer_order": o.placer_order, "source": o.source,
            "created_at": o.created_at.isoformat() if o.created_at else None}
