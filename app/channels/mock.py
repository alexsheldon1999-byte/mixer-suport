"""Поддельные каналы поддержки для локального демо-режима.

Вместо Telegram и Discord: всё, что панель «отправляет» игроку, ложится в
журнал в памяти процесса и получает фиктивный номер сообщения. Ни одного
сетевого вызова. Включается только SUPPORT_CHANNEL_MODE=mock и только после
проверки безопасности окружения (app/core/demo.py).

Интерфейс тот же, что у настоящих адаптеров: ответы, файлы, удаление,
реакции, закрытие разговора, опросы оценки (CSAT) — чтобы весь сценарий
панели проходил без единого обходного пути.
"""
from __future__ import annotations

import itertools
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.models import InboundMessage, OutboundResult


class MockChannelLog:
    """Общий журнал «отправленного» всеми поддельными адаптерами процесса."""

    def __init__(self, limit: int = 500) -> None:
        self.entries: list[dict] = []
        self.limit = limit
        self._ids = itertools.count(5000)
        self._lock = threading.Lock()

    def record(self, platform: str, tournament: str, kind: str, ref: dict, text: str | None = None,
               **extra) -> str:
        with self._lock:
            message_id = str(next(self._ids))
            self.entries.append({
                "message_id": message_id, "platform": platform, "tournament": tournament, "kind": kind,
                "ref": ref, "text": text, "at_utc": datetime.now(timezone.utc).isoformat(), **extra,
            })
            del self.entries[:-self.limit]
            return message_id


class MockSupportAdapter:
    """Поддельный адаптер одного канала (платформа + турнир).

    `delay` и `fail` — для воспроизведения медленной или упавшей отправки."""

    def __init__(self, platform: str, tournament: str, log: MockChannelLog) -> None:
        self.platform = platform
        self.tournament = tournament
        self.log = log
        self.delay: float = 0.0
        self.fail: Exception | None = None

    def _send(self, kind: str, ref: dict, text: str | None = None, **extra) -> OutboundResult:
        if self.delay:
            time.sleep(self.delay)
        if self.fail is not None:
            raise self.fail
        return OutboundResult(self.log.record(self.platform, self.tournament, kind, ref, text, **extra))

    # ------------------------------------------------ обычная поддержка
    def parse_inbound(self, raw: dict[str, Any]) -> InboundMessage | None:  # pragma: no cover
        return None

    def send(self, conversation_ref: dict[str, Any], text: str, attachments=None) -> OutboundResult:
        return self._send("message", conversation_ref, text)

    def send_media(self, conversation_ref, data: bytes, filename: str, mime: str,
                   caption: str | None = None) -> OutboundResult:
        return self._send("media", conversation_ref, caption, file_name=filename, mime=mime, size=len(data))

    def delete(self, conversation_ref, external_message_id: str) -> None:
        self._send("delete", conversation_ref, None, target=external_message_id)

    def set_reaction(self, conversation_ref, emoji: str | None) -> None:
        self._send("reaction", conversation_ref, emoji)

    def close_conversation(self, conversation_ref) -> None:
        self._send("close", conversation_ref, "🔒 Обращение закрыто.")

    # ------------------------------------------------ опросы оценки (CSAT)
    def send_survey(self, conversation_ref, text: str, token: str) -> OutboundResult:
        return self._send("survey", conversation_ref, text, token=token)

    def edit_survey(self, conversation_ref, message_id: str, text: str, skip_token: str | None) -> None:
        self._send("survey_edit", conversation_ref, text, target=message_id)

    def send_comment_prompt(self, conversation_ref, text: str, force_reply: bool) -> OutboundResult:
        return self._send("comment_prompt", conversation_ref, text)

    def answer_callback(self, callback_query_id: str, text: str | None = None) -> None:
        self._send("callback_answer", {}, text)

    def archive_thread(self, conversation_ref) -> None:
        self._send("archive", conversation_ref)

    def find_survey_message(self, conversation_ref, token: str):
        for entry in reversed(self.log.entries):
            if entry["kind"] == "survey" and entry.get("token") == token:
                return entry["message_id"], entry["at_utc"]
        return None


def build_mock_adapters(tournaments, log: MockChannelLog) -> dict[str, MockSupportAdapter]:
    """Адаптеры для всех турниров обеих платформ — вместо настоящих."""
    adapters: dict[str, MockSupportAdapter] = {}
    for platform in ("telegram", "discord"):
        for tournament in tournaments:
            adapters[f"{platform}:{tournament}"] = MockSupportAdapter(platform, tournament, log)
    return adapters
