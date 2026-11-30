"""AI decision-support agent: selects representative images, de-identifies them,
and asks Claude for a structured draft read or a follow-up answer."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import date

import anthropic
from PIL import Image

from .. import orthanc
from ..config import settings
from ..deid import mask_burned_in, safe_tags, scrub_text
from .prompts import ANALYSIS_SCHEMA, CHAT_SYSTEM_SUFFIX, SYSTEM_PROMPT

log = logging.getLogger("pacs.ai")

NON_IMAGE_MODALITIES = {"SR", "PR", "KO", "SEG", "REG", "RTSTRUCT", "RTPLAN",
                        "RTDOSE", "RTRECORD", "DOC", "ECG", "HD", "AU", "FID", "PLAN"}
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# CT window presets (center, width) chosen by body part; each sampled CT slice
# is rendered in both windows so the model sees lung/bone/brain detail.
CT_WINDOWS = {
    "chest": [("lung", -600, 1500), ("mediastinal", 40, 400)],
    "head": [("brain", 40, 80), ("bone", 600, 2800)],
    "default": [("soft tissue", 50, 400), ("bone", 400, 1800)],
}
_HEAD_WORDS = ("HEAD", "BRAIN", "SKULL", "CRANI", "SINUS", "ORBIT", "FACE", "TEMPORAL")
_CHEST_WORDS = ("CHEST", "THORAX", "LUNG", "PULMON", "CTPA", "CORONARY", "CARDIAC", "HEART")

# Free-text order tags that often carry the clinical indication (scrubbed before use)
INDICATION_TAGS = ("ReasonForStudy", "RETIRED_ReasonForStudy", "ReasonForTheRequestedProcedure",
                   "RequestedProcedureDescription", "AdmittingDiagnosesDescription")


class AIError(Exception):
    pass


@dataclass
class SelectedImage:
    index: int  # 1-based, as referenced by the model ("Image 3")
    series_id: str
    instance_id: str
    frame: int
    modality: str
    series_number: str
    series_description: str
    position: str  # e.g. "instance 12 of 40" or "frame 5 of 60"
    window: str | None = None  # CT preset name
    window_center: int | None = None
    window_width: int | None = None
    prior: bool = False

    def label(self) -> str:
        w = f", {self.window} window" if self.window else ""
        p = "PRIOR study, " if self.prior else ""
        return (f"Image {self.index}: {p}series {self.series_number} \"{self.series_description}\" "
                f"({self.modality}), {self.position}{w}")


@dataclass
class PriorInfo:
    study_id: str
    description: str
    months_before: int
    report: str | None = None
    images: list[SelectedImage] = field(default_factory=list)
    series_meta: list[dict] = field(default_factory=list)


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=3)


# ---------------------------------------------------------------- selection ---

def _spread(n: int, k: int) -> list[int]:
    """k indices spread evenly over range(n), avoiding the extreme edges."""
    if k >= n:
        return list(range(n))
    return sorted({int((i + 0.5) * n / k) for i in range(k)})


def ct_windows(body_part: str, description: str) -> list[tuple[str, int, int]]:
    text = f"{body_part} {description}".upper()
    if any(w in text for w in _HEAD_WORDS):
        return CT_WINDOWS["head"]
    if any(w in text for w in _CHEST_WORDS):
        return CT_WINDOWS["chest"]
    return CT_WINDOWS["default"]


def select_images(study_id: str, max_images: int | None = None, start_index: int = 1,
                  prior: bool = False) -> tuple[list[SelectedImage], list[dict]]:
    """Pick representative images across the study's image series.

    Returns the selection and per-series de-identified metadata.
    """
    budget = max_images or settings.ai_max_images
    series = [s for s in orthanc.study_series(study_id)
              if s.get("MainDicomTags", {}).get("Modality", "").upper() not in NON_IMAGE_MODALITIES
              and s.get("Instances")]

    def snum(s: dict) -> int:
        try:
            return int(s["MainDicomTags"].get("SeriesNumber", "0"))
        except ValueError:
            return 0

    series.sort(key=snum)
    if len(series) > budget:  # keep the largest series, then restore order
        keep = {s["ID"] for s in sorted(series, key=lambda s: -len(s["Instances"]))[:budget]}
        series = [s for s in series if s["ID"] in keep]

    per_series = max(1, budget // max(1, len(series)))
    selected: list[SelectedImage] = []
    series_meta: list[dict] = []
    for s in series:
        tags = s.get("MainDicomTags", {})
        modality = tags.get("Modality", "OT").upper()
        instances = orthanc.series_instances(s["ID"])
        if not instances:
            continue
        try:
            meta = safe_tags(orthanc.instance_tags(instances[0]["ID"]))
        except Exception:  # metadata is best effort
            meta = {"Modality": modality}
        meta["SeriesNumber"] = tags.get("SeriesNumber", "")
        meta["NumberOfInstances"] = len(instances)
        if prior:
            meta["Prior"] = True
        series_meta.append(meta)

        windows: list[tuple[str | None, int | None, int | None]] = [(None, None, None)]
        if modality == "CT":
            windows = list(ct_windows(meta.get("BodyPartExamined", ""),
                                      f"{tags.get('SeriesDescription', '')} {meta.get('StudyDescription', '')}"))
        n_positions = max(1, per_series // len(windows))

        picks: list[tuple[str, int, str]] = []
        frames = int(instances[0].get("MainDicomTags", {}).get("NumberOfFrames", "1") or 1)
        if len(instances) == 1 and frames > 1:  # cine / multi-frame (US, XA, NM)
            for f in _spread(frames, n_positions):
                picks.append((instances[0]["ID"], f, f"frame {f + 1} of {frames}"))
        else:
            for i in _spread(len(instances), n_positions):
                picks.append((instances[i]["ID"], 0, f"instance {i + 1} of {len(instances)}"))
        for inst_id, frame, pos in picks:
            for wname, wc, ww in windows:
                if len(selected) >= budget:
                    break
                selected.append(SelectedImage(
                    index=start_index + len(selected), series_id=s["ID"], instance_id=inst_id,
                    frame=frame, modality=modality, series_number=str(tags.get("SeriesNumber", "")),
                    series_description=tags.get("SeriesDescription", ""), position=pos,
                    window=wname, window_center=wc, window_width=ww, prior=prior))
    return selected, series_meta


def render_image(img: SelectedImage) -> bytes:
    """Rendered, de-identified, downscaled PNG for one frame (disk-cached)."""
    suffix = f"_w{img.window_center}_{img.window_width}" if img.window else ""
    cache = os.path.join(settings.ai_cache_dir, f"{img.instance_id}_{img.frame}{suffix}.png")
    if os.path.exists(cache):
        with open(cache, "rb") as fh:
            return fh.read()
    params = {}
    if img.window:
        params = {"window-center": img.window_center, "window-width": img.window_width}
    raw, _ = orthanc.get_bytes(f"/instances/{img.instance_id}/frames/{img.frame}/rendered", **params)
    pil = Image.open(io.BytesIO(raw))
    pil = pil.convert("RGB") if pil.mode not in ("L", "RGB") else pil
    if img.modality in settings.ai_mask_modalities:
        pil = mask_burned_in(pil, settings.ai_mask_top_fraction)
    pil.thumbnail((settings.ai_image_max_px, settings.ai_image_max_px))
    buf = io.BytesIO()
    pil.save(buf, format="PNG", optimize=True)
    data = buf.getvalue()
    try:
        os.makedirs(settings.ai_cache_dir, exist_ok=True)
        with open(cache, "wb") as fh:
            fh.write(data)
    except OSError:
        pass
    return data


# ------------------------------------------------------------------ context ---

def _parse_date(d: str) -> date | None:
    try:
        return date(int(d[:4]), int(d[4:6]), int(d[6:8]))
    except (ValueError, IndexError, TypeError):
        return None


def _study_context(study_id: str) -> tuple[dict, list[str]]:
    """De-identified study-level metadata, plus patient-name parts for text scrubbing."""
    st = orthanc.study(study_id)
    tags = {**st.get("PatientMainDicomTags", {}), **st.get("MainDicomTags", {})}
    ctx = {k: v for k, v in safe_tags(tags).items() if k in ("PatientAge", "PatientSex", "StudyDescription")}
    ctx["ModalitiesInStudy"] = st.get("RequestedTags", {}).get("ModalitiesInStudy", "")
    names = [tags.get("PatientName", ""), tags.get("ReferringPhysicianName", "")]
    return ctx, [n for n in names if n]


def order_indication(study_id: str) -> str:
    """Clinical indication from the order tags of the first instance, if any."""
    try:
        first = orthanc.get(f"/studies/{study_id}/instances")[0]["ID"]
        tags = orthanc.instance_tags(first)
    except Exception:
        return ""
    parts = [str(tags[t]).strip() for t in INDICATION_TAGS if tags.get(t)]
    return "; ".join(dict.fromkeys(p for p in parts if p))


def find_prior(study_id: str) -> tuple[str, str, int] | None:
    """Most relevant earlier study of the same patient: (study_id, description, months_before).

    Prefers a prior sharing a modality with the current study; otherwise the most recent.
    """
    st = orthanc.study(study_id)
    pid = st.get("PatientMainDicomTags", {}).get("PatientID", "")
    cur_date = _parse_date(st.get("MainDicomTags", {}).get("StudyDate", ""))
    cur_mods = set(str(st.get("RequestedTags", {}).get("ModalitiesInStudy", "")).split("\\"))
    if not pid or not cur_date:
        return None
    candidates = []
    for s in orthanc.post("/tools/find", json={
            "Level": "Study", "Query": {"PatientID": pid}, "Expand": True,
            "RequestedTags": ["ModalitiesInStudy"]}):
        if s["ID"] == study_id or s.get("PatientMainDicomTags", {}).get("PatientID") != pid:
            continue
        d = _parse_date(s.get("MainDicomTags", {}).get("StudyDate", ""))
        if not d or d >= cur_date:
            continue
        mods = set(str(s.get("RequestedTags", {}).get("ModalitiesInStudy", "")).split("\\"))
        candidates.append((bool(mods & cur_mods), d, s))
    if not candidates:
        return None
    _, d, best = max(candidates, key=lambda c: (c[0], c[1]))
    months = (cur_date.year - d.year) * 12 + (cur_date.month - d.month)
    return best["ID"], best.get("MainDicomTags", {}).get("StudyDescription", ""), max(0, months)


def build_context_blocks(study_id: str, images: list[SelectedImage], series_meta: list[dict],
                         prior: PriorInfo | None = None) -> list[dict]:
    ctx, _ = _study_context(study_id)
    blocks: list[dict] = [{
        "type": "text",
        "text": ("De-identified study metadata:\n" + json.dumps(ctx, indent=1)
                 + "\n\nSeries metadata:\n" + json.dumps(series_meta, indent=1)
                 + f"\n\n{len(images)} sampled images of the CURRENT study follow."),
    }]
    for img in images:
        blocks.append({"type": "text", "text": img.label()})
        blocks.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/png",
            "data": base64.standard_b64encode(render_image(img)).decode()}})
    if prior and prior.images:
        txt = (f"PRIOR study for comparison: \"{prior.description}\", performed about "
               f"{prior.months_before} months before the current study.\n"
               f"Prior series metadata:\n{json.dumps(prior.series_meta, indent=1)}")
        if prior.report:
            txt += f"\n\nSigned report of the prior study (de-identified):\n{prior.report}"
        txt += f"\n\n{len(prior.images)} sampled images of the PRIOR study follow."
        blocks.append({"type": "text", "text": txt})
        for img in prior.images:
            blocks.append({"type": "text", "text": img.label()})
            blocks.append({"type": "image", "source": {
                "type": "base64", "media_type": "image/png",
                "data": base64.standard_b64encode(render_image(img)).decode()}})
    if len(blocks) > 1:  # cache the (large, stable) image prefix for follow-up questions
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks


def load_prior(study_id: str, start_index: int, prior_report: str | None = None,
               prior_lookup=None) -> PriorInfo | None:
    """Find and sample the prior study. `prior_lookup(prior_study_id)` may return its report text."""
    found = find_prior(study_id)
    if not found:
        return None
    pid, desc, months = found
    images, meta = select_images(pid, settings.ai_prior_max_images, start_index=start_index, prior=True)
    if not images:
        return None
    _, names = _study_context(study_id)
    report = prior_report if prior_report is not None else (prior_lookup(pid) if prior_lookup else None)
    return PriorInfo(study_id=pid, description=desc, months_before=months,
                     report=scrub_text(report, names) if report else None,
                     images=images, series_meta=meta)


def _final_text(message) -> str:
    texts = [b.text for b in message.content if getattr(b, "type", "") == "text"]
    if not texts:
        raise AIError("The model returned no text")
    return texts[-1]


# ----------------------------------------------------------------- analysis ---

def analyze(study_id: str, clinical_question: str | None, include_prior: bool = True,
            prior_lookup=None, order_reason: str = "") -> dict:
    """Run a structured draft read. Returns dict with result, images, usage, prior."""
    images, series_meta = select_images(study_id)
    if not images:
        raise AIError("No image series found in this study")
    _, names = _study_context(study_id)
    question = (clinical_question or "").strip() or order_reason.strip() or order_indication(study_id)
    question = scrub_text(question, names).strip()
    prior = load_prior(study_id, len(images) + 1, prior_lookup=prior_lookup) if include_prior else None
    all_images = images + (prior.images if prior else [])
    prior_out = ({"study_id": prior.study_id, "description": prior.description,
                  "months_before": prior.months_before} if prior else None)

    if settings.ai_mock:
        return {"result": _mock_result(images, prior), "images": [asdict(i) for i in all_images],
                "model": "mock", "request_id": None, "usage": (0, 0), "prior": prior_out,
                "question": question}

    content = build_context_blocks(study_id, images, series_meta, prior)
    content.append({"type": "text", "text": (
        f"Clinical indication: {question or 'not provided'}\n\n"
        + ("Compare with the prior study where relevant (new, resolved, larger, smaller, stable). "
           if prior else "No prior study is available for comparison. ")
        + "Produce a draft structured read of the CURRENT study for the reviewing radiologist.")})

    try:
        with _client().beta.messages.stream(
            model=settings.ai_model,
            max_tokens=32000,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=SYSTEM_PROMPT,
            output_config={"effort": settings.ai_effort,
                           "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}},
            messages=[{"role": "user", "content": content}],
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIStatusError as e:
        raise AIError(f"AI service error ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AIError("Could not reach the AI service") from e

    if message.stop_reason == "refusal":
        raise AIError("The AI declined to analyze this study")
    if message.stop_reason == "max_tokens":
        raise AIError("The AI response was cut off; try again")
    try:
        result = json.loads(_final_text(message))
    except json.JSONDecodeError as e:
        raise AIError("The AI returned malformed output") from e
    return {"result": result, "images": [asdict(i) for i in all_images], "model": message.model,
            "request_id": getattr(message, "_request_id", None),
            "usage": (message.usage.input_tokens, message.usage.output_tokens),
            "prior": prior_out, "question": question}


# --------------------------------------------------------------------- chat ---

def chat_stream(study_id: str, history: list[tuple[str, str]], analysis: dict | None,
                include_prior: bool = True, prior_lookup=None) -> Iterator[str]:
    """Stream the assistant's answer to the last user message in `history`.

    history: [(role, text), ...] ending with the new user question.
    """
    images, series_meta = select_images(study_id)
    _, names = _study_context(study_id)
    history = [(r, scrub_text(t, names) if r == "user" else t) for r, t in history]

    if settings.ai_mock:
        yield ("[DEMO MODE - no AI model called] I would answer your question about "
               f"this study using {len(images)} sampled images. Configure ANTHROPIC_API_KEY "
               "to enable real answers.")
        return

    prior = load_prior(study_id, len(images) + 1, prior_lookup=prior_lookup) if include_prior else None
    context = build_context_blocks(study_id, images, series_meta, prior)
    if analysis:
        context.append({"type": "text", "text": "Earlier draft analysis:\n" + json.dumps(analysis)})
    messages: list[dict] = []
    for i, (role, text) in enumerate(history):
        if i == 0:
            messages.append({"role": "user", "content": context + [{"type": "text", "text": text}]})
        else:
            messages.append({"role": role, "content": text})

    try:
        with _client().beta.messages.stream(
            model=settings.ai_model,
            max_tokens=16000,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=SYSTEM_PROMPT + CHAT_SYSTEM_SUFFIX,
            output_config={"effort": settings.ai_chat_effort},
            messages=messages,
        ) as stream:
            for text in stream.text_stream:
                yield text
            final = stream.get_final_message()
            if final.stop_reason == "refusal":
                yield "\n\n[The AI declined to answer this question.]"
    except anthropic.APIStatusError as e:
        raise AIError(f"AI service error ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AIError("Could not reach the AI service") from e


def _mock_result(images: list[SelectedImage], prior: PriorInfo | None) -> dict:
    mods = sorted({i.modality for i in images})
    return {
        "exam_summary": f"DEMO MODE - no AI model was called. {len(images)} images sampled ({', '.join(mods)}).",
        "image_quality": "Not assessed (demo mode).",
        "comparison": (f"Prior \"{prior.description}\" from about {prior.months_before} months earlier "
                       f"was found and {len(prior.images)} of its images were sampled (demo mode, not compared)."
                       if prior else "No prior study available."),
        "findings": [{
            "title": "Demo finding", "location": "N/A",
            "description": "This placeholder shows how AI findings appear. Set ANTHROPIC_API_KEY and AI_MOCK=false for real analysis.",
            "severity": "incidental", "confidence": "low", "image_refs": [1]}],
        "impression": ["Demo output only. Not a clinical interpretation."],
        "differential_diagnosis": [],
        "recommendations": ["Configure the AI service to enable decision support."],
        "critical_alert": False, "critical_alert_reason": "",
        "limitations": ["Demo mode: images were selected but not analyzed."],
    }
