from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import orthanc
from ..ai import agent, service, triage
from ..auth import audit, current_user, require_roles
from ..config import settings
from ..db import SessionLocal, get_db
from ..models import AIAnalysis, ChatMessage, User, utcnow
from ..security import rate_limit

router = APIRouter(prefix="/api/ai", tags=["ai"])
log = logging.getLogger("pacs.ai")

DISCLAIMER = ("AI-generated draft for decision support only. Not a diagnosis. "
              "Must be reviewed and verified by a qualified clinician against the full study.")

AI_ROLES = ("admin", "radiologist")


def _require_ai() -> None:
    if not settings.ai_enabled:
        raise HTTPException(503, "AI assistant is not configured (set ANTHROPIC_API_KEY or AI_MOCK=true)")


def analysis_out(a: AIAnalysis) -> dict:
    return {"id": a.id, "study_id": a.study_id, "status": a.status, "model": a.model,
            "created_at": a.created_at.isoformat(), "created_by": a.created_by,
            "clinical_question": a.clinical_question, "result": a.result, "images": a.images,
            "error": a.error, "disclaimer": DISCLAIMER, "trigger": a.trigger or "manual",
            "prior_study_id": a.prior_study_id, "critical": bool(a.critical),
            "alert_acknowledged": a.alert_ack_at is not None,
            "usage": {"input_tokens": a.input_tokens, "output_tokens": a.output_tokens}}


@router.get("/status")
def ai_status(user: User = Depends(current_user)):
    return {"enabled": settings.ai_enabled, "mock": settings.ai_mock,
            "model": "mock" if settings.ai_mock else settings.ai_model,
            "max_images": settings.ai_max_images, "disclaimer": DISCLAIMER,
            "auto_triage": triage.status()}


class AnalyzeIn(BaseModel):
    clinical_question: str | None = Field(default=None, max_length=2000)
    include_prior: bool = True


@router.post("/studies/{study_id}/analyze")
def analyze_study(study_id: str, body: AnalyzeIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_roles(*AI_ROLES))):
    _require_ai()
    rate_limit(f"ai:{user.id}", settings.ai_rate_per_hour, 3600, "AI requests")
    audit(db, request, user, "ai.analyze", "study", study_id, {"deidentified": True})
    try:
        a = service.run_analysis(db, study_id, body.clinical_question, user.id,
                                 include_prior=body.include_prior)
    except agent.AIError as e:
        raise HTTPException(502, str(e)) from e
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, "AI analysis failed") from e
    return analysis_out(a)


@router.get("/alerts")
def critical_alerts(db: Session = Depends(get_db), user: User = Depends(require_roles(*AI_ROLES))):
    """Unacknowledged critical AI alerts, newest first."""
    rows = db.scalars(select(AIAnalysis).where(AIAnalysis.critical.is_(True),
                                               AIAnalysis.alert_ack_at.is_(None))
                      .order_by(AIAnalysis.id.desc()).limit(50))
    out = []
    for a in rows:
        try:
            st = orthanc.study(a.study_id)
        except HTTPException:
            continue  # study deleted
        p, t = st.get("PatientMainDicomTags", {}), st.get("MainDicomTags", {})
        out.append({"analysis_id": a.id, "study_id": a.study_id, "created_at": a.created_at.isoformat(),
                    "trigger": a.trigger or "manual",
                    "reason": (a.result or {}).get("critical_alert_reason", ""),
                    "patient_name": p.get("PatientName", "").replace("^", " ").strip(),
                    "description": t.get("StudyDescription", "")})
    return out


@router.post("/analyses/{analysis_id}/acknowledge")
def acknowledge_alert(analysis_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(require_roles(*AI_ROLES))):
    a = db.get(AIAnalysis, analysis_id)
    if not a:
        raise HTTPException(404, "Analysis not found")
    if a.alert_ack_at is None:
        a.alert_ack_by, a.alert_ack_at = user.id, utcnow()
        db.commit()
        audit(db, request, user, "ai.alert_ack", "study", a.study_id, {"analysis_id": a.id})
    return analysis_out(a)


@router.get("/studies/{study_id}/analyses")
def list_analyses(study_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(AIAnalysis).where(AIAnalysis.study_id == study_id)
                      .order_by(AIAnalysis.id.desc()))
    return [analysis_out(a) for a in rows]


@router.get("/studies/{study_id}/chat")
def get_chat(study_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*AI_ROLES))):
    rows = db.scalars(select(ChatMessage).where(ChatMessage.study_id == study_id,
                                                ChatMessage.user_id == user.id).order_by(ChatMessage.id))
    return [{"id": m.id, "role": m.role, "content": m.content, "created_at": m.created_at.isoformat()}
            for m in rows]


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@router.post("/studies/{study_id}/chat")
def chat(study_id: str, body: ChatIn, request: Request, db: Session = Depends(get_db),
         user: User = Depends(require_roles(*AI_ROLES))):
    """Follow-up Q&A about the study, streamed as Server-Sent Events."""
    _require_ai()
    rate_limit(f"ai:{user.id}", settings.ai_rate_per_hour, 3600, "AI requests")
    prior = list(db.scalars(select(ChatMessage).where(ChatMessage.study_id == study_id,
                                                      ChatMessage.user_id == user.id)
                            .order_by(ChatMessage.id)))
    db.add(ChatMessage(study_id=study_id, user_id=user.id, role="user", content=body.message))
    db.commit()
    audit(db, request, user, "ai.chat", "study", study_id)
    latest = db.scalar(select(AIAnalysis).where(AIAnalysis.study_id == study_id,
                                                AIAnalysis.status == "complete")
                       .order_by(AIAnalysis.id.desc()))
    history = [(m.role, m.content) for m in prior] + [("user", body.message)]
    user_id = user.id

    def events():
        parts: list[str] = []
        try:
            with SessionLocal() as s2:
                for chunk in agent.chat_stream(study_id, history, latest.result if latest else None,
                                               prior_lookup=service.prior_report_lookup(s2)):
                    parts.append(chunk)
                    yield f"data: {json.dumps({'type': 'delta', 'text': chunk})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"
        except agent.AIError as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)})}\n\n"
        except Exception:
            log.exception("AI chat failed")
            yield f"data: {json.dumps({'type': 'error', 'message': 'AI chat failed'})}\n\n"
        finally:
            if parts:
                with SessionLocal() as s:
                    s.add(ChatMessage(study_id=study_id, user_id=user_id, role="assistant",
                                      content="".join(parts)))
                    s.commit()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.delete("/studies/{study_id}/chat")
def clear_chat(study_id: str, db: Session = Depends(get_db), user: User = Depends(require_roles(*AI_ROLES))):
    for m in db.scalars(select(ChatMessage).where(ChatMessage.study_id == study_id,
                                                  ChatMessage.user_id == user.id)):
        db.delete(m)
    db.commit()
    return {"ok": True}
