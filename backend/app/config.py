"""Runtime configuration, read from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str) -> list[str]:
    return [v.strip().upper() for v in os.getenv(name, default).split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./pacs.db")

    orthanc_url: str = os.getenv("ORTHANC_URL", "http://orthanc:8042").rstrip("/")
    orthanc_user: str = os.getenv("ORTHANC_USER", "pacs-api")
    orthanc_password: str = os.getenv("ORTHANC_PASSWORD", "change-me")
    dicom_aet: str = os.getenv("DICOM_AET", "AIPACS")
    dicom_port: int = int(os.getenv("DICOM_PORT", "4242"))
    dicom_public_host: str = os.getenv("DICOM_PUBLIC_HOST", "localhost")

    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-insecure-secret-change-me")
    session_hours: int = int(os.getenv("SESSION_HOURS", "10"))
    cookie_secure: bool = _bool("COOKIE_SECURE", False)

    admin_email: str = os.getenv("ADMIN_EMAIL", "admin@example.org")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "")

    # AI
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    ai_model: str = os.getenv("AI_MODEL", "claude-opus-5-5")
    ai_effort: str = os.getenv("AI_EFFORT", "high")
    ai_chat_effort: str = os.getenv("AI_CHAT_EFFORT", "medium")
    ai_mock: bool = _bool("AI_MOCK", False)
    ai_max_images: int = int(os.getenv("AI_MAX_IMAGES", "24"))
    ai_image_max_px: int = int(os.getenv("AI_IMAGE_MAX_PX", "1024"))
    # Modalities whose pixel data commonly carries burned-in patient text; the
    # top band of these images is blacked out before leaving the system.
    ai_mask_modalities: list[str] = field(
        default_factory=lambda: _list("AI_MASK_BURNED_IN_MODALITIES", "US,XA,RF,ES,SC,OT")
    )
    ai_mask_top_fraction: float = float(os.getenv("AI_MASK_TOP_FRACTION", "0.10"))
    ai_cache_dir: str = os.getenv("AI_CACHE_DIR", "/data/ai-cache")

    # Automatic triage: analyze studies when they become stable in the archive
    auto_triage: bool = _bool("AUTO_TRIAGE", False)
    auto_triage_modalities: list[str] = field(
        default_factory=lambda: _list("AUTO_TRIAGE_MODALITIES", "CT,MR,CR,DX,US,XA,NM,PT,MG,RF")
    )
    auto_triage_poll_seconds: int = int(os.getenv("AUTO_TRIAGE_POLL_SECONDS", "10"))
    ai_prior_max_images: int = int(os.getenv("AI_PRIOR_MAX_IMAGES", "8"))
    alert_webhook_url: str = os.getenv("ALERT_WEBHOOK_URL", "")
    public_url: str = os.getenv("PUBLIC_URL", "http://localhost:8080").rstrip("/")

    report_institution: str = os.getenv("REPORT_INSTITUTION", "Radiology Department")

    # Orders / modality worklist
    worklist_dir: str = os.getenv("WORKLIST_DIR", "")  # shared with Orthanc's Worklists plugin
    hl7_mllp_enabled: bool = _bool("HL7_MLLP_ENABLED", False)
    hl7_mllp_port: int = int(os.getenv("HL7_MLLP_LISTEN_PORT", "2575"))
    hl7_allowed_ips: list[str] = field(default_factory=lambda: _list("HL7_ALLOWED_IPS", ""))
    integration_api_key: str = os.getenv("INTEGRATION_API_KEY", "")  # for HL7/FHIR over HTTP
    order_tz: str = os.getenv("ORDER_TIMEZONE", "UTC")  # local time zone of HL7 timestamps

    max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "2048"))

    @property
    def ai_enabled(self) -> bool:
        return self.ai_mock or bool(self.anthropic_api_key)


settings = Settings()
