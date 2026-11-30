import os
import pathlib

_DB = pathlib.Path(__file__).resolve().parent.parent / "test.db"
if _DB.exists():
    _DB.unlink()

os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DB}")
os.environ["ADMIN_PASSWORD"] = "AdminPass123!"
os.environ["AI_MOCK"] = "false"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["LOGIN_RATE_PER_MINUTE"] = "1000"
os.environ.setdefault("AI_CACHE_DIR", str(_DB.parent / ".test-ai-cache"))


def pytest_sessionfinish(session, exitstatus):
    if _DB.exists():
        _DB.unlink()
