"""Security controls: password policy, lockout, MFA, sessions, audit integrity,
ATNA forwarding, RBAC on DICOMweb writes, upload limits, headers, config checks."""
import io
import socket
import threading
import time
import zipfile
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import orthanc, security
from app.auditlog import dicom_audit_xml, forwarder, verify_chain
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import AuditLog, User, UserSession, utcnow
from tests.test_api import admin_login, login

PW = "correct-horse-battery-9"


@contextmanager
def override(**kw):
    old = {k: getattr(settings, k) for k in kw}
    for k, v in kw.items():
        object.__setattr__(settings, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            object.__setattr__(settings, k, v)


def make_user(c, email, role="radiologist", password=PW):
    """Create a user as admin and return a fresh client signed in as them."""
    admin_login(c)
    r = c.post("/api/users", json={"email": email, "name": "Test User", "password": "Temp-pass-12345",
                                   "role": role})
    assert r.status_code == 200, r.text
    c.post("/api/auth/logout")
    login(c, email, "Temp-pass-12345", new_password=password)
    return r.json()["id"]


def test_password_policy():
    assert security.password_problems("short")
    assert security.password_problems("password1234")
    assert security.password_problems("aaaaaaaaaaaaaa")
    assert security.password_problems("jane.doe-hospital-2026", email="jane.doe@x.org")
    assert security.password_problems("Changeme-please-2026")
    assert not security.password_problems("tulip-orbit-velvet-42")
    with TestClient(app) as c:
        admin_login(c)
        r = c.post("/api/users", json={"email": "weak@example.org", "name": "W", "password": "password123",
                                       "role": "viewer"})
        assert r.status_code == 400


def test_lockout_after_repeated_failures():
    with TestClient(app) as c:
        make_user(c, "lock@example.org")
        c.post("/api/auth/logout")
        for _ in range(settings.login_max_failures):
            assert c.post("/api/auth/login", json={"email": "lock@example.org", "password": "nope-nope-nope"}).status_code == 401
        # Correct password is refused while locked, with the same generic message
        r = c.post("/api/auth/login", json={"email": "lock@example.org", "password": PW})
        assert r.status_code == 401 and "locked" in r.json()["detail"]
        admin_login(c)
        uid = next(u["id"] for u in c.get("/api/users").json() if u["email"] == "lock@example.org")
        assert c.post(f"/api/users/{uid}/unlock").status_code == 200
        c.post("/api/auth/logout")
        assert c.post("/api/auth/login", json={"email": "lock@example.org", "password": PW}).status_code == 200


def test_login_rate_limit():
    security.limiter.reset()
    with override(login_rate_per_minute=3), TestClient(app) as c:
        codes = [c.post("/api/auth/login", json={"email": "nobody@example.org", "password": "x" * 12}).status_code
                 for _ in range(4)]
        assert codes == [401, 401, 401, 429]
    security.limiter.reset()


def test_mfa_enrollment_login_and_recovery():
    with TestClient(app) as c:
        make_user(c, "mfa@example.org")
        secret = c.post("/api/auth/mfa/setup").json()["secret"]
        assert c.post("/api/auth/mfa/enable", json={"code": "000000"}).status_code == 400
        r = c.post("/api/auth/mfa/enable", json={"code": security.totp(secret)})
        assert r.status_code == 200
        recovery = r.json()["recovery_codes"]
        assert len(recovery) == 10
        with SessionLocal() as db:  # secret is encrypted at rest, codes are hashed
            u = db.scalar(select(User).where(User.email == "mfa@example.org"))
            assert secret not in u.mfa_secret and recovery[0] not in u.mfa_recovery_codes
        c.post("/api/auth/logout")

        r = c.post("/api/auth/login", json={"email": "mfa@example.org", "password": PW})
        assert r.json()["mfa_required"] is True and "id" not in r.json()
        token = r.json()["mfa_token"]
        assert c.get("/api/auth/me").status_code == 401  # no session before the second factor
        # The code used for enrollment cannot be replayed
        assert c.post("/api/auth/mfa/verify", json={"mfa_token": token, "code": security.totp(secret)}).status_code == 401
        nxt = security.totp(secret, time.time() + 30)
        assert c.post("/api/auth/mfa/verify", json={"mfa_token": token, "code": nxt}).status_code == 200
        assert c.get("/api/auth/me").json()["mfa_enabled"] is True
        c.post("/api/auth/logout")

        token = c.post("/api/auth/login", json={"email": "mfa@example.org", "password": PW}).json()["mfa_token"]
        assert c.post("/api/auth/mfa/verify", json={"mfa_token": token, "code": recovery[0]}).status_code == 200
        c.post("/api/auth/logout")
        token = c.post("/api/auth/login", json={"email": "mfa@example.org", "password": PW}).json()["mfa_token"]
        assert c.post("/api/auth/mfa/verify", json={"mfa_token": token, "code": recovery[0]}).status_code == 401


def test_mfa_required_policy_gates_access():
    with TestClient(app) as c:
        make_user(c, "needsmfa@example.org")
        with override(mfa_required=True):
            me = c.get("/api/auth/me").json()
            assert me["mfa_enrollment_required"] is True
            r = c.get("/api/studies")
            assert r.status_code == 403 and r.json()["detail"] == "mfa_enrollment_required"
            assert c.get("/api/auth/verify").status_code == 403  # OHIF/DICOMweb gated too
            secret = c.post("/api/auth/mfa/setup").json()["secret"]
            assert c.post("/api/auth/mfa/enable", json={"code": security.totp(secret)}).status_code == 200
            assert c.get("/api/auth/verify").status_code == 204


def test_session_idle_timeout_and_revocation():
    with TestClient(app) as c:
        uid = make_user(c, "idle@example.org")
        assert c.get("/api/auth/me").status_code == 200
        with SessionLocal() as db:
            for s in db.scalars(select(UserSession).where(UserSession.user_id == uid, UserSession.revoked_at.is_(None))):
                s.last_seen_at = utcnow() - timedelta(minutes=settings.session_idle_minutes + 1)
            db.commit()
        assert c.get("/api/auth/me").status_code == 401

        login(c, "idle@example.org", PW)
        other = TestClient(app)
        login(other, "idle@example.org", PW)
        # Logout revokes the server-side session even if the cookie is replayed
        cookie = dict(c.cookies)
        c.post("/api/auth/logout")
        replay = TestClient(app, cookies=cookie)
        assert replay.get("/api/auth/me").status_code == 401
        # Deactivation by an admin ends every session of that user
        assert other.get("/api/auth/me").status_code == 200
        admin_login(c)
        assert c.patch(f"/api/users/{uid}", json={"active": False}).status_code == 200
        assert other.get("/api/auth/me").status_code == 401


def test_background_polling_does_not_extend_session():
    with TestClient(app) as c:
        uid = make_user(c, "poll@example.org")
        old = utcnow() - timedelta(minutes=5)
        with SessionLocal() as db:
            for s in db.scalars(select(UserSession).where(UserSession.user_id == uid)):
                s.last_seen_at = old
            db.commit()
        c.get("/api/auth/me", headers={"X-PACS-Background": "1"})
        with SessionLocal() as db:
            s = db.scalars(select(UserSession).where(UserSession.user_id == uid,
                                                     UserSession.revoked_at.is_(None))).first()
            assert abs((s.last_seen_at.replace(tzinfo=None) - old.replace(tzinfo=None)).total_seconds()) < 1


def test_dicomweb_writes_need_upload_role():
    with TestClient(app) as c:
        make_user(c, "viewer2@example.org", role="viewer")
        assert c.get("/api/auth/verify", headers={"X-Original-Method": "GET"}).status_code == 204
        assert c.get("/api/auth/verify", headers={"X-Original-Method": "POST"}).status_code == 403
        assert c.get("/api/auth/verify", headers={"X-Original-Method": "DELETE"}).status_code == 403
        admin_login(c)
        assert c.get("/api/auth/verify", headers={"X-Original-Method": "POST"}).status_code == 204


def test_audit_chain_detects_tampering():
    with TestClient(app) as c:
        admin_login(c)
        c.get("/api/admin/audit")
        assert c.get("/api/admin/audit/verify").json()["ok"] is True
        with SessionLocal() as db:
            row = db.scalar(select(AuditLog).where(AuditLog.action == "auth.login").order_by(AuditLog.id))
            db.execute(text("UPDATE audit_log SET user_email='someone-else' WHERE id=:i"), {"i": row.id})
            db.commit()
        res = c.get("/api/admin/audit/verify").json()
        assert res["ok"] is False and res["first_bad_id"] == row.id
        with SessionLocal() as db:  # restore for the other tests
            db.execute(text("UPDATE audit_log SET user_email=:e WHERE id=:i"), {"e": row.user_email, "i": row.id})
            db.commit()
        assert c.get("/api/admin/audit/verify").json()["ok"] is True


def test_audit_csv_export_neutralizes_formulas():
    from app.routers.admin import csv_cell
    assert csv_cell("=cmd|'/c calc'!A1") == "'=cmd|'/c calc'!A1"
    assert csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert csv_cell({"a": 1}) == '{"a": 1}'
    with TestClient(app) as c:
        admin_login(c)
        r = c.get("/api/admin/audit?format=csv&action=auth.login")
        assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
        assert r.text.startswith("id,ts,user,action")


def test_atna_syslog_forwarding():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    received = bytearray()

    def serve():
        conn, _ = srv.accept()
        conn.settimeout(5)
        try:
            while b"110114" not in received:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                received.extend(chunk)
        finally:
            conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    with override(audit_syslog_host="127.0.0.1", audit_syslog_port=port, audit_syslog_tls=False), \
            TestClient(app) as c:
        c.post("/api/auth/login", json={"email": "ghost@example.org", "password": "x" * 12})
        forwarder.drain()
        t.join(5)
    srv.close()
    msg = received.decode("utf-8", "replace")
    length, _, rest = msg.partition(" ")
    assert length.isdigit()  # RFC 5425 octet counting
    assert "IHE+RFC-3881" in msg and "<AuditMessage>" in msg
    assert 'csd-code="110114"' in msg  # DCM "User Authentication"


def test_dicom_audit_message_shape():
    row = AuditLog(ts=utcnow(), user_email="dr@example.org", action="study.delete",
                   resource_type="study", resource_id="abc", ip="10.0.0.5", outcome="success")
    xml = dicom_audit_xml(row)
    assert 'csd-code="110105"' in xml and 'EventActionCode="D"' in xml
    assert 'NetworkAccessPointID="10.0.0.5"' in xml and 'ParticipantObjectID="abc"' in xml


def test_upload_rejects_zip_bomb():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.dcm", b"\0" * (20 * 1024 * 1024))
    with TestClient(app) as c:
        admin_login(c)
        r = c.post("/api/upload", files={"files": ("bomb.zip", buf.getvalue(), "application/zip")})
        assert r.status_code == 200
        assert r.json()["failed"] == 1 and "suspicious" in r.json()["errors"][0]


def test_security_headers_and_no_store():
    with TestClient(app) as c:
        r = c.get("/api/health")
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_orthanc_path_traversal_rejected():
    for bad in ("/studies/../tools/reset", "/studies/a//b", "/studies/a?x=1"):
        with pytest.raises(HTTPException):
            orthanc.safe_path(bad)
    assert orthanc.safe_path("/studies/0a1b2c3d-11111111-22222222-33333333-44444444")


def test_production_refuses_insecure_config():
    with override(environment="production"):
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            security.check_production_config()
    good = dict(environment="production", jwt_secret="k" * 20 + "Q9x" * 10, cookie_secure=True,
                public_url="https://pacs.hospital.test", orthanc_password="Zr8-long-random-orthanc",
                admin_password="", ai_mock=False, mfa_required=True)
    with override(**good):
        security.check_production_config()


def test_ai_disabled_in_production_without_baa():
    with override(environment="production", anthropic_api_key="sk-test", ai_mock=False, ai_baa_confirmed=False):
        assert settings.ai_enabled is False
    with override(environment="production", anthropic_api_key="sk-test", ai_mock=False, ai_baa_confirmed=True):
        assert settings.ai_enabled is True


def test_field_encryption_roundtrip():
    tok = security.encrypt_field("JBSWY3DPEHPK3PXP")
    assert tok.startswith("v1:") and "JBSWY3DP" not in tok
    assert security.decrypt_field(tok) == "JBSWY3DPEHPK3PXP"


def test_totp_matches_rfc6238_vector():
    # RFC 6238 appendix B, SHA-1 secret "12345678901234567890" at T=59 -> 94287082 (8 digits)
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert security.totp(secret, 59) == "287082"
