"""De-identification helpers for anything that leaves the PACS (e.g. AI requests).

Allow-list approach: only clinically relevant, non-identifying technical tags are
kept. Names, IDs, dates, institutions, operators and free-text comments never
leave. Free text written by users (clinical question) is scrubbed for obvious
identifiers as a second line of defence.
"""
from __future__ import annotations

import re
from datetime import date

from PIL import Image, ImageDraw

# Tags safe to share: technique and anatomy, no identity.
SAFE_TAGS = [
    "Modality", "BodyPartExamined", "StudyDescription", "SeriesDescription",
    "ProtocolName", "ViewPosition", "Laterality", "ImageLaterality",
    "PatientSex", "PatientPosition", "SliceThickness", "SpacingBetweenSlices",
    "PixelSpacing", "KVP", "ExposureTime", "XRayTubeCurrent", "ContrastBolusAgent",
    "MagneticFieldStrength", "RepetitionTime", "EchoTime", "InversionTime",
    "SequenceName", "ScanningSequence", "ImageType", "Manufacturer",
    "ManufacturerModelName", "Radiopharmaceutical", "NumberOfFrames",
    "TransducerType", "ImagesInAcquisition", "Rows", "Columns",
    "PhotometricInterpretation", "ConvolutionKernel", "ReconstructionDiameter",
    "PatientSize", "PatientWeight",
]


def patient_age(tags: dict) -> str | None:
    """Return age like '54Y' from PatientAge or BirthDate/StudyDate. Ages >89 -> '90+Y'."""
    age = (tags.get("PatientAge") or "").strip()
    years: int | None = None
    if age:
        m = re.fullmatch(r"(\d{1,3})([DWMY])", age)
        if m:
            n, unit = int(m.group(1)), m.group(2)
            if unit != "Y":
                return age
            years = n
    if years is None:
        try:
            b, s = tags.get("PatientBirthDate", ""), tags.get("StudyDate", "")
            bd = date(int(b[:4]), int(b[4:6]), int(b[6:8]))
            sd = date(int(s[:4]), int(s[4:6]), int(s[6:8]))
            years = sd.year - bd.year - ((sd.month, sd.day) < (bd.month, bd.day))
        except (ValueError, IndexError):
            return None
    return "90+Y" if years >= 90 else f"{years}Y"


def safe_tags(tags: dict) -> dict:
    out: dict = {}
    for k in SAFE_TAGS:
        v = tags.get(k)
        if v not in (None, "", []):
            out[k] = v if isinstance(v, (str, int, float)) else str(v)
    age = patient_age(tags)
    if age:
        out["PatientAge"] = age
    return out


_PATTERNS = [
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[email]"),
    (re.compile(r"\b(?:\+?\d[\d\s().-]{7,}\d)\b"), "[number]"),
    (re.compile(r"\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b"), "[date]"),
    (re.compile(r"\b(?:MRN|ID|DOB|SSN|Acc(?:ession)?)\s*[:#]?\s*\S+", re.I), "[id]"),
]


def scrub_text(text: str, names: list[str] | None = None) -> str:
    """Remove obvious identifiers from free text before it is sent to the AI."""
    out = text
    for name in names or []:
        for part in re.split(r"[\^\s,]+", name):
            if len(part) >= 3:
                out = re.sub(rf"\b{re.escape(part)}\b", "[name]", out, flags=re.I)
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out


def mask_burned_in(img: Image.Image, top_fraction: float) -> Image.Image:
    """Black out the top band, where scanners usually burn in patient/hospital text."""
    if top_fraction <= 0:
        return img
    img = img.copy()
    h = int(img.height * top_fraction)
    ImageDraw.Draw(img).rectangle([0, 0, img.width, h], fill=0 if img.mode == "L" else (0, 0, 0))
    return img
