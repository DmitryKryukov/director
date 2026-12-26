from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent
BACKEND_DIR = BASE_DIR.parent


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Director"
    app_env: str = "development"
    timezone: str = "Europe/Moscow"
    database_url: str = "sqlite:///./director.db"

    # Auth
    secret_key: str = "dev-secret-change-me-in-production"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 720
    admin_email: str = "admin@director.local"
    admin_password: str = "Admin12345!"
    admin_name: str = "Администратор"
    demo_user_email: str = "user@director.local"
    demo_user_password: str = "User12345!"
    demo_user_name: str = "Аналитик"

    # Demo mode: synthetic data instead of real Yandex API calls
    demo_mode: bool = True
    seed_demo_on_startup: bool = True
    demo_history_days: int = 730
    sync_scheduler_enabled: bool = True
    sync_demo_delay: float = 0.15

    # Token encryption (Fernet key or any passphrase; derived to a key if needed)
    token_encryption_key: str = "dev-token-encryption-key-change-me"

    # Yandex OAuth
    yandex_client_id: str = ""
    yandex_client_secret: str = ""
    yandex_redirect_uri: str = "http://localhost:8000/api/oauth/callback"
    yandex_oauth_authorize_url: str = "https://oauth.yandex.ru/authorize"
    yandex_oauth_token_url: str = "https://oauth.yandex.ru/token"
    frontend_url: str = "http://localhost:5173"

    # External APIs
    direct_api_url: str = "https://api.direct.yandex.com/json/v5"
    direct_api_sandbox_url: str = "https://api-sandbox.direct.yandex.com/json/v5"
    direct_api_sandbox: bool = False
    metrica_api_url: str = "https://api-metrika.yandex.net"
    yandex_api_timeout_seconds: float = 30.0
    yandex_api_max_retries: int = 4
    yandex_api_backoff_seconds: float = 1.0

    # Sync & retention
    retention_days: int = 730
    sync_default_days: int = 14
    sync_max_retries: int = 3
    sync_retry_backoff_seconds: float = 0.5
    scheduler_hour_msk: int = 0
    scheduler_minute_msk: int = 0
    scheduler_poll_seconds: float = 30.0

    # Public API rate limiting
    api_rate_limit_per_minute: int = 120

    # Rules configuration
    rules_config_path: str = str(BASE_DIR / "config" / "rules.json")

    # CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
