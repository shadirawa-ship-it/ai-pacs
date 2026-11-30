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

    # "production" turns on fail-closed checks (see security.check_production_config)
    environment: str = os.getenv("ENVIRONMENT", "development").strip().lower()

    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-insecure-secret-change-me")
    # Key for encrypting secrets stored in the database (MFA seeds). Derived from
    # JWT_SECRET when not set; set it separately so the two can be rotated apart.
    field_encryption_key: str = os.getenv("FIELD_ENCRYPTION_KEY", "")
    session_hours: int = int(os.getenv("SESSION_HOURS", "10"))          # absolute session lifetime
    session_idle_minutes: int = int(os.getenv("SESSION_IDLE_MINUTES", "15"))  # automatic logoff
    cookie_secure: bool = _bool("COOKIE_SECURE", False)

    # Authentication hardening
    mfa_required: bool = _bool("MFA_REQUIRED", False)
    mfa_issuer: str = os.getenv("MFA_ISSUER", "AI PACS")
    password_min_length: int = int(os.getenv("PASSWORD_MIN_LENGTH", "12"))
    login_max_failures: int = int(os.getenv("LOGIN_MAX_FAILURES", "5"))
    lockout_minutes: int = int(os.getenv("LOCKOUT_MINUTES", "15"))
    login_rate_per_minute: int = int(os.getenv("LOGIN_RATE_PER_MINUTE", "10"))  # per client IP
    ai_rate_per_hour: int = int(os.getenv("AI_RATE_PER_HOUR", "60"))  # per user, analyses + chat
    api_docs_enabled: bool = _bool("API_DOCS_ENABLED", os.getenv("ENVIRONMENT", "").lower() != "production")

    # IHE ATNA: forward audit events as DICOM audit messages over syslog (RFC 5424/5425)
    audit_syslog_host: str = os.getenv("AUDIT_SYSLOG_HOST", "")
    audit_syslog_port: int = int(os.getenv("AUDIT_SYSLOG_PORT", "6514"))
    audit_syslog_tls: bool = _bool("AUDIT_SYSLOG_TLS", True)
    audit_syslog_ca_file: str = os.getenv("AUDIT_SYSLOG_CA_FILE", "")
    audit_source_id: str = os.getenv("AUDIT_SOURCE_ID", "AI-PACS")

    admin_email: str = os.getenv("ADMIN_EMAIL", "admin@example.org")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "")

    # AI
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    ai_model: str = os.getenv("AI_MODEL", "claude-opus-5-5")
    ai_effort: str = os.getenv("AI_EFFORT", "high")
    ai_chat_effort: str = os.getenv("AI_CHAT_EFFORT", "medium")
    ai_mock: bool = _bool("AI_MOCK", False)
    # Confirms a Business Associate Agreement / data processing agreement (and
    # zero data retention, if required) is in place with the AI provider. Real AI
    # calls stay disabled in production until this is set.
    ai_baa_confirmed: bool = _bool("AI_BAA_CONFIRMED", False)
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
    def production(self) -> bool:
        return self.environment in ("production", "prod")

    @property
    def ai_enabled(self) -> bool:
        if self.ai_mock:
            return True
        if not self.anthropic_api_key:
            return False
        return self.ai_baa_confirmed or not self.production


settings = Settings()
