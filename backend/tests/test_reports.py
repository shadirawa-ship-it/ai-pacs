from app.models import ReportTemplate
from app.pdf import render_report_pdf
from app.routers.reports import template_score


def t(mod, kws):
    return ReportTemplate(name="x", modality=mod, keywords=kws, findings="", impression="")


def test_template_score():
    assert template_score(t("CT", "chest,lung"), ["CT"], "CT CHEST WITH CONTRAST LUNG") == 16
    assert template_score(t("CT", "head,brain"), ["CT"], "CT CHEST") == 10
    assert template_score(t("MR", "brain"), ["CT"], "CT HEAD") == -1
    assert template_score(t("CR", "chest"), ["DX"], "XR CHEST") == 13  # CR/DX interchangeable
    assert template_score(t(None, ""), ["US"], "") == 0


def test_pdf_render():
    study = {"patient_name": "DEMO ALICE", "patient_id": "DEMO0001", "patient_birth_date": "19650412",
             "patient_sex": "F", "description": "CT CHEST", "study_date": "20261129",
             "accession": "ACC1", "modalities": ["CT"], "referring_physician": "DR X"}
    report = {"status": "final", "findings": "Nodule <6mm> & stable", "impression": "1. Stable.",
              "signed_by": "Dr Y", "signed_at": "2026-11-30T09:00:00+00:00", "ai_assisted": True,
              "addenda": [{"text": "Correction.", "author": "Dr Y", "created_at": "2026-11-30T10:00:00+00:00"}]}
    pdf = render_report_pdf("Demo Hospital", study, report)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1500
