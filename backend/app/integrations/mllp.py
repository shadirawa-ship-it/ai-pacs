"""HL7 v2 over MLLP (TCP, <VT> message <FS><CR> framing), as interface engines
and RIS/HIS systems send orders. Runs as a background thread in the API."""
from __future__ import annotations

import logging
import socketserver
import threading

from ..auth import audit
from ..config import settings
from ..db import SessionLocal
from . import hl7

log = logging.getLogger("pacs.mllp")
VT, FS, CR = b"\x0b", b"\x1c", b"\x0d"
MAX_MESSAGE = 1024 * 1024

_server: socketserver.ThreadingTCPServer | None = None


def frame(text: str) -> bytes:
    return VT + text.encode("utf-8") + FS + CR


class Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        ip = self.client_address[0]
        if settings.hl7_allowed_ips and ip not in settings.hl7_allowed_ips:
            log.warning("Refused HL7 connection from %s (not in HL7_ALLOWED_IPS)", ip)
            return
        self.request.settimeout(60)
        buf = b""
        while True:
            try:
                chunk = self.request.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            if len(buf) > MAX_MESSAGE:
                log.warning("HL7 message from %s too large; closing", ip)
                return
            while FS in buf:
                raw, _, buf = buf.partition(FS)
                buf = buf.removeprefix(CR)
                start = raw.find(VT)
                if start < 0:
                    continue
                text = raw[start + 1:].decode("utf-8", errors="replace")
                with SessionLocal() as db:
                    reply, detail = hl7.process(db, text)
                    audit(db, None, None, "order.hl7", "order", detail.get("accession"),
                          {**detail, "ip": ip, "transport": "mllp"})
                self.request.sendall(frame(reply))


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start() -> None:
    global _server
    if _server:
        return
    # All interfaces *inside the container*. Exposure on the host is decided by the
    # compose port mapping (HL7_BIND, default 127.0.0.1) and HL7_ALLOWED_IPS.
    _server = _Server(("0.0.0.0", settings.hl7_mllp_port), Handler)  # nosec B104
    threading.Thread(target=_server.serve_forever, name="hl7-mllp", daemon=True).start()
    log.info("HL7 MLLP listener on port %s", settings.hl7_mllp_port)


def stop() -> None:
    global _server
    if _server:
        _server.shutdown()
        _server.server_close()
        _server = None
