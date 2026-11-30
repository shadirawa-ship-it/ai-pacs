"""PDF rendering of radiology reports."""
from __future__ import annotations

import io
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _fmt_date(d: str) -> str:
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if d and len(d) == 8 else (d or "")


def _fmt_ts(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return iso


def _para(text: str, style) -> Paragraph:
    return Paragraph(escape(text or "").replace("\n", "<br/>"), style)


def render_report_pdf(institution: str, study: dict, report: dict) -> bytes:
    """study: study_summary dict; report: report_out dict (incl. addenda)."""
    buf = io.BytesIO()
    final = report.get("status") == "final"
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm,
                            title=f"Radiology report {study.get('accession', '')}",
                            author=report.get("signed_by") or report.get("author") or "")
    ss = getSampleStyleSheet()
    h = ParagraphStyle("h", parent=ss["Heading2"], fontSize=11, spaceBefore=10, spaceAfter=4,
                       textColor=colors.HexColor("#0b3a5b"))
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=10, leading=13.5)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=colors.HexColor("#555555"))
    story = [
        Paragraph(f"<b>{escape(institution)}</b>", ParagraphStyle("t", parent=ss["Title"], fontSize=15,
                                                                   alignment=0, spaceAfter=2)),
        Paragraph("Radiology Report" + ("" if final else " &mdash; <font color='#b91c1c'>DRAFT, NOT SIGNED</font>"),
                  ParagraphStyle("st", parent=body, fontSize=11)),
        Spacer(1, 6),
    ]
    rows = [
        ["Patient", study.get("patient_name", ""), "Study", study.get("description", "")],
        ["Patient ID", study.get("patient_id", ""), "Study date", _fmt_date(study.get("study_date", ""))],
        ["Birth date", _fmt_date(study.get("patient_birth_date", "")), "Accession", study.get("accession", "")],
        ["Sex", study.get("patient_sex", ""), "Modality", ", ".join(study.get("modalities", []))],
        ["Referring", study.get("referring_physician", ""), "", ""],
    ]
    t = Table([[_para(str(c), body if i % 2 else small) for i, c in enumerate(r)] for r in rows],
              colWidths=[24 * mm, 63 * mm, 24 * mm, 63 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f3f6f9")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#c7d2dc")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    story += [t, Paragraph("Findings", h), _para(report.get("findings", ""), body),
              Paragraph("Impression", h), _para(report.get("impression", ""), body)]

    for i, ad in enumerate(report.get("addenda") or [], start=1):
        story += [Paragraph(f"Addendum {i}", h), _para(ad["text"], body),
                  Paragraph(f"{escape(ad.get('author') or '')} &middot; {_fmt_ts(ad.get('created_at'))}", small)]

    story.append(Spacer(1, 12))
    if final:
        story.append(Paragraph(f"<b>Electronically signed by {escape(report.get('signed_by') or '')}</b> "
                               f"on {_fmt_ts(report.get('signed_at'))}", body))
    if report.get("ai_assisted"):
        story.append(Spacer(1, 4))
        story.append(Paragraph("AI decision-support software assisted in drafting this report. "
                               "All content was reviewed by the signing physician.", small))

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(18 * mm, 10 * mm, f"{study.get('patient_name', '')} · {study.get('patient_id', '')} · "
                                            f"Acc {study.get('accession', '')}")
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
