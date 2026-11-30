from __future__ import annotations

import hmac
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import orders
from ..auth import _session_user, audit, current_user, require_roles, restriction
from ..config import settings
from ..db import get_db
from ..integrations import fhir, hl7
from ..models import ORDER_STATUSES, Order, User

router = APIRouter(prefix="/api/orders", tags=["orders"])
integrations_router = APIRouter(prefix="/api", tags=["integrations"])
EDITORS = ("admin", "radiologist", "technologist")


class OrderIn(BaseModel):
    patient_id: str = Field(min_length=1, max_length=64)
    patient_name: str = Field(min_length=1, max_length=255)
    patient_birth_date: str = Field("", max_length=10)
    patient_sex: str = Field("", max_length=1)
    modality: str = Field(min_length=2, max_length=16)
    scheduled_at: datetime
    procedure_description: str = Field("", max_length=255)
    procedure_code: str = Field("", max_length=64)
    referring_physician: str = Field("", max_length=255)
    reason: str = Field("", max_length=2000)
    priority: str = "routine"
    station_aet: str = Field("", max_length=16)
    accession: str = Field("", max_length=16, pattern=r"^[A-Za-z0-9._-]*$")


class StatusIn(BaseModel):
    status: str


def _get(db: Session, order_id: int) -> Order:
    o = db.get(Order, order_id)
    if not o:
        raise HTTPException(404, "Order not found")
    return o


@router.get("")
def list_orders(db: Session = Depends(get_db), _: User = Depends(current_user),
                day: date | None = None, days: int = Query(1, ge=1, le=31), status: str = "",
                q: str = "", limit: int = Query(300, ge=1, le=1000)):
    stmt = select(Order).order_by(Order.scheduled_at, Order.id).limit(limit)
    if day:
        start = datetime.combine(day, datetime.min.time())
        stmt = stmt.where(Order.scheduled_at >= start, Order.scheduled_at < start + timedelta(days=days))
    if status:
        stmt = stmt.where(Order.status.in_(status.split(",")))
    if q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(or_(func.lower(Order.patient_name).like(like), func.lower(Order.patient_id).like(like),
                              func.lower(Order.accession).like(like),
                              func.lower(Order.procedure_description).like(like)))
    return [orders.order_out(o) for o in db.scalars(stmt)]


@router.get("/{order_id}")
def get_order(order_id: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return orders.order_out(_get(db, order_id))


@router.post("")
def create_order(body: OrderIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*EDITORS))):
    if body.accession and orders.find(db, body.accession):
        raise HTTPException(409, "An order with this accession number already exists")
    try:
        o, _ = orders.create_or_update(db, body.model_dump(), source="manual", user_id=user.id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    audit(db, request, user, "order.create", "order", o.accession, {"modality": o.modality})
    return orders.order_out(o)


@router.put("/{order_id}")
def update_order(order_id: int, body: OrderIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_roles(*EDITORS))):
    o = _get(db, order_id)
    if o.status != "scheduled":
        raise HTTPException(409, f"Order is {o.status} and can no longer be edited")
    data = body.model_dump(exclude={"accession"}) | {"accession": o.accession}
    try:
        o, _ = orders.create_or_update(db, data, source=o.source, user_id=user.id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    audit(db, request, user, "order.update", "order", o.accession)
    return orders.order_out(o)


@router.post("/{order_id}/status")
def change_status(order_id: int, body: StatusIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_roles(*EDITORS))):
    if body.status not in ORDER_STATUSES:
        raise HTTPException(422, "Unknown status")
    o = _get(db, order_id)
    if o.status == "completed" and body.status != "completed":
        raise HTTPException(409, "Order already has images")
    old = o.status
    orders.set_status(db, o, body.status)
    audit(db, request, user, "order.status", "order", o.accession, {"from": old, "to": body.status})
    return orders.order_out(o)


# ----- Interfaces for the RIS / HIS ------------------------------------------

def integration_caller(request: Request, db: Session = Depends(get_db)) -> User | None:
    """An interface engine with the integration API key, or a logged-in admin."""
    key = request.headers.get("x-api-key", "")
    if settings.integration_api_key and key and hmac.compare_digest(key, settings.integration_api_key):
        return None
    user = _session_user(request, db)
    if user and user.role == "admin" and not restriction(user):
        return user
    raise HTTPException(401, "Integration API key required")


@integrations_router.post("/hl7", response_class=Response,
                          openapi_extra={"requestBody": {"content": {"text/plain": {}}}})
async def hl7_http(request: Request, db: Session = Depends(get_db),
                   caller: User | None = Depends(integration_caller)):
    """HL7 v2 ORM/OMI message as the request body; replies with the ACK."""
    raw = (await request.body())[:1024 * 1024].decode("utf-8", errors="replace")
    reply, detail = hl7.process(db, raw)
    audit(db, request, caller, "order.hl7", "order", detail.get("accession"), {**detail, "transport": "http"})
    return Response(reply.replace("\r", "\r\n") if "crlf" in request.query_params else reply,
                    media_type="x-application/hl7-v2+er7",
                    status_code=200 if "error" not in detail else 422)


@integrations_router.post("/fhir/ServiceRequest")
@integrations_router.post("/fhir")
def fhir_service_request(request: Request, body: dict = Body(...), db: Session = Depends(get_db),
                         caller: User | None = Depends(integration_caller)):
    try:
        action, o = fhir.handle(db, body)
    except ValueError as e:
        db.rollback()
        audit(db, request, caller, "order.fhir", "order", None, {"error": str(e)})
        return Response(content=_outcome(str(e)), status_code=422, media_type="application/fhir+json")
    audit(db, request, caller, "order.fhir", "order", o.accession, {"action": action})
    return fhir.to_fhir(o)


def _outcome(msg: str) -> str:
    import json
    return json.dumps({"resourceType": "OperationOutcome",
                       "issue": [{"severity": "error", "code": "invalid", "diagnostics": msg}]})
