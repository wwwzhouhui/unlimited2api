from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    upstream_base_url: str = "https://unlimited.surf"
    unlimited_surf_api_key: str | None = None
    worker_api_key: str | None = None
    request_timeout_seconds: float = 120
    cors_allow_origins: str = Field(default="*")

    # Admin / persistence
    data_dir: str = "data"
    secret_key: str = Field(default="unlimited2api-default-secret-change-me")
    admin_token_ttl_seconds: int = 3600
    log_retention_days: int = 30

    @property
    def cors_origins(self) -> list[str]:
        if self.cors_allow_origins.strip() == "*":
            return ["*"]
        return [origin.strip() for origin in self.cors_allow_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Clear the lru_cache so tests can pick up new env values."""
    get_settings.cache_clear()
