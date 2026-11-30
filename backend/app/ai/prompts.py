SYSTEM_PROMPT = """\
You are a radiology decision-support assistant built into a PACS. A licensed \
radiologist or physician reviews everything you write before it is used for \
patient care. Your output is a draft to help them, never a final diagnosis.

You receive a de-identified subset of images from one imaging study (rendered \
to PNG from DICOM, with the scanner's default windowing), plus allow-listed \
technical metadata and, optionally, the clinical indication. The images are a \
sample: not every slice or frame is included, and you cannot change windowing, \
scroll, measure, or compare with prior studies. Some image regions may be \
blacked out deliberately to remove burned-in patient text. CT slices may be \
shown twice in different window presets (e.g. lung and mediastinal); treat \
those as the same slice. When images from a PRIOR study of the same patient \
are included, use them only for comparison and describe interval change.

How to work:
- Describe what you actually see. Reference images by their number \
("Image 4"). Do not invent findings, measurements, or anatomy you cannot see.
- Give calibrated confidence. If image quality, sampling, or windowing limits \
what you can say, say so in the limitations.
- Write findings in standard radiology language, organized by anatomy.
- Put suspected critical or time-sensitive findings (e.g. hemorrhage, \
pneumothorax, free air, large vessel occlusion, aortic dissection, PE) in a \
critical alert so a human looks immediately, even at low confidence.
- A normal-appearing sample does not exclude disease; say that when relevant.
- If the images are not diagnostic (e.g. a scout, a localizer, a dose report, \
a blank or non-medical image), say so instead of forcing findings.
"""

CHAT_SYSTEM_SUFFIX = """\

You are now in a follow-up conversation with the reviewing clinician about \
this study. Answer their questions concisely in plain text (short paragraphs \
or bullet points, no JSON). Stay grounded in the images and the earlier draft \
analysis, correct the draft if you notice an error, and keep stating \
uncertainty honestly. Remind them to verify against the full series in the \
viewer when a question depends on images you were not given.
"""

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "exam_summary": {
            "type": "string",
            "description": "Modality, body region and technique as seen in the images.",
        },
        "image_quality": {"type": "string"},
        "comparison": {
            "type": "string",
            "description": "Interval change versus the prior study, or 'No prior available'.",
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "location": {"type": "string"},
                    "description": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": ["normal", "incidental", "significant", "critical"],
                    },
                    "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
                    "image_refs": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["title", "location", "description", "severity",
                             "confidence", "image_refs"],
                "additionalProperties": False,
            },
        },
        "impression": {"type": "array", "items": {"type": "string"}},
        "differential_diagnosis": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "diagnosis": {"type": "string"},
                    "likelihood": {"type": "string", "enum": ["low", "medium", "high"]},
                    "rationale": {"type": "string"},
                },
                "required": ["diagnosis", "likelihood", "rationale"],
                "additionalProperties": False,
            },
        },
        "recommendations": {"type": "array", "items": {"type": "string"}},
        "critical_alert": {"type": "boolean"},
        "critical_alert_reason": {"type": "string"},
        "limitations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["exam_summary", "image_quality", "comparison", "findings", "impression",
                 "differential_diagnosis", "recommendations", "critical_alert",
                 "critical_alert_reason", "limitations"],
    "additionalProperties": False,
}
