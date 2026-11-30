import os

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ["ADMIN_PASSWORD"] = "AdminPass123!"
os.environ["AI_MOCK"] = "false"
os.environ["ANTHROPIC_API_KEY"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def setup_module():
    if os.path.exists("test.db"):
        os.remove("test.db")


def teardown_module():
    if os.path.exists("test.db"):
        os.remove("test.db")


def test_auth_roles_and_audit():
    with TestClient(app) as c:
        assert c.get("/api/studies").status_code == 401
        assert c.post("/api/auth/login", json={"email": "admin@example.org", "password": "wrong"}).status_code == 401
        r = c.post("/api/auth/login", json={"email": "admin@example.org", "password": "AdminPass123!"})
        assert r.status_code == 200 and r.json()["role"] == "admin"
        assert c.get("/api/auth/verify").status_code == 204
        r = c.post("/api/users", json={"email": "v@example.org", "name": "V", "password": "viewerpass1", "role": "viewer"})
        assert r.status_code == 200
        assert c.get("/api/ai/status").json()["enabled"] is False
        actions = [a["action"] for a in c.get("/api/admin/audit").json()]
        assert "auth.login_failed" in actions and "user.create" in actions

        c.post("/api/auth/logout")
        c.post("/api/auth/login", json={"email": "v@example.org", "password": "viewerpass1"})
        assert c.get("/api/users").status_code == 403
        assert c.post("/api/ai/studies/x/analyze", json={}).status_code == 403
        assert c.put("/api/reports/x", json={"findings": "a"}).status_code == 403
