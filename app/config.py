"""Application settings, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


def _database_url() -> str:
    url = _env("DATABASE_URL", "sqlite:///./pace.db")
    # Hosts like Render/Heroku give postgres:// or postgresql:// URLs; use the psycopg 3 driver.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass(frozen=True)
class Settings:
    app_env: str = field(default_factory=lambda: _env("APP_ENV", "development"))
    database_url: str = field(default_factory=_database_url)
    # Key used by Pace staff / rider app for operations endpoints (/v1/ops/...)
    admin_api_key: str = field(default_factory=lambda: _env("PACE_ADMIN_API_KEY", ""))
    max_delivery_attempts: int = field(default_factory=lambda: int(_env("MAX_DELIVERY_ATTEMPTS", "3")))
    otp_max_tries: int = field(default_factory=lambda: int(_env("OTP_MAX_TRIES", "5")))
    bulk_limit: int = field(default_factory=lambda: int(_env("BULK_LIMIT", "500")))
    webhook_timeout_seconds: float = field(default_factory=lambda: float(_env("WEBHOOK_TIMEOUT_SECONDS", "10")))
    webhook_retries: int = field(default_factory=lambda: int(_env("WEBHOOK_RETRIES", "3")))
    termii_api_key: str = field(default_factory=lambda: _env("TERMII_API_KEY", "").strip())
    termii_sender_id: str = field(default_factory=lambda: _env("TERMII_SENDER_ID", "").strip())
    termii_base_url: str = field(default_factory=lambda: _env("TERMII_BASE_URL", "https://api.ng.termii.com").strip())
    termii_channel: str = field(default_factory=lambda: _env("TERMII_CHANNEL", "dnd").strip())

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


settings = Settings()
