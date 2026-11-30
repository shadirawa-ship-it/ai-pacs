"""FHIR R4 ServiceRequest intake (imaging orders) for HIS/EHR systems that speak FHIR.

Accepts a ServiceRequest whose subject Patient is contained in it, or a Bundle
with a Patient and a ServiceRequest. Status active/draft schedules the order;
revoked, completed or entered-in-error cancels it.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from .. import orders
from ..config import settings
from ..models import Order

DCM = "http://dicom.nema.org/resources/ontology/DCM"
ACSN = "ACSN"
CANCEL = {"revoked", "entered-in-error", "completed"}


class FHIRError(ValueError):
    pass


def _resources(body: dict) -> tuple[dict, dict | None]:
    rt = body.get("resourceType")
    if rt == "ServiceRequest":
        sr = body
        ref = (sr.get("subject") or {}).get("reference", "")
        patient = next((r for r in sr.get("contained", []) if r.get("resourceType") == "Patient"
                        and (not ref.startswith("#") or r.get("id") == ref[1:])), None)
        return sr, patient
    if rt == "Bundle":
        res = [e.get("resource") or {} for e in body.get("entry", [])]
        sr = next((r for r in res if r.get("resourceType") == "ServiceRequest"), None)
        patient = next((r for r in res if r.get("resourceType") == "Patient"), None)
        if not sr:
            raise FHIRError("Bundle has no ServiceRequest")
        return sr, patient
    raise FHIRError("expected a ServiceRequest or a Bundle")


def _ident(resource: dict, type_code: str | None = None) -> str:
    for i in resource.get("identifier", []):
        codes = {c.get("code") for c in (i.get("type") or {}).get("coding", [])}
        if type_code is None or type_code in codes:
            if i.get("value"):
                return str(i["value"])
    return ""


def _text(concept: dict | None) -> tuple[str, str]:
    concept = concept or {}
    coding = (concept.get("coding") or [{}])[0]
    return coding.get("code", ""), concept.get("text") or coding.get("display", "") or coding.get("code", "")


def _when(sr: dict) -> datetime | None:
    raw = sr.get("occurrenceDateTime") or (sr.get("occurrencePeriod") or {}).get("start")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise FHIRError(f"invalid occurrence date {raw!r}") from None
    if dt.tzinfo:
        dt = dt.astimezone(ZoneInfo(settings.order_tz)).replace(tzinfo=None)
    return dt


def order_fields(body: dict) -> tuple[dict, str]:
    sr, patient = _resources(body)
    if not patient:
        raise FHIRError("the Patient must be contained in the ServiceRequest or included in the Bundle")
    name = (patient.get("name") or [{}])[0]
    given = name.get("given") or []
    code, proc = _text(sr.get("code"))
    modality = ""
    for concept in [sr.get("code") or {}] + list(sr.get("category") or []) + list(sr.get("orderDetail") or []):
        for c in concept.get("coding", []):
            if c.get("system") == DCM and c.get("code"):
                modality = c["code"]
    reasons = [_text(r)[1] for r in sr.get("reasonCode", [])] + [n.get("text", "") for n in sr.get("note", [])]
    gender = {"male": "M", "female": "F", "other": "O"}.get(patient.get("gender", ""), "")
    data = {
        "accession": _ident(sr, ACSN)[:16],
        "placer_order": _ident(sr, "PLAC") or _ident(sr) or str(sr.get("id", "")),
        "patient_id": _ident(patient, "MR") or _ident(patient),
        "patient_name": orders.dicom_name(name.get("family", ""), given[0] if given else "",
                                          given[1] if len(given) > 1 else "") or name.get("text", ""),
        "patient_birth_date": patient.get("birthDate", ""),
        "patient_sex": gender,
        "modality": modality,
        "procedure_code": code,
        "procedure_description": proc,
        "referring_physician": (sr.get("requester") or {}).get("display", ""),
        "reason": "; ".join(r for r in reasons if r),
        "priority": {"stat": "stat", "asap": "urgent", "urgent": "urgent"}.get(sr.get("priority", ""), "routine"),
        "scheduled_at": _when(sr),
    }
    return data, sr.get("status", "active")


def handle(db: Session, body: dict) -> tuple[str, Order]:
    data, status = order_fields(body)
    if status in CANCEL:
        o = orders.find(db, data["accession"], data["placer_order"])
        if not o:
            raise FHIRError("order to cancel was not found")
        if o.status != "completed":
            orders.set_status(db, o, "cancelled")
        return "cancel", o
    if status not in ("active", "draft", "on-hold"):
        raise FHIRError(f"unsupported ServiceRequest status {status!r}")
    if not data["accession"]:
        existing = orders.find(db, "", data["placer_order"])
        if existing:
            data["accession"] = existing.accession
    o, created = orders.create_or_update(db, data, source="fhir")
    return ("create" if created else "update"), o


def to_fhir(o: Order) -> dict:
    """The stored order as a ServiceRequest, so the sender learns the accession and Study UID."""
    status = {"scheduled": "active", "in_progress": "active", "completed": "completed",
              "cancelled": "revoked"}[o.status]
    return {
        "resourceType": "ServiceRequest", "id": str(o.id), "status": status, "intent": "order",
        "identifier": [
            {"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": ACSN}]},
             "value": o.accession},
            *([{"type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203", "code": "PLAC"}]},
                "value": o.placer_order}] if o.placer_order else []),
        ],
        "code": {"coding": [{"code": o.procedure_code}] if o.procedure_code else [], "text": o.procedure_description},
        "category": [{"coding": [{"system": DCM, "code": o.modality}]}],
        "occurrenceDateTime": o.scheduled_at.isoformat(),
        "priority": {"stat": "stat", "urgent": "urgent"}.get(o.priority, "routine"),
        "extension": [{"url": "urn:ai-pacs:study-instance-uid", "valueString": o.study_instance_uid}],
    }
