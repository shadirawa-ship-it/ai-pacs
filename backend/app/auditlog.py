"""Tamper-evident audit trail with optional IHE ATNA forwarding.

* Every event is a row in `audit_log`. Each row stores a SHA-256 hash of its
  content chained to the previous row's hash, so edits or deletions are
  detectable (`verify_chain`). On PostgreSQL a trigger also rejects UPDATE,
  DELETE and TRUNCATE on the table.
* When AUDIT_SYSLOG_HOST is set, each event is also sent as a DICOM PS3.15
  audit message (the IHE ATNA format) over syslog (RFC 5424) using TLS
  (RFC 5425) to an external audit repository / SIEM, so a copy exists outside
  the application's control.
"""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import socket
import ssl
import threading
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .config import settings
from .models import AuditLog

log = logging.getLogger("pacs.audit")
_lock = threading.Lock()


# ----------------------------------------------------------------- hashing

def _norm_ts(ts: datetime) -> str:
    if ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts.isoformat(timespec="microseconds")


def row_digest(row: AuditLog, prev_hash: str) -> str:
    body = json.dumps({
        "ts": _norm_ts(row.ts), "user_id": row.user_id, "user_email": row.user_email,
        "action": row.action, "resource_type": row.resource_type, "resource_id": row.resource_id,
        "detail": row.detail, "ip": row.ip, "outcome": row.outcome,
    }, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev_hash + "|" + body).encode()).hexdigest()


def record(db: Session, *, user_id: int | None, user_email: str | None, action: str,
           resource_type: str | None, resource_id: str | None, detail: dict | None,
           ip: str | None, outcome: str = "success") -> AuditLog:
    with _lock:
        if db.get_bind().dialect.name == "postgresql":  # serialize writers across processes
            db.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        prev = db.scalar(select(AuditLog.row_hash).order_by(AuditLog.id.desc()).limit(1)) or ""
        row = AuditLog(ts=datetime.now(timezone.utc), user_id=user_id, user_email=user_email,
                       action=action, resource_type=resource_type, resource_id=resource_id,
                       detail=detail, ip=ip, outcome=outcome, prev_hash=prev)
        row.row_hash = row_digest(row, prev)
        db.add(row)
        db.commit()
    forwarder.submit(row)
    return row


def verify_chain(db: Session) -> dict:
    """Walk the whole chain. Rows written before hashing existed are skipped."""
    prev = ""
    checked = 0
    for row in db.scalars(select(AuditLog).order_by(AuditLog.id)).yield_per(1000):
        if row.row_hash is None:
            continue
        if (row.prev_hash or "") != prev or row_digest(row, prev) != row.row_hash:
            return {"ok": False, "checked": checked, "first_bad_id": row.id}
        prev = row.row_hash
        checked += 1
    return {"ok": True, "checked": checked, "first_bad_id": None}


def install_db_guards(engine) -> None:
    """Make audit_log append-only at the database level (PostgreSQL)."""
    if engine.dialect.name != "postgresql":
        return
    ddl = [
        """CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
           BEGIN RAISE EXCEPTION 'audit_log is append-only'; END $$ LANGUAGE plpgsql""",
        "DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log",
        """CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
           FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()""",
        "DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log",
        """CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
           FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only()""",
    ]
    with engine.begin() as conn:
        for stmt in ddl:
            conn.execute(text(stmt))


# ------------------------------------------------- DICOM audit message (ATNA)

# action prefix -> (EventID code, EventID meaning, EventActionCode, EventTypeCode or None)
_EVENTS: list[tuple[str, tuple[str, str, str, tuple[str, str] | None]]] = [
    ("auth.logout", ("110114", "User Authentication", "E", ("110123", "Logout"))),
    ("auth.session_expired", ("110114", "User Authentication", "E", ("110123", "Logout"))),
    ("auth.", ("110114", "User Authentication", "E", ("110122", "Login"))),
    ("app.start", ("110100", "Application Activity", "E", ("110120", "Application Start"))),
    ("app.stop", ("110100", "Application Activity", "E", ("110121", "Application Stop"))),
    ("audit.", ("110101", "Audit Log Used", "R", None)),
    ("study.search", ("110112", "Query", "E", None)),
    ("study.upload", ("110107", "Import", "C", None)),
    ("study.download", ("110106", "Export", "R", None)),
    ("study.send", ("110106", "Export", "R", None)),
    ("study.delete", ("110105", "DICOM Study Deleted", "D", None)),
    ("study.", ("110103", "DICOM Instances Accessed", "R", None)),
    ("ai.analyze", ("110106", "Export", "R", None)),
    ("ai.chat", ("110106", "Export", "R", None)),
    ("report.view", ("110110", "Patient Record", "R", None)),
    ("report.", ("110110", "Patient Record", "U", None)),
    ("privacy.", ("110110", "Patient Record", "R", None)),
    ("user.", ("110113", "Security Alert", "E", ("110137", "User Security Attributes Changed"))),
    ("modality.", ("110113", "Security Alert", "E", ("110131", "Software Configuration"))),
]


def _event_for(action: str):
    for prefix, ev in _EVENTS:
        if action.startswith(prefix):
            return ev
    return ("110110", "Patient Record", "E", None)


def dicom_audit_xml(row: AuditLog) -> str:
    code, meaning, action_code, type_code = _event_for(row.action)
    ts = row.ts if row.ts.tzinfo else row.ts.replace(tzinfo=timezone.utc)
    msg = ET.Element("AuditMessage")
    ev = ET.SubElement(msg, "EventIdentification", {
        "EventActionCode": action_code,
        "EventDateTime": ts.astimezone(timezone.utc).isoformat(timespec="milliseconds"),
        "EventOutcomeIndicator": "0" if row.outcome in (None, "success") else "4",
    })
    ET.SubElement(ev, "EventID", {"csd-code": code, "codeSystemName": "DCM", "originalText": meaning})
    if type_code:
        ET.SubElement(ev, "EventTypeCode", {"csd-code": type_code[0], "codeSystemName": "DCM",
                                           "originalText": type_code[1]})
    ET.SubElement(ev, "EventTypeCode", {"csd-code": row.action, "codeSystemName": "AI-PACS",
                                       "originalText": row.action})
    user = {"UserID": row.user_email or "system", "UserIsRequestor": "true"}
    if row.ip:
        user.update(NetworkAccessPointID=row.ip, NetworkAccessPointTypeCode="2")
    ET.SubElement(msg, "ActiveParticipant", user)
    ET.SubElement(msg, "ActiveParticipant", {"UserID": settings.audit_source_id,
                                             "UserIsRequestor": "false"})
    src = ET.SubElement(msg, "AuditSourceIdentification", {"AuditSourceID": settings.audit_source_id})
    ET.SubElement(src, "AuditSourceTypeCode", {"csd-code": "4", "codeSystemName": "DCM",
                                               "originalText": "Application Server Process"})
    if row.resource_id:
        obj = ET.SubElement(msg, "ParticipantObjectIdentification", {
            "ParticipantObjectID": row.resource_id,
            "ParticipantObjectTypeCode": "1" if row.resource_type == "user" else "2",
            "ParticipantObjectTypeCodeRole": "11" if row.resource_type == "user" else "3",
        })
        ET.SubElement(obj, "ParticipantObjectIDTypeCode", {
            "csd-code": row.resource_type or "object", "codeSystemName": "AI-PACS",
            "originalText": f"AI-PACS {row.resource_type or 'object'} id"})
    return ET.tostring(msg, encoding="unicode")


def syslog_frame(row: AuditLog) -> bytes:
    """RFC 5424 message with RFC 5425/6587 octet-counting framing."""
    pri = 10 * 8 + (5 if row.outcome in (None, "success") else 4)  # authpriv.notice / warning
    ts = (row.ts if row.ts.tzinfo else row.ts.replace(tzinfo=timezone.utc))
    host = socket.gethostname()[:255] or "-"
    msg = (f"<{pri}>1 {ts.astimezone(timezone.utc).isoformat(timespec='milliseconds')} {host} "
           f"ai-pacs - IHE+RFC-3881 - ﻿{dicom_audit_xml(row)}").encode("utf-8")
    return str(len(msg)).encode() + b" " + msg


class SyslogForwarder:
    """Best-effort background sender; never blocks or fails a user request."""

    def __init__(self) -> None:
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=10_000)
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None

    def submit(self, row: AuditLog) -> None:
        if not settings.audit_syslog_host:
            return
        try:
            self._q.put_nowait(syslog_frame(row))
        except queue.Full:
            log.error("ATNA audit queue full; event %s kept only in the database", row.id)
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="atna-syslog", daemon=True)
            self._thread.start()

    def _connect(self) -> socket.socket:
        raw = socket.create_connection((settings.audit_syslog_host, settings.audit_syslog_port),
                                       timeout=10)
        if not settings.audit_syslog_tls:
            return raw
        ctx = ssl.create_default_context(cafile=settings.audit_syslog_ca_file or None)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        return ctx.wrap_socket(raw, server_hostname=settings.audit_syslog_host)

    def _run(self) -> None:
        while True:
            frame = self._q.get()
            for attempt in range(3):
                try:
                    if self._sock is None:
                        self._sock = self._connect()
                    self._sock.sendall(frame)
                    break
                except OSError as e:
                    log.warning("ATNA syslog send failed (attempt %s): %s", attempt + 1, e)
                    if self._sock is not None:
                        try:
                            self._sock.close()
                        except OSError:
                            pass
                    self._sock = None
                    threading.Event().wait(2 * (attempt + 1))

    def drain(self, timeout: float = 5.0) -> None:
        """Wait until queued events are sent (used by tests)."""
        import time
        end = time.monotonic() + timeout
        while not self._q.empty() and time.monotonic() < end:
            time.sleep(0.05)


forwarder = SyslogForwarder()
