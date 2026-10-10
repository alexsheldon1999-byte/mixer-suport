"""Рассылка: одно сообщение многим игрокам.

Отправка идёт в отдельном потоке и по одному сообщению за раз с паузой.
Telegram считает сообщения в секунду и на всплеске начинает отвечать отказами —
а рассылку, которую отбили на середине, человек уже не отличит от полностью
доставленной.
"""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

# Пауза между сообщениями. 20 в секунду Telegram переживает, но запас здесь
# ничего не стоит: рассылка на сотню человек уложится в полминуты и так.
DELAY_SECONDS = 0.08


class BroadcastSender:
    """Отправляет подготовленную рассылку по сохранённому списку получателей."""

    def __init__(self, repo, adapters_of, sanitize, invites=None) -> None:
        self.repo = repo
        # Функция «платформа + турнир → адаптер»: у турниров бывают свои боты.
        self.adapters_of = adapters_of
        self.sanitize = sanitize
        # Нужен для рассылки приглашений: каждому получателю — свой код.
        self.invites = invites

    def start(self, broadcast_id: int) -> None:
        """Запустить рассылку в фоне. Панель дальше следит за ней опросом."""
        threading.Thread(target=self.run, args=(broadcast_id,), daemon=True).start()

    def run(self, broadcast_id: int) -> dict:
        broadcast = self.repo.get(broadcast_id)
        if broadcast is None:
            return {"sent": 0, "failed": 0}
        self.repo.mark_started(broadcast_id)

        text = self.sanitize(broadcast["text"])
        tournament = broadcast["tournament"]
        invite_mode = broadcast.get("kind") == "invite"
        author_id = broadcast["author_id"]
        sent = failed = 0

        for index, recipient in enumerate(self.repo.pending_recipients(broadcast_id)):
            if index:
                time.sleep(DELAY_SECONDS)
            # Контур берём у получателя: люди писали в разные каналы, и
            # отвечать им нужно тем же ботом, что вёл ту переписку.
            adapter = self.adapters_of(
                recipient["platform"], recipient.get("tournament") or tournament
            )
            if adapter is None:
                self.repo.record(recipient["id"], broadcast_id, ok=False,
                                 error="канал не настроен")
                failed += 1
                continue
            try:
                if invite_mode:
                    code, result = self._send_invite(adapter, recipient, text, author_id)
                else:
                    code = None
                    result = adapter.send(recipient["conversation_ref"], text)
                self.repo.record(
                    recipient["id"], broadcast_id, ok=True,
                    message_id=getattr(result, "external_message_id", None),
                    invite_code=code,
                )
                sent += 1
            except Exception as exc:
                # Один отказ не должен останавливать рассылку: человек мог
                # заблокировать бота, и это не повод не писать остальным.
                self.repo.record(recipient["id"], broadcast_id, ok=False, error=str(exc)[:200])
                failed += 1

        self.repo.mark_finished(broadcast_id)
        logger.info(
            "broadcast finished",
            extra={"_broadcast_id": broadcast_id, "_sent": sent, "_failed": failed},
        )
        return {"sent": sent, "failed": failed}

    def _send_invite(self, adapter, recipient, caption: str, author_id: int):
        """Отправить персональный купон.

        Код берём свободный, а если их не осталось — заводим новый на ходу:
        рассылка, споткнувшаяся на середине из-за кончившихся кодов, оставила
        бы половину людей без приглашения, и повторить её было бы нельзя.
        """
        from app.services.coupon import render

        invite = self.invites.take_next(author_id) or self._mint(author_id)
        image = render(invite["code"])
        result = adapter.send_media(
            recipient["conversation_ref"], image,
            f"invite-{invite['code']}.png", "image/png", caption,
        )
        return invite["code"], result

    def _mint(self, author_id: int) -> dict:
        """Новый код, когда свободные кончились."""
        import secrets

        from app.storage.invites import DuplicateInviteError

        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        for _ in range(10):
            code = "".join(secrets.choice(alphabet) for _ in range(8))
            try:
                invite = self.invites.create(code, author_id, "рассылка приглашений", author_id)
            except DuplicateInviteError:
                continue
            # Код ушёл человеку прямо сейчас, поэтому он сразу выданный.
            self.invites.mark_handed_out(invite["id"])
            return invite
        raise RuntimeError("не удалось создать промокод для рассылки")
