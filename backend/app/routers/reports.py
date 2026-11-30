from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import audit, current_user, require_roles
from ..db import get_db
from ..models import AIAnalysis, Report, User, utcnow

router = APIRouter(prefix="/api/reports", tags=["reports"])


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
            "signed_at": r.signed_at.isoformat() if r.signed_at else None}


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
