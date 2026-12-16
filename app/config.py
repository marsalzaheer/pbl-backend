"""Application settings loaded from environment / .env (pydantic-settings)."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_ENV: str = "development"
    MONGO_URI: str = "mongomock://memory"
    MONGO_DB: str = "smartpak"
    JWT_SECRET: str = "smartpak-dev-secret-change-me-0123456789abcdef"
    JWT_ACCESS_MINUTES: int = 60
    JWT_REFRESH_DAYS: int = 7
    CORS_ORIGINS: str = "http://localhost:5173"
    FRONTEND_URL: str = "http://localhost:5173"
    PUBLIC_API_URL: str = "http://localhost:8000"
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "SmartPak <no-reply@smartpak.pk>"
    CURRENCY: str = "PKR"
    OUTBOX_DIR: str = "outbox"
    AUTO_SEED: bool = True
    RATE_LIMIT_ENABLED: bool = True

    @property
    def cors_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip() and "<" not in o]

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.lower() == "production"

    @property
    def smtp_enabled(self) -> bool:
        return bool(self.SMTP_USER)

    @property
    def use_mock_db(self) -> bool:
        return self.MONGO_URI.startswith("mongomock")


settings = Settings()

if settings.is_production and (len(settings.JWT_SECRET) < 32 or "change" in settings.JWT_SECRET.lower()):
    raise RuntimeError("Set JWT_SECRET to a long random value (32+ characters) before running with APP_ENV=production")
