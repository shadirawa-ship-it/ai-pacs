"""AI decision-support agent: selects representative images, de-identifies them,
and asks Claude for a structured draft read or a follow-up answer."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
from collections.abc import Iterator
from dataclasses import asdict, dataclass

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


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=3)


# ---------------------------------------------------------------- selection ---

def _spread(n: int, k: int) -> list[int]:
    """k indices spread evenly over range(n), avoiding the extreme edges."""
    if k >= n:
        return list(range(n))
    return sorted({int((i + 0.5) * n / k) for i in range(k)})


def select_images(study_id: str, max_images: int | None = None) -> tuple[list[SelectedImage], list[dict]]:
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
        series_meta.append(meta)

        picks: list[tuple[str, int, str]] = []
        frames = int(instances[0].get("MainDicomTags", {}).get("NumberOfFrames", "1") or 1)
        if len(instances) == 1 and frames > 1:  # cine / multi-frame (US, XA, NM)
            for f in _spread(frames, per_series):
                picks.append((instances[0]["ID"], f, f"frame {f + 1} of {frames}"))
        else:
            for i in _spread(len(instances), per_series):
                picks.append((instances[i]["ID"], 0, f"instance {i + 1} of {len(instances)}"))
        for inst_id, frame, pos in picks:
            if len(selected) >= budget:
                break
            selected.append(SelectedImage(
                index=len(selected) + 1, series_id=s["ID"], instance_id=inst_id, frame=frame,
                modality=modality, series_number=str(tags.get("SeriesNumber", "")),
                series_description=tags.get("SeriesDescription", ""), position=pos))
    return selected, series_meta


def render_image(img: SelectedImage) -> bytes:
    """Rendered, de-identified, downscaled PNG for one frame (disk-cached)."""
    cache = os.path.join(settings.ai_cache_dir, f"{img.instance_id}_{img.frame}.png")
    if os.path.exists(cache):
        with open(cache, "rb") as fh:
            return fh.read()
    raw, _ = orthanc.get_bytes(f"/instances/{img.instance_id}/frames/{img.frame}/rendered")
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

def _study_context(study_id: str) -> tuple[dict, list[str]]:
    """De-identified study-level metadata, plus patient-name parts for text scrubbing."""
    st = orthanc.study(study_id)
    tags = {**st.get("PatientMainDicomTags", {}), **st.get("MainDicomTags", {})}
    ctx = {k: v for k, v in safe_tags(tags).items() if k in ("PatientAge", "PatientSex", "StudyDescription")}
    ctx["ModalitiesInStudy"] = st.get("RequestedTags", {}).get("ModalitiesInStudy", "")
    names = [tags.get("PatientName", ""), tags.get("ReferringPhysicianName", "")]
    return ctx, [n for n in names if n]


def build_context_blocks(study_id: str, images: list[SelectedImage], series_meta: list[dict]) -> list[dict]:
    ctx, _ = _study_context(study_id)
    blocks: list[dict] = [{
        "type": "text",
        "text": ("De-identified study metadata:\n" + json.dumps(ctx, indent=1)
                 + "\n\nSeries metadata:\n" + json.dumps(series_meta, indent=1)
                 + f"\n\n{len(images)} sampled images follow."),
    }]
    for img in images:
        blocks.append({"type": "text", "text": (
            f"Image {img.index}: series {img.series_number} \"{img.series_description}\" "
            f"({img.modality}), {img.position}")})
        blocks.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/png",
            "data": base64.standard_b64encode(render_image(img)).decode()}})
    if images:  # cache the (large, stable) image prefix for follow-up questions
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks


def _final_text(message) -> str:
    texts = [b.text for b in message.content if getattr(b, "type", "") == "text"]
    if not texts:
        raise AIError("The model returned no text")
    return texts[-1]


# ----------------------------------------------------------------- analysis ---

def analyze(study_id: str, clinical_question: str | None) -> dict:
    """Run a structured draft read. Returns dict with result, images, usage."""
    images, series_meta = select_images(study_id)
    if not images:
        raise AIError("No image series found in this study")
    _, names = _study_context(study_id)
    question = scrub_text(clinical_question or "", names).strip()

    if settings.ai_mock:
        return {"result": _mock_result(images), "images": [asdict(i) for i in images],
                "model": "mock", "request_id": None, "usage": (0, 0)}

    content = build_context_blocks(study_id, images, series_meta)
    content.append({"type": "text", "text": (
        f"Clinical indication: {question or 'not provided'}\n\n"
        "Produce a draft structured read of this study for the reviewing radiologist.")})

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
    return {"result": result, "images": [asdict(i) for i in images], "model": message.model,
            "request_id": getattr(message, "_request_id", None),
            "usage": (message.usage.input_tokens, message.usage.output_tokens)}


# --------------------------------------------------------------------- chat ---

def chat_stream(study_id: str, history: list[tuple[str, str]], analysis: dict | None) -> Iterator[str]:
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

    context = build_context_blocks(study_id, images, series_meta)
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


def _mock_result(images: list[SelectedImage]) -> dict:
    mods = sorted({i.modality for i in images})
    return {
        "exam_summary": f"DEMO MODE - no AI model was called. {len(images)} images sampled ({', '.join(mods)}).",
        "image_quality": "Not assessed (demo mode).",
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
