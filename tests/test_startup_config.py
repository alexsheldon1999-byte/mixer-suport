"""Разбор .env: пустые значения не должны ронять запуск."""
import pytest

from app.core.config import Settings


def _base(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1234567890:token")


def test_empty_optional_values_are_treated_as_unset(monkeypatch):
    """Файл .env правят руками, и оставить настройку пустой — обычное дело.
    Раньше пустой DISCORD_TICKET_CHANNEL_ID валил старт на разборе числа."""
    _base(monkeypatch)
    for key in ("DISCORD_TICKET_CHANNEL_ID", "DISCORD_BOT_TOKEN", "AI_API_KEY",
                "GOOGLE_SPREADSHEET_ID", "MIXER_CUP_TELEGRAM_BOT_TOKEN"):
        monkeypatch.setenv(key, "")

    s = Settings(_env_file=None)
    assert s.discord_ticket_channel_id is None
    assert s.discord_bot_token is None
    assert s.ai_api_key is None
    assert s.telegram_tokens() == {"super_mixer": "1234567890:token"}


def test_real_values_still_parse(monkeypatch):
    _base(monkeypatch)
    monkeypatch.setenv("DISCORD_TICKET_CHANNEL_ID", "1536715458164817960")
    assert Settings(_env_file=None).discord_ticket_channel_id == 1536715458164817960
