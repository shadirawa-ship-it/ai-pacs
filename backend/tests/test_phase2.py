from sqlalchemy import create_engine, inspect, text

from app.ai.agent import SelectedImage, ct_windows
from app.routers.studies import priority_key


def test_ct_windows_by_body_part():
    assert [w[0] for w in ct_windows("CHEST", "")] == ["lung", "mediastinal"]
    assert [w[0] for w in ct_windows("", "CT HEAD WO")] == ["brain", "bone"]
    assert [w[0] for w in ct_windows("ABDOMEN", "CT A/P")] == ["soft tissue", "bone"]


def test_image_label_marks_prior_and_window():
    img = SelectedImage(index=3, series_id="s", instance_id="i", frame=0, modality="CT",
                        series_number="2", series_description="AX", position="instance 1 of 9",
                        window="lung", window_center=-600, window_width=1500, prior=True)
    assert img.label() == 'Image 3: PRIOR study, series 2 "AX" (CT), instance 1 of 9, lung window'


def test_priority_sort():
    rows = [
        {"id": "signed", "report_status": "final", "ai_critical": False},
        {"id": "unread", "report_status": None, "ai_critical": False},
        {"id": "acked", "report_status": None, "ai_critical": True, "ai_alert_acknowledged": True},
        {"id": "alert", "report_status": "final", "ai_critical": True, "ai_alert_acknowledged": False},
    ]
    assert [r["id"] for r in sorted(rows, key=priority_key)] == ["alert", "unread", "acked", "signed"]


def test_add_missing_columns(tmp_path, monkeypatch):
    from app import db as dbmod

    eng = create_engine(f"sqlite:///{tmp_path}/m.db")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE kv (key VARCHAR(64) PRIMARY KEY)"))
        c.execute(text("CREATE TABLE ai_analyses (id INTEGER PRIMARY KEY, study_id VARCHAR(64), "
                       "created_by INTEGER, model VARCHAR(64), status VARCHAR(16))"))
    monkeypatch.setattr(dbmod, "engine", eng)
    added = dbmod.add_missing_columns()
    assert "kv.value" not in added  # NOT NULL columns are never auto-added
    for col in ("trigger", "prior_study_id", "critical", "alert_ack_at"):
        assert f"ai_analyses.{col}" in added
    cols = {c["name"] for c in inspect(eng).get_columns("ai_analyses")}
    assert {"trigger", "critical"} <= cols
