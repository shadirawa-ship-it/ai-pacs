"""Minimal HL7 v2 order interface (ORM^O01 and OMI^O23) with ACK replies.

Supported order controls (ORC-1): NW (new), XO/SC (change), CA/DC/OC (cancel).
Field positions follow HL7 v2.3 to v2.5.1 as most RIS/HIS send them; the
values used are listed in docs/INTEGRATIONS.md.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from .. import orders
from ..config import settings
from ..models import Order

log = logging.getLogger("pacs.hl7")

CANCEL = {"CA", "DC", "OC", "CR"}
CHANGE = {"XO", "SC", "XX"}


class HL7Error(ValueError):
    pass


@dataclass
class Message:
    segments: list[list[str]]
    comp: str = "^"
    rep: str = "~"

    def seg(self, name: str) -> list[str] | None:
        return next((s for s in self.segments if s and s[0] == name), None)

    def get(self, name: str, field: int, comp: int = 1, rep: int = 1) -> str:
        """Field `field` (1-based, as in the spec), component `comp`."""
        s = self.seg(name)
        if not s:
            return ""
        idx = field  # MSH is stored with MSH-1 (the separator) at index 1, so this holds there too
        if idx >= len(s) or idx < 1:
            return ""
        reps = s[idx].split(self.rep)
        value = reps[rep - 1] if rep <= len(reps) else ""
        parts = value.split(self.comp)
        return unescape(parts[comp - 1]).strip() if comp <= len(parts) else ""


def unescape(v: str) -> str:
    return (v.replace("\\F\\", "|").replace("\\S\\", "^").replace("\\R\\", "~")
             .replace("\\T\\", "&").replace("\\E\\", "\\"))


def parse(text: str) -> Message:
    text = text.strip("\x0b\x1c\r\n ")
    if not text.startswith("MSH") or len(text) < 8:
        raise HL7Error("not an HL7 v2 message (no MSH segment)")
    fs = text[3]
    enc = text[4:8]
    lines = [ln for ln in text.replace("\r\n", "\r").replace("\n", "\r").split("\r") if ln.strip()]
    segs = []
    for ln in lines:
        parts = ln.split(fs)
        if parts[0] == "MSH":  # keep MSH-2 (encoding chars) as one field
            parts = ["MSH", fs] + parts[1:]
        segs.append(parts)
    return Message(segs, comp=enc[0], rep=enc[1] if len(enc) > 1 else "~")


def parse_ts(value: str) -> datetime | None:
    """HL7 TS (YYYYMMDD[HHMM[SS[.S]]][+/-ZZZZ]) to a naive datetime in ORDER_TIMEZONE."""
    if not value:
        return None
    v = value.strip()
    tz = None
    for sign in ("+", "-"):
        if sign in v[8:]:
            i = v.rindex(sign)
            off = v[i + 1:i + 5]
            if len(off) == 4 and off.isdigit():
                mins = int(off[:2]) * 60 + int(off[2:])
                from datetime import timedelta
                tz = timezone(timedelta(minutes=mins if sign == "+" else -mins))
            v = v[:i]
            break
    v = v.split(".")[0]
    fmt = {8: "%Y%m%d", 10: "%Y%m%d%H", 12: "%Y%m%d%H%M", 14: "%Y%m%d%H%M%S"}.get(len(v))
    if not fmt:
        return None
    try:
        dt = datetime.strptime(v, fmt)
    except ValueError:
        return None
    if tz:
        dt = dt.replace(tzinfo=tz).astimezone(ZoneInfo(settings.order_tz)).replace(tzinfo=None)
    return dt


def _priority(code: str) -> str:
    c = (code or "").upper()
    return "stat" if c in ("S", "STAT") else "urgent" if c in ("A", "ASAP", "U", "URGENT", "P") else "routine"


def order_fields(m: Message) -> dict:
    """Map an ORM/OMI message to order fields."""
    first = lambda *vals: next((v for v in vals if v), "")  # noqa: E731
    proc_code, proc_text = m.get("OBR", 4, 1), m.get("OBR", 4, 2)
    reason = "; ".join(x for x in dict.fromkeys([
        m.get("OBR", 31, 2) or m.get("OBR", 31, 1), m.get("OBR", 13), m.get("ORC", 16, 2)]) if x)
    when = first(m.get("TQ1", 7), m.get("OBR", 27, 4), m.get("ORC", 7, 4), m.get("OBR", 36), m.get("OBR", 6),
                 m.get("OBR", 7))
    ref_family, ref_given = first(m.get("OBR", 16, 2), m.get("ORC", 12, 2)), first(m.get("OBR", 16, 3), m.get("ORC", 12, 3))
    data = {
        "accession": first(m.get("IPC", 1), m.get("OBR", 18), m.get("ORC", 3), m.get("OBR", 3))[:16],
        "placer_order": first(m.get("ORC", 2), m.get("OBR", 2)),
        "patient_id": first(m.get("PID", 3), m.get("PID", 2), m.get("PID", 4)),
        "issuer": m.get("PID", 3, 4),
        "patient_name": orders.dicom_name(m.get("PID", 5, 1), m.get("PID", 5, 2), m.get("PID", 5, 3)),
        "patient_birth_date": m.get("PID", 7),
        "patient_sex": m.get("PID", 8),
        "modality": first(m.get("IPC", 5), m.get("OBR", 24)),
        "station_aet": m.get("IPC", 9),
        "requested_procedure_id": first(m.get("IPC", 2), m.get("OBR", 19))[:16],
        "procedure_code": proc_code,
        "procedure_description": first(proc_text, proc_code),
        "referring_physician": orders.dicom_name(ref_family, ref_given),
        "reason": reason,
        "priority": _priority(first(m.get("TQ1", 9), m.get("OBR", 27, 6), m.get("ORC", 7, 6), m.get("OBR", 5))),
        "study_instance_uid": first(m.get("IPC", 3), m.get("ZDS", 1)),
        "scheduled_at": parse_ts(when),
    }
    mod = data["modality"].upper()
    if mod not in {"CT", "MR", "US", "CR", "DX", "XA", "NM", "PT", "MG", "RF", "OT", "ES", "XC", "IO", "PX"}:
        data["modality"] = orders.guess_modality(f"{mod} {proc_text} {proc_code}")
    return data


def handle(db: Session, text: str) -> tuple[str, Order | None, str]:
    """Process one message. Returns (action, order, detail)."""
    m = parse(text)
    mtype = m.get("MSH", 9, 1)
    if mtype not in ("ORM", "OMI", "OMG"):
        raise HL7Error(f"unsupported message type {mtype or '?'} (expected ORM or OMI)")
    control = (m.get("ORC", 1) or "NW").upper()
    data = order_fields(m)
    if control in CANCEL:
        o = orders.find(db, data["accession"], data["placer_order"])
        if not o:
            raise HL7Error("order to cancel was not found")
        if o.status != "completed":
            orders.set_status(db, o, "cancelled")
        return "cancel", o, o.accession
    if control in CHANGE:
        o = orders.find(db, data["accession"], data["placer_order"])
        if o and not data["accession"]:
            data["accession"] = o.accession
    elif control != "NW":
        raise HL7Error(f"unsupported order control {control}")
    o, created = orders.create_or_update(db, data, source="hl7")
    return ("create" if created else "update"), o, o.accession


def ack(text: str, code: str = "AA", error: str = "") -> str:
    """Build an ACK for the given message (works even if it could not be parsed fully)."""
    try:
        m = parse(text)
        send_app, send_fac = m.get("MSH", 3), m.get("MSH", 4)
        recv_app, recv_fac = m.get("MSH", 5), m.get("MSH", 6)
        ctrl, version, trig = m.get("MSH", 10), m.get("MSH", 12) or "2.5.1", m.get("MSH", 9, 2)
    except HL7Error:
        send_app = send_fac = recv_app = recv_fac = ctrl = trig = ""
        version = "2.5.1"
    now = datetime.now().strftime("%Y%m%d%H%M%S")
    msh = "|".join(["MSH", "^~\\&", recv_app or settings.dicom_aet, recv_fac, send_app, send_fac, now, "",
                    f"ACK^{trig}^ACK" if trig else "ACK", f"ACK{now}", "P", version])
    msa = "|".join(["MSA", code, ctrl, error.replace("|", "/")[:80]])
    return msh + "\r" + msa + "\r"


def process(db: Session, text: str) -> tuple[str, dict]:
    """Handle a message and return (ack_text, summary for the audit log)."""
    try:
        action, o, acc = handle(db, text)
        log.info("HL7 %s order %s", action, acc)
        return ack(text, "AA"), {"action": action, "accession": acc, "order_id": o.id if o else None}
    except (HL7Error, ValueError) as e:
        db.rollback()
        log.warning("HL7 message rejected: %s", e)
        return ack(text, "AE", str(e)), {"error": str(e)}
    except Exception:
        db.rollback()
        log.exception("HL7 processing failed")
        return ack(text, "AR", "internal error"), {"error": "internal error"}
