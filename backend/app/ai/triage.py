"""Archive watcher: follow Orthanc's change feed for studies that have finished
arriving ("StableStudy"), link each to its order, and (with AUTO_TRIAGE) queue
an AI analysis.

Runs as a background thread inside the API process. Run a single API replica
with AUTO_TRIAGE enabled (or move this into its own worker service).
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from .. import orders, orthanc
from ..config import settings
from ..db import SessionLocal
from ..models import KeyValue
from . import service

log = logging.getLogger("pacs.triage")
SEQ_KEY = "orthanc_change_seq"

_stop = threading.Event()
_thread: threading.Thread | None = None
_pool: ThreadPoolExecutor | None = None
_queued: set[str] = set()
_lock = threading.Lock()


def _get_seq() -> int | None:
    with SessionLocal() as db:
        kv = db.get(KeyValue, SEQ_KEY)
        return int(kv.value) if kv else None


def _set_seq(seq: int) -> None:
    with SessionLocal() as db:
        kv = db.get(KeyValue, SEQ_KEY)
        if kv:
            kv.value = str(seq)
        else:
            db.add(KeyValue(key=SEQ_KEY, value=str(seq)))
        db.commit()


def needed() -> bool:
    return (settings.auto_triage and settings.ai_enabled) or bool(settings.worklist_dir)


def link_order(study_id: str, st: dict) -> None:
    tags = st.get("MainDicomTags", {})
    with SessionLocal() as db:
        orders.link_study(db, study_id, tags.get("StudyInstanceUID", ""), tags.get("AccessionNumber", ""))


def wants(study_id: str, st: dict | None = None) -> bool:
    if not (settings.auto_triage and settings.ai_enabled):
        return False
    st = st or orthanc.study(study_id)
    mods = str(st.get("RequestedTags", {}).get("ModalitiesInStudy", ""))
    return bool({m.upper() for m in mods.split("\\") if m} & set(settings.auto_triage_modalities))


def enqueue(study_id: str) -> bool:
    with _lock:
        if study_id in _queued or _pool is None:
            return False
        _queued.add(study_id)

    def job() -> None:
        try:
            service.run_auto(study_id)
        finally:
            with _lock:
                _queued.discard(study_id)

    _pool.submit(job)
    return True


def poll_once(seq: int) -> int:
    """Process one page of changes after `seq`; return the new sequence number."""
    page = orthanc.get("/changes", since=seq, limit=200)
    for ch in page.get("Changes", []):
        if ch.get("ChangeType") == "StableStudy":
            try:
                st = orthanc.study(ch["ID"])
                try:
                    link_order(ch["ID"], st)
                except Exception as e:
                    log.warning("Order link failed for study %s: %s", ch["ID"], e)
                if wants(ch["ID"], st):
                    enqueue(ch["ID"])
                    log.info("Queued auto-triage for study %s", ch["ID"])
            except Exception as e:  # study may have been deleted meanwhile
                log.warning("Skipping study %s: %s", ch.get("ID"), e)
    return int(page.get("Last", seq))


def _loop() -> None:
    seq = _get_seq()
    while seq is None and not _stop.is_set():
        try:  # first run: start from "now", do not back-fill the whole archive
            seq = int(orthanc.get("/changes", last="").get("Last", 0))
            _set_seq(seq)
        except Exception as e:
            log.warning("Archive not reachable yet: %s", e)
            _stop.wait(5)
    log.info("Watching archive changes from seq %s", seq)
    while not _stop.is_set():
        try:
            new = poll_once(seq)
            if new != seq:
                seq = new
                _set_seq(seq)
                continue  # drain backlog quickly
        except Exception as e:
            log.warning("Change feed error: %s", e)
        _stop.wait(settings.auto_triage_poll_seconds)


def start() -> None:
    global _thread, _pool
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="triage")
    _thread = threading.Thread(target=_loop, name="triage-watch", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    if _pool:
        _pool.shutdown(wait=False, cancel_futures=True)


def status() -> dict:
    return {"enabled": bool(_thread and _thread.is_alive() and settings.auto_triage and settings.ai_enabled),
            "queued": len(_queued)}
