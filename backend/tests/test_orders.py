import os
from datetime import datetime
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ.setdefault("ADMIN_PASSWORD", "AdminPass123!")

from fastapi.testclient import TestClient  # noqa: E402
from pydicom import dcmread  # noqa: E402

from app import orders, worklist  # noqa: E402
from app.integrations import fhir, hl7  # noqa: E402
from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402


def _fresh_db():
    engine.dispose()  # another test module may have deleted the file under open connections
    if os.path.exists("test.db"):
        os.remove("test.db")


setup_module = teardown_module = lambda: _fresh_db()  # noqa: E731

def _obr(fields: dict) -> str:
    out = ["OBR", "1"] + [""] * 40
    for i, v in fields.items():
        out[i] = v
    return "|".join(out[:max(fields) + 1])


ORM = "\r".join([
    "MSH|^~\\&|RIS|HOSP|AIPACS|RAD|20261201083000||ORM^O01|MSG0001|P|2.3",
    "PID|1||MRN123^^^HOSP||DOE^JANE^Q||19700215|F",
    "PV1|1|O",
    "ORC|NW|PLC9001|FIL9001",
    _obr({2: "PLC9001", 3: "FIL9001", 4: "CTCHEST^CT CHEST WITH CONTRAST", 7: "20261201093000",
          13: "Shortness of breath", 16: "^SMITH^ALAN", 18: "ACC9001", 24: "CT",
          27: "^^^20261201100000^^S", 31: "^Rule out PE"}),
])


def test_hl7_orm_mapping():
    m = hl7.parse(ORM)
    d = hl7.order_fields(m)
    assert d["accession"] == "ACC9001" and d["placer_order"] == "PLC9001"
    assert d["patient_id"] == "MRN123" and d["issuer"] == "HOSP"
    assert d["patient_name"] == "DOE^JANE^Q" and d["patient_birth_date"] == "19700215"
    assert d["modality"] == "CT" and d["priority"] == "stat"
    assert d["procedure_description"] == "CT CHEST WITH CONTRAST"
    assert d["referring_physician"] == "SMITH^ALAN"
    assert d["reason"] == "Rule out PE; Shortness of breath"
    assert d["scheduled_at"] == datetime(2026, 12, 1, 10, 0)


def test_hl7_timestamp_and_ack():
    assert hl7.parse_ts("202612011000+0100") == datetime(2026, 12, 1, 9, 0)  # ORDER_TIMEZONE=UTC
    assert hl7.parse_ts("20261201") == datetime(2026, 12, 1)
    assert hl7.parse_ts("garbage") is None
    a = hl7.ack(ORM, "AA").split("\r")
    assert a[0].startswith("MSH|^~\\&|AIPACS|RAD|RIS|HOSP|") and "ACK^O01" in a[0]
    assert a[1] == "MSA|AA|MSG0001|"


def test_modality_guess():
    assert orders.guess_modality("MRI brain w/o") == "MR"
    assert orders.guess_modality("US abdomen complete") == "US"
    assert orders.guess_modality("XR chest 2 views") == "CR"
    assert orders.guess_modality("Left heart cath / coronary angiography") == "XA"
    assert orders.guess_modality("PET/CT skull base to thigh") == "PT"


def test_fhir_mapping():
    body = {
        "resourceType": "ServiceRequest", "status": "active", "intent": "order", "priority": "asap",
        "contained": [{"resourceType": "Patient", "id": "p", "identifier": [{"value": "MRN5"}],
                       "name": [{"family": "Roe", "given": ["Rick"]}], "gender": "male",
                       "birthDate": "1960-01-02"}],
        "subject": {"reference": "#p"},
        "identifier": [{"type": {"coding": [{"code": "PLAC"}]}, "value": "EHR-77"}],
        "code": {"coding": [{"system": "http://loinc.org", "code": "24627-2"}], "text": "CT Chest"},
        "occurrenceDateTime": "2026-12-01T14:30:00Z",
        "reasonCode": [{"text": "Cough for 6 weeks"}],
        "requester": {"display": "Dr Who"},
    }
    d, status = fhir.order_fields(body)
    assert status == "active" and d["patient_id"] == "MRN5" and d["patient_name"] == "Roe^Rick"
    assert d["patient_sex"] == "M" and d["priority"] == "urgent" and d["placer_order"] == "EHR-77"
    assert d["scheduled_at"] == datetime(2026, 12, 1, 14, 30) and d["reason"] == "Cough for 6 weeks"


def test_worklist_file(tmp_path, monkeypatch):
    monkeypatch.setattr(worklist, "settings", SimpleNamespace(worklist_dir=str(tmp_path)))
    o = SimpleNamespace(accession="ACC/1", patient_name="DOE^JANE", patient_id="MRN1", issuer="",
                        patient_birth_date="19700215", patient_sex="F", referring_physician="",
                        procedure_description="CT chest", requested_procedure_id="", priority="stat",
                        reason="r/o PE", study_instance_uid="1.2.3.4", modality="CT", station_aet="CT01",
                        scheduled_at=datetime(2026, 12, 1, 10, 0), status="scheduled")
    path = worklist.write(o)
    assert os.path.basename(path) == "ACC_1.wl"
    ds = dcmread(path)
    assert ds.AccessionNumber == "ACC/1" and ds.StudyInstanceUID == "1.2.3.4"
    assert ds.RequestedProcedurePriority == "STAT"
    sps = ds.ScheduledProcedureStepSequence[0]
    assert sps.Modality == "CT" and sps.ScheduledStationAETitle == "CT01"
    assert sps.ScheduledProcedureStepStartDate == "20261201"
    o.status = "cancelled"
    worklist.sync(o)
    assert not os.path.exists(path)


def test_orders_api_hl7_and_fhir():
    with TestClient(app) as c:
        assert c.post("/api/hl7", content=ORM).status_code == 401  # no key, no session
        r = c.post("/api/auth/login", json={"email": "admin@example.org", "password": "AdminPass123!"})
        if r.json().get("must_change_password"):
            assert c.post("/api/auth/password", json={"current_password": "AdminPass123!",
                                                      "new_password": "Orders-test-passphrase1"}).status_code == 200
        r = c.post("/api/hl7", content=ORM)
        assert r.status_code == 200 and "MSA|AA|MSG0001" in r.text
        o = c.get("/api/orders", params={"q": "ACC9001"}).json()[0]
        assert o["status"] == "scheduled" and o["source"] == "hl7" and o["reason"].startswith("Rule out PE")

        cancel = ORM.replace("ORC|NW|", "ORC|CA|")
        assert "MSA|AA" in c.post("/api/hl7", content=cancel).text
        assert c.get(f"/api/orders/{o['id']}").json()["status"] == "cancelled"
        r = c.post("/api/hl7", content="MSH|^~\\&|X|Y|Z|W|2026||ADT^A01|1|P|2.3\rPID|1")
        assert r.status_code == 422 and "MSA|AE|1|unsupported message type ADT" in r.text

        r = c.post("/api/orders", json={"patient_id": "P9", "patient_name": "Test^Pat", "modality": "mr",
                                        "scheduled_at": "2026-12-02T08:15", "procedure_description": "MRI Brain"})
        assert r.status_code == 200
        manual = r.json()
        assert manual["modality"] == "MR" and len(manual["accession"]) == 12
        assert c.post(f"/api/orders/{manual['id']}/status", json={"status": "in_progress"}).status_code == 200
        assert c.put(f"/api/orders/{manual['id']}", json={**manual, "scheduled_at": "2026-12-02T09:00"}).status_code == 409

        fhir_body = {"resourceType": "Bundle", "type": "transaction", "entry": [
            {"resource": {"resourceType": "Patient", "identifier": [{"value": "MRN8"}], "name": [{"family": "Lee"}]}},
            {"resource": {"resourceType": "ServiceRequest", "status": "active", "intent": "order",
                          "code": {"text": "US abdomen"}, "identifier": [{"value": "EHR-1"}]}}]}
        r = c.post("/api/fhir/ServiceRequest", json=fhir_body)
        assert r.status_code == 200
        acsn = r.json()["identifier"][0]["value"]
        assert r.json()["category"][0]["coding"][0]["code"] == "US"
        fhir_body["entry"][1]["resource"]["status"] = "revoked"
        assert c.post("/api/fhir", json=fhir_body).json()["status"] == "revoked"
        assert c.get("/api/orders", params={"q": acsn}).json()[0]["status"] == "cancelled"
        assert c.post("/api/fhir", json={"resourceType": "Patient"}).status_code == 422
