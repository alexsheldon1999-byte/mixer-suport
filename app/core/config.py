from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "telegram-community-logger"
    environment: str = "local"
    log_level: str = "INFO"
    storage_backend: str = "sqlite"
    supabase_database_url: str | None = None
    supabase_schema: str = "bot_prod"
    postgres_pool_size: int = 2

    telegram_bot_token: str = Field(..., min_length=10)
    telegram_webhook_secret_token: str = Field(..., min_length=16)
    telegram_bot_user_id: int | None = None
    telegram_channel_chat_id: int | None = None
    telegram_discussion_group_chat_id: int | None = None
    telegram_support_admin_user_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)
    telegram_accept_unmapped_discussion_threads: bool = False
    telegram_support_group_chat_id: int | None = None
    telegram_community_username: str | None = None
    telegram_support_topic_comments: int | None = None
    telegram_support_topic_direct: int | None = None
    telegram_support_topic_warnings: int | None = None

    sqlite_path: Path = Path("data/app.db")

    google_credentials_path: Path | None = None
    google_credentials_json: str | None = None
    google_sheets_enabled: bool = False
    google_spreadsheet_id: str = Field(..., min_length=10)
    google_messages_sheet_name: str = "Messages"
    google_tickets_sheet_name: str = "Tickets"
    google_append_range: str = "Messages!A:W"
    google_request_timeout_seconds: int = 30

    sync_batch_size: int = 50
    sync_on_ingest: bool = False
    startup_sync_enabled: bool = False
    direct_broadcast_enabled: bool = False
    ticket_alerts_enabled: bool = False

    ticket_timezone_offset_hours: int = 3   # UTC+3 Moscow
    ticket_day_start_hour: int = 8          # 08:00 local → "D"
    ticket_night_start_hour: int = 20       # 20:00 local → "N"
    ticket_alert_threshold_seconds: int = 60
    ticket_alert_repeat_seconds: int = 1800
    ticket_alert_check_interval_seconds: int = 30

    admin_jwt_secret: str = "change-me-in-production"
    admin_support_password: str = "support"
    admin_broadcast_password: str = "broadcast"
    admin_cookie_secure: bool = False

    @model_validator(mode="after")
    def require_real_admin_secrets_in_production(self) -> "Settings":
        if self.environment.lower() in {"local", "test"}:
            return self
        weak_values = {
            "ADMIN_JWT_SECRET": self.admin_jwt_secret == "change-me-in-production" or len(self.admin_jwt_secret) < 32,
            "ADMIN_SUPPORT_PASSWORD": self.admin_support_password == "support" or len(self.admin_support_password) < 12,
            "ADMIN_BROADCAST_PASSWORD": self.admin_broadcast_password == "broadcast" or len(self.admin_broadcast_password) < 12,
        }
        weak = [name for name, is_weak in weak_values.items() if is_weak]
        if weak:
            raise ValueError(f"production requires strong admin secrets: {', '.join(weak)}")
        return self

    @field_validator("google_credentials_json", mode="before")
    @classmethod
    def empty_credentials_json_to_none(cls, value: object) -> object:
        if value == "":
            return None
        return value

    @field_validator("telegram_support_admin_user_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> list[int]:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            return [int(item) for item in value]
        if isinstance(value, str):
            return [int(item.strip()) for item in value.split(",") if item.strip()]
        raise TypeError("telegram_support_admin_user_ids must be a comma-separated string or list")

    @field_validator(
        "telegram_bot_user_id",
        "telegram_channel_chat_id",
        "telegram_discussion_group_chat_id",
        "telegram_support_group_chat_id",
        "telegram_community_username",
        "telegram_support_topic_comments",
        "telegram_support_topic_direct",
        "telegram_support_topic_warnings",
        mode="before",
    )
    @classmethod
    def empty_optional_int_to_none(cls, value: object) -> object:
        if value == "":
            return None
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
