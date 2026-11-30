"""Shared AI-analysis workflow used by the API (manual runs) and auto-triage."""
from __future__ import annotations

import logging
import threading

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import orders, orthanc
from ..config import settings
from ..db import SessionLocal
from ..models import AIAnalysis, Report
from . import agent

log = logging.getLogger("pacs.ai")


def prior_report_lookup(db: Session):
    """Return a function giving the signed report text of a study, if any."""

    def lookup(study_id: str) -> str | None:
        r = db.scalar(select(Report).where(Report.study_id == study_id, Report.status == "final"))
        if not r:
            return None
        return f"FINDINGS:\n{r.findings}\n\nIMPRESSION:\n{r.impression}".strip()

    return lookup


def run_analysis(db: Session, study_id: str, question: str | None, user_id: int | None,
                 trigger: str = "manual", include_prior: bool = True) -> AIAnalysis:
    """Create an analysis record, run the agent, persist the outcome.

    Raises agent.AIError / HTTPException on failure (the record is marked failed).
    """
    a = AIAnalysis(study_id=study_id, created_by=user_id, status="pending", trigger=trigger,
                   model="mock" if settings.ai_mock else settings.ai_model,
                   clinical_question=question)
    db.add(a)
    db.commit()
    try:
        order = orders.order_for_study(db, study_id)
        out = agent.analyze(study_id, question, include_prior=include_prior,
                            prior_lookup=prior_report_lookup(db), order_reason=order.reason if order else "")
    except agent.AIError as e:
        a.status, a.error = "failed", str(e)
        db.commit()
        raise
    except HTTPException:
        a.status, a.error = "failed", "archive error"
        db.commit()
        raise
    except Exception:
        log.exception("AI analysis failed")
        a.status, a.error = "failed", "internal error"
        db.commit()
        raise
    a.status, a.result, a.images = "complete", out["result"], out["images"]
    a.model, a.request_id = out["model"], out["request_id"]
    a.input_tokens, a.output_tokens = out["usage"]
    a.prior_study_id = (out.get("prior") or {}).get("study_id")
    a.critical = bool(out["result"].get("critical_alert"))
    if not question and out.get("question"):
        a.clinical_question = out["question"]
    db.commit()
    if a.critical:
        notify_critical(a)
    return a


def notify_critical(a: AIAnalysis) -> None:
    """Fire the optional webhook for a critical AI alert (no patient identifiers)."""
    if not settings.alert_webhook_url:
        return
    try:
        mods = orthanc.study(a.study_id).get("RequestedTags", {}).get("ModalitiesInStudy", "")
    except Exception:
        mods = ""
    payload = {
        "event": "ai.critical_alert",
        "analysis_id": a.id,
        "study_id": a.study_id,
        "modalities": mods,
        "reason": (a.result or {}).get("critical_alert_reason", ""),
        "link": f"{settings.public_url}/studies/{a.study_id}",
        "note": "AI decision support. Requires immediate review by a clinician.",
    }

    def send() -> None:
        try:
            httpx.post(settings.alert_webhook_url, json=payload, timeout=10)
        except httpx.HTTPError:
            log.warning("Alert webhook failed for analysis %s", a.id)

    threading.Thread(target=send, daemon=True).start()


def run_auto(study_id: str) -> None:
    """Entry point for the triage worker (own DB session)."""
    with SessionLocal() as db:
        exists = db.scalar(select(AIAnalysis.id).where(AIAnalysis.study_id == study_id,
                                                       AIAnalysis.status.in_(("pending", "complete"))))
        if exists:
            return
        try:
            a = run_analysis(db, study_id, None, None, trigger="auto")
            log.info("Auto-triage complete for study %s (critical=%s)", study_id, a.critical)
        except Exception as e:  # already recorded on the analysis row
            log.warning("Auto-triage failed for study %s: %s", study_id, e)
