from fastapi.testclient import TestClient

from app.main import app

ADMIN = ("admin@example.org", "AdminPass123!")
ADMIN_NEW = "Adm1n-strong-passphrase"


def login(c, email, password, new_password=None):
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    if r.json().get("must_change_password") and new_password:
        r = c.post("/api/auth/password", json={"current_password": password, "new_password": new_password})
        assert r.status_code == 200, r.text
    return r


def admin_login(c):
    """Sign in as the bootstrap admin, changing the initial password the first time."""
    r = c.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN_NEW})
    if r.status_code != 200:
        login(c, *ADMIN, new_password=ADMIN_NEW)


def test_auth_roles_and_audit():
    with TestClient(app) as c:
        assert c.get("/api/studies").status_code == 401
        assert c.post("/api/auth/login", json={"email": "admin@example.org", "password": "wrong"}).status_code == 401
        r = c.post("/api/auth/login", json={"email": "admin@example.org", "password": "AdminPass123!"})
        assert r.status_code == 200 and r.json()["role"] == "admin"
        # The bootstrap password must be replaced before anything else works
        assert r.json()["must_change_password"] is True
        assert c.get("/api/studies").status_code == 403
        assert c.get("/api/auth/verify").status_code == 403
        r = c.post("/api/auth/password", json={"current_password": "AdminPass123!", "new_password": ADMIN_NEW})
        assert r.status_code == 200
        assert c.get("/api/auth/verify").status_code == 204
        r = c.post("/api/users", json={"email": "v@example.org", "name": "V", "password": "viewer-pass-2026x", "role": "viewer"})
        assert r.status_code == 200
        assert c.get("/api/ai/status").json()["enabled"] is False
        actions = [a["action"] for a in c.get("/api/admin/audit").json()]
        assert "auth.login_failed" in actions and "user.create" in actions

        c.post("/api/auth/logout")
        login(c, "v@example.org", "viewer-pass-2026x", new_password="viewer-own-pass-2026")
        assert c.get("/api/users").status_code == 403
        assert c.post("/api/ai/studies/x/analyze", json={}).status_code == 403
        assert c.put("/api/reports/x", json={"findings": "a"}).status_code == 403


def test_report_sign_addendum_and_templates():
    with TestClient(app) as c:
        admin_login(c)
        assert len(c.get("/api/report-templates").json()) >= 8  # seeded defaults
        assert c.post("/api/reports/s1/addenda", json={"text": "x"}).status_code == 409  # no report yet
        assert c.put("/api/reports/s1", json={"findings": "F", "impression": "I"}).status_code == 200
        assert c.post("/api/reports/s1/addenda", json={"text": "x"}).status_code == 409  # not signed
        assert c.post("/api/reports/s1/sign").json()["status"] == "final"
        assert c.put("/api/reports/s1", json={"findings": "changed"}).status_code == 409
        r = c.post("/api/reports/s1/addenda", json={"text": "Addendum text"}).json()
        assert [a["text"] for a in r["addenda"]] == ["Addendum text"]
        t = c.post("/api/report-templates", json={"name": "Mine", "modality": "us", "findings": "a"}).json()
        assert t["modality"] == "US"
        assert c.delete(f"/api/report-templates/{t['id']}").status_code == 200
