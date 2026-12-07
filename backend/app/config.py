"""Runtime settings. Values come from the environment, not from source code."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT_DIR / ".env"


class Settings(BaseSettings):
    app_env: str = "development"
    secret_key: str
    cookie_secure: bool = False
    trust_proxy: bool = False
    expose_dev_tokens: bool = False

    database_url: str
    database_admin_url: str | None = None
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: str = "http://localhost:3000"

    credentials_key: str | None = None
    ai_provider: str = "auto"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_transcribe_model: str = "whisper-1"
    speech_max_bytes: int = 8_000_000
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_model: str = "qwen2.5:3b"
    ollama_timeout_seconds: int = Field(default=60, ge=1, le=120)

    openclaw_enabled: bool = False
    openclaw_docker_container: str = "Project2"
    openclaw_timeout_seconds: int = Field(default=45, ge=5, le=120)
    openclaw_webhook_secret: str | None = None
    openclaw_external_account_id: str = "openclaw-whatsapp"

    meta_app_secret: str | None = None
    meta_verify_token: str | None = None
    meta_graph_api_version: str = "v27.0"
    telegram_webhook_secret: str | None = None

    billing_webhook_secret: str | None = None
    allow_unpaid_plan_changes: bool = False

    session_hours: int = Field(default=12, ge=1, le=72)
    trial_days: int = Field(default=14, ge=1, le=30)
    grace_days: int = Field(default=3, ge=0, le=14)

    public_app_url: str = "http://localhost:3000"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_tls: bool = True

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE) if ENV_FILE.exists() else None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("database_url", "database_admin_url", mode="before")
    @classmethod
    def sqlalchemy_driver(cls, value: object) -> object:
        # Render hands out postgresql:// URLs. SQLAlchemy needs the psycopg driver named.
        if not isinstance(value, str) or not value:
            return value
        if value.startswith("postgres://"):
            return "postgresql+psycopg://" + value[len("postgres://"):]
        if value.startswith("postgresql://"):
            return "postgresql+psycopg://" + value[len("postgresql://"):]
        return value

    @field_validator("secret_key")
    @classmethod
    def secret_key_length(cls, value: str) -> str:
        if len(value) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        return value

    @field_validator("ai_provider")
    @classmethod
    def known_provider(cls, value: str) -> str:
        allowed = {"auto", "mock", "openai", "ollama"}
        if value not in allowed:
            raise ValueError(f"AI_PROVIDER must be one of {sorted(allowed)}")
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def ollama_base_url_http(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")) or any(char.isspace() for char in cleaned):
            raise ValueError("OLLAMA_BASE_URL must be an http or https URL")
        return cleaned

    @field_validator("ollama_model")
    @classmethod
    def ollama_model_present(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 200 or any(char.isspace() for char in cleaned):
            raise ValueError("OLLAMA_MODEL must be a non-empty model name")
        return cleaned

    @model_validator(mode="after")
    def production_cookies(self) -> "Settings":
        if self.app_env == "production" and not self.cookie_secure:
            raise ValueError("COOKIE_SECURE must be true when APP_ENV is production")
        if self.app_env == "production" and self.expose_dev_tokens:
            raise ValueError("EXPOSE_DEV_TOKENS must be false in production")
        if self.app_env == "production" and self.allow_unpaid_plan_changes:
            raise ValueError("ALLOW_UNPAID_PLAN_CHANGES must be false in production")
        if self.app_env == "production" and not self.trust_proxy:
            raise ValueError("TRUST_PROXY must be true when APP_ENV is production")
        if self.app_env == "production" and not self.public_app_url.startswith("https://"):
            raise ValueError("PUBLIC_APP_URL must start with https:// in production")
        if self.app_env == "production" and any(not origin.startswith("https://") for origin in self.cors_origin_list):
            raise ValueError("CORS_ORIGINS must list https origins in production")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def resolved_ai_provider(self) -> str:
        if self.ai_provider == "auto":
            return "openai" if self.openai_api_key else "mock"
        return self.ai_provider

    @property
    def mail_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_host.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
