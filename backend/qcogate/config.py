"""Runtime settings. Read from the environment and an optional repo-root .env file.

Secrets (API keys) are only read from the environment or .env. They are never logged or
written to the audit trail.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader. Existing environment variables always win. Within the file the LAST occurrence of a key
    wins, so a line appended at the end (e.g. FOLLOWUP_AFTER_S=20 for the walk-away demo) overrides an earlier one."""
    if not path.is_file():
        return
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    for key, value in values.items():
        if key not in os.environ:
            os.environ[key] = value


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    regulatory_dir: Path
    traces_dir: Path
    # inbox trigger
    inbox_mode: str  # "folder" | "imap" | "off"
    inbox_folder: Path
    imap_host: str
    imap_port: int
    imap_user: str
    imap_password: str
    poll_interval_s: int
    watch_interval_s: int
    # outbound sandbox mail
    smtp_host: str
    smtp_port: int
    smtp_from: str
    outbox_folder: Path
    mail_transport: str  # "smtp" | "folder"
    supplier_domain_allowlist: tuple[str, ...]
    max_supplier_requests_per_24h: int
    # llm
    llm_backend: str  # "openai_compat" | "replay"
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_temperature: float | None
    llm_timeout_s: float
    llm_record_dir: Path
    llm_price_in_per_mtok: float
    llm_price_out_per_mtok: float
    # run limits
    max_investigation_seconds: int
    max_llm_calls: int
    max_cost_usd: float
    max_document_mb: int
    max_pages: int
    # human-only endpoints
    admin_token: str
    # the importer's own email domains (lookalike-sender reference; never taken from message headers)
    org_domains: tuple[str, ...] = ()
    # LLM resilience: fallback models (same endpoint and key), per-model cooldown, wait-and-retry schedule
    llm_fallback_models: tuple[str, ...] = ()
    llm_cooldown_s: int = 60
    llm_wait_schedule_s: tuple[int, ...] = (60, 300, 900)
    # supplier follow-up: one reminder after silence, then escalate to a person and stop (followup.py)
    followup_enabled: bool = False
    followup_after_s: int = 172800        # 48 h
    escalate_after_s: int = 172800        # 48 h after the reminder
    followup_scan_s: int = 60
    # date-driven triggers: QCO implementation dates and BIS licence expiry (datewatch.py)
    datewatch_enabled: bool = True
    datewatch_interval_s: int = 3600
    licence_expiry_warn_days: int = 30

    @property
    def llm_models(self) -> tuple[str, ...]:
        """Primary model first, then fallbacks, without duplicates."""
        out: list[str] = []
        for m in (self.llm_model, *self.llm_fallback_models):
            if m and m not in out:
                out.append(m)
        return tuple(out)


def load_settings() -> Settings:
    _load_dotenv(REPO_ROOT / ".env")
    data_dir = Path(_env("QCOGATE_DATA_DIR", str(REPO_ROOT / "data")))
    temp_raw = _env("LLM_TEMPERATURE")
    return Settings(
        data_dir=data_dir,
        db_path=Path(_env("QCOGATE_DB", str(data_dir / "qcogate.sqlite3"))),
        regulatory_dir=Path(_env("QCOGATE_REGULATORY_DIR", str(REPO_ROOT / "regulatory_data"))),
        traces_dir=Path(_env("QCOGATE_TRACES_DIR", str(REPO_ROOT / "traces"))),
        inbox_mode=_env("INBOX_MODE", "folder"),
        inbox_folder=Path(_env("INBOX_FOLDER", str(data_dir / "inbox"))),
        imap_host=_env("IMAP_HOST", "localhost"),
        imap_port=_env_int("IMAP_PORT", 3143),
        imap_user=_env("IMAP_USER", "compliance@importer.sandbox.test"),
        imap_password=_env("IMAP_PASSWORD", "sandbox"),
        poll_interval_s=_env_int("POLL_INTERVAL_S", 10),
        watch_interval_s=_env_int("WATCH_INTERVAL_S", 15),
        smtp_host=_env("SMTP_HOST", "localhost"),
        smtp_port=_env_int("SMTP_PORT", 3025),
        smtp_from=_env("SMTP_FROM", "compliance@importer.sandbox.test"),
        outbox_folder=Path(_env("OUTBOX_FOLDER", str(data_dir / "outbox"))),
        mail_transport=_env("MAIL_TRANSPORT", "folder"),
        supplier_domain_allowlist=tuple(
            d.strip().lower() for d in _env("SUPPLIER_DOMAIN_ALLOWLIST", "sandbox.test").split(",") if d.strip()
        ),
        max_supplier_requests_per_24h=_env_int("MAX_SUPPLIER_REQUESTS_PER_24H", 1),
        llm_backend=_env("LLM_BACKEND", "openai_compat"),
        llm_base_url=_env("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai"),
        llm_api_key=_env("LLM_API_KEY"),
        llm_model=_env("LLM_MODEL"),
        llm_temperature=float(temp_raw) if temp_raw else None,
        llm_timeout_s=_env_float("LLM_TIMEOUT_S", 60.0),
        llm_record_dir=Path(_env("LLM_RECORD_DIR", str(REPO_ROOT / "traces" / "llm"))),
        llm_price_in_per_mtok=_env_float("LLM_PRICE_IN_PER_MTOK", 0.0),
        llm_price_out_per_mtok=_env_float("LLM_PRICE_OUT_PER_MTOK", 0.0),
        max_investigation_seconds=_env_int("MAX_INVESTIGATION_SECONDS", 300),
        max_llm_calls=_env_int("MAX_LLM_CALLS", 40),
        max_cost_usd=_env_float("MAX_COST_USD", 0.50),
        max_document_mb=_env_int("MAX_DOCUMENT_SIZE_MB", 20),
        max_pages=_env_int("MAX_PAGES", 30),
        admin_token=_env("ADMIN_TOKEN"),
        org_domains=tuple(d.strip().lower() for d in _env("ORG_DOMAINS", "").split(",") if d.strip()),
        llm_fallback_models=tuple(m.strip() for m in _env("LLM_MODEL_FALLBACKS", "").split(",") if m.strip()),
        llm_cooldown_s=_env_int("LLM_COOLDOWN_SECONDS", 60),
        llm_wait_schedule_s=tuple(int(x) for x in _env("LLM_WAIT_SCHEDULE", "60,300,900").split(",")
                                  if x.strip().isdigit()) or (60, 300, 900),
        followup_enabled=_env("FOLLOWUP_ENABLED", "0").strip().lower() in ("1", "true", "yes"),
        followup_after_s=_env_int("FOLLOWUP_AFTER_S", 172800),
        escalate_after_s=_env_int("ESCALATE_AFTER_S", 172800),
        followup_scan_s=_env_int("FOLLOWUP_SCAN_SECONDS", 60),
        datewatch_enabled=_env("DATEWATCH_ENABLED", "1").lower() in ("1", "true", "yes"),
        datewatch_interval_s=_env_int("DATEWATCH_INTERVAL_S", 3600),
        licence_expiry_warn_days=_env_int("LICENCE_EXPIRY_WARN_DAYS", 30),
    )
