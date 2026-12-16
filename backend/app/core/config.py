
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PeaOps"
    environment: str = "development"
    database_url: str = "sqlite:///./peaops.db"
    secret_key: str = "change-me"
    default_currency: str = "INR"
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    token_issuer: str = "peaops"
    token_audience: str = "peaops-api"
    sso_state_seconds: int = 300
    allowed_origins: str = "http://localhost:5173"
    trust_proxy_headers: bool = False
    peawork_allowed_hosts: str = ""
    gst_api_base_url: str = ""
    gst_api_token: str = ""
    report_scheduler_enabled: bool = False
    # Shared-state backend for rate limiting + scheduler election. Empty =
    # legacy single-process behaviour (in-process limiter, scheduler runs
    # in every replica — only safe with one replica).
    redis_url: str = ""
    scheduler_lock_ttl_seconds: int = 600
    auto_create_schema: bool = True
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_tls: bool = True
    model_config = SettingsConfigDict(env_prefix="PEAOPS_", env_file=".env", extra="ignore")
settings = Settings()
