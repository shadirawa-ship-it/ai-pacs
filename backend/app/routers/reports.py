from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import orthanc
from ..auth import audit, current_user, require_roles
from ..config import settings
from ..db import get_db
from ..models import AIAnalysis, Report, ReportAddendum, ReportTemplate, User, utcnow
from ..pdf import render_report_pdf
from .studies import study_summary

router = APIRouter(prefix="/api/reports", tags=["reports"])
templates_router = APIRouter(prefix="/api/report-templates", tags=["reports"])


def report_out(r: Report | None, db: Session) -> dict | None:
    if r is None:
        return None
    author = db.get(User, r.author_id)
    signer = db.get(User, r.signed_by) if r.signed_by else None
    return {"id": r.id, "study_id": r.study_id, "status": r.status, "findings": r.findings,
            "impression": r.impression, "ai_assisted": r.ai_assisted,
            "ai_analysis_id": r.ai_analysis_id, "author": author.name if author else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            "signed_by": signer.name if signer else None,
            "signed_at": r.signed_at.isoformat() if r.signed_at else None,
            "addenda": [addendum_out(a, db) for a in db.scalars(
                select(ReportAddendum).where(ReportAddendum.report_id == r.id).order_by(ReportAddendum.id))]}


def addendum_out(a: ReportAddendum, db: Session) -> dict:
    author = db.get(User, a.author_id)
    return {"id": a.id, "text": a.text, "author": author.name if author else None,
            "created_at": a.created_at.isoformat()}


@router.get("/{study_id}")
def get_report(study_id: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    r = db.scalar(select(Report).where(Report.study_id == study_id))
    if r is not None:
        audit(db, request, user, "report.view", "study", study_id, {"report_id": r.id})
    return report_out(r, db)


class ReportIn(BaseModel):
    findings: str = Field(default="", max_length=50000)
    impression: str = Field(default="", max_length=20000)
    ai_analysis_id: int | None = None


@router.put("/{study_id}")
def save_report(study_id: str, body: ReportIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_roles("admin", "radiologist"))):
    r = db.scalar(select(Report).where(Report.study_id == study_id))
    if r and r.status == "final":
        raise HTTPException(409, "Report is signed; create an addendum instead")
    if body.ai_analysis_id is not None and not db.get(AIAnalysis, body.ai_analysis_id):
        raise HTTPException(400, "Unknown AI analysis")
    if r is None:
        r = Report(study_id=study_id, author_id=user.id)
        db.add(r)
    r.findings, r.impression = body.findings, body.impression
    if body.ai_analysis_id is not None:
        r.ai_analysis_id, r.ai_assisted = body.ai_analysis_id, True
    db.commit()
    audit(db, request, user, "report.save", "study", study_id, {"report_id": r.id})
    return report_out(r, db)


@router.post("/{study_id}/sign")
def sign_report(study_id: str, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_roles("admin", "radiologist"))):
    r = db.scalar(select(Report).where(Report.study_id == study_id))
    if r is None:
        raise HTTPException(404, "No report to sign")
    if r.status == "final":
        raise HTTPException(409, "Already signed")
    if not (r.findings.strip() or r.impression.strip()):
        raise HTTPException(400, "Report is empty")
    r.status, r.signed_by, r.signed_at = "final", user.id, utcnow()
    db.commit()
    audit(db, request, user, "report.sign", "study", study_id, {"report_id": r.id})
    return report_out(r, db)


class AddendumIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


@router.post("/{study_id}/addenda")
def add_addendum(study_id: str, body: AddendumIn, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_roles("admin", "radiologist"))):
    r = db.scalar(select(Report).where(Report.study_id == study_id))
    if r is None or r.status != "final":
        raise HTTPException(409, "Addenda can only be added to a signed report")
    a = ReportAddendum(report_id=r.id, text=body.text.strip(), author_id=user.id)
    db.add(a)
    db.commit()
    audit(db, request, user, "report.addendum", "study", study_id, {"report_id": r.id, "addendum_id": a.id})
    return report_out(r, db)


@router.get("/{study_id}/pdf")
def report_pdf(study_id: str, request: Request, db: Session = Depends(get_db),
               user: User = Depends(current_user)):
    r = db.scalar(select(Report).where(Report.study_id == study_id))
    if r is None:
        raise HTTPException(404, "No report for this study")
    study = study_summary(orthanc.study(study_id))
    data = render_report_pdf(settings.report_institution, study, report_out(r, db))
    audit(db, request, user, "report.pdf", "study", study_id, {"report_id": r.id})
    name = f"report-{study.get('accession') or study_id[:8]}.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"'})


# ----- templates --------------------------------------------------------------

def template_out(t: ReportTemplate) -> dict:
    return {"id": t.id, "name": t.name, "modality": t.modality, "keywords": t.keywords,
            "findings": t.findings, "impression": t.impression, "active": t.active}


def template_score(t: ReportTemplate, modalities: list[str], text: str) -> int:
    """Higher = better match for a study (modality match, then keyword hits)."""
    score = 0
    if t.modality:
        if t.modality.upper() in modalities or (t.modality.upper() in ("CR", "DX")
                                                  and {"CR", "DX"} & set(modalities)):
            score += 10
        else:
            return -1
    kws = [k.strip().upper() for k in (t.keywords or "").split(",") if k.strip()]
    score += sum(3 for k in kws if k in text)
    return score


@templates_router.get("")
def list_templates(study_id: str | None = None, include_inactive: bool = False,
                   db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = select(ReportTemplate).order_by(ReportTemplate.name)
    if not include_inactive:
        q = q.where(ReportTemplate.active.is_(True))
    items = list(db.scalars(q))
    if not study_id:
        return [template_out(t) for t in items]
    st = orthanc.study(study_id)
    mods = [m.upper() for m in str(st.get("RequestedTags", {}).get("ModalitiesInStudy", "")).split("\\") if m]
    text = " ".join([st.get("MainDicomTags", {}).get("StudyDescription", "")]
                    + [se.get("MainDicomTags", {}).get("BodyPartExamined", "") for se in orthanc.study_series(study_id)]).upper()
    scored = [(template_score(t, mods, text), t) for t in items]
    scored = [x for x in scored if x[0] >= 0]
    scored.sort(key=lambda x: (-x[0], x[1].name))
    best = scored[0][0] if scored else 0
    return [{**template_out(t), "suggested": sc == best and sc > 0} for sc, t in scored]


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    modality: str | None = Field(default=None, max_length=16)
    keywords: str = Field(default="", max_length=255)
    findings: str = Field(default="", max_length=50000)
    impression: str = Field(default="", max_length=20000)
    active: bool = True


@templates_router.post("")
def create_template(body: TemplateIn, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    t = ReportTemplate(**{**body.model_dump(), "modality": (body.modality or "").upper() or None})
    db.add(t)
    db.commit()
    audit(db, request, admin, "template.create", "template", str(t.id), {"name": t.name})
    return template_out(t)


@templates_router.put("/{template_id}")
def update_template(template_id: int, body: TemplateIn, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    t = db.get(ReportTemplate, template_id)
    if not t:
        raise HTTPException(404, "Template not found")
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    t.modality = (body.modality or "").upper() or None
    db.commit()
    audit(db, request, admin, "template.update", "template", str(t.id), {"name": t.name})
    return template_out(t)


@templates_router.delete("/{template_id}")
def delete_template(template_id: int, request: Request, db: Session = Depends(get_db),
                    admin: User = Depends(require_roles("admin"))):
    t = db.get(ReportTemplate, template_id)
    if not t:
        raise HTTPException(404, "Template not found")
    db.delete(t)
    db.commit()
    audit(db, request, admin, "template.delete", "template", str(template_id), {"name": t.name})
    return {"ok": True}
