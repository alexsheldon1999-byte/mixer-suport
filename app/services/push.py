"""Отправка push-уведомлений на устройства менеджеров.

Это единственный способ показать уведомление на заблокированном экране
телефона: страница в этот момент не выполняется, показать что-либо может
только браузер по сигналу от push-службы (Apple, Google, Mozilla).

Отправка идёт в фоновой нити: приём сообщений от игроков не должен ждать
сетевого обмена с чужими серверами.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# Устройство отвалилось насовсем: браузер удалён, подписка отозвана. Такую
# строку надо убрать, иначе она будет отравлять каждую последующую рассылку.
_GONE = (404, 410)

# Сколько push-служба хранит сообщение, если устройство сейчас не на связи.
#
# Умолчание библиотеки — `ttl=0`, и это буквально «доставить сейчас или
# выбросить»: телефон с погашенным экраном терял уведомление навсегда, а нам
# возвращался успех. Полчаса — срок, пока уведомление ещё имеет смысл: позже
# обращение либо уже разобрали, либо звать к нему поздно, и всплывшая через час
# плашка была бы враньём.
_TTL_SECONDS = 30 * 60

# Игрок ждёт ответа по нормативу в минутах, поэтому сообщение должно будить
# устройство, а не ждать, пока Android сам выйдет из энергосбережения.
_HEADERS = {"Urgency": "high"}


@dataclass(frozen=True, slots=True)
class PushMessage:
    cm_ids: list[int]
    title: str
    body: str
    tag: str
    url: str = "/"


class PushSender:
    """ponytail: одна нить и очередь — при десятках менеджеров этого с запасом.
    Апгрейд — пул нитей за тем же send()."""

    def __init__(self, subscriptions, public_key: str, private_key: str, subject: str) -> None:
        self._subs = subscriptions
        self._public_key = public_key
        self._private_key = private_key
        self._subject = subject
        self._queue: queue.Queue[PushMessage] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="push-sender", daemon=True)
        self._thread.start()

    @property
    def ready(self) -> bool:
        return bool(self._public_key and self._private_key)

    def send(self, message: PushMessage) -> None:
        if self.ready and message.cm_ids:
            self._queue.put(message)

    def _run(self) -> None:
        while True:
            message = self._queue.get()
            try:
                self._deliver(message)
            except Exception as exc:  # нить не должна умирать никогда
                logger.warning("push send failed", extra={"_error": str(exc)}, exc_info=True)
            finally:
                self._queue.task_done()

    def _deliver(self, message: PushMessage) -> None:
        from pywebpush import WebPushException, webpush

        payload = json.dumps({
            "title": message.title,
            "body": message.body,
            "tag": message.tag,
            "url": message.url,
        })
        sent = 0
        for row in self._subs.for_users(message.cm_ids):
            info = {
                "endpoint": row["endpoint"],
                "keys": {"p256dh": row["p256dh"], "auth": row["auth"]},
            }
            try:
                webpush(
                    subscription_info=info,
                    data=payload,
                    vapid_private_key=self._private_key,
                    vapid_claims={"sub": self._subject},
                    timeout=10,
                    ttl=_TTL_SECONDS,
                    headers=dict(_HEADERS),
                )
                self._subs.mark_ok(row["endpoint"])
                sent += 1
            except WebPushException as exc:
                status = getattr(exc.response, "status_code", None)
                if status in _GONE:
                    self._subs.delete(row["endpoint"])
                    logger.info("push subscription gone", extra={"_cm_id": row["cm_id"]})
                else:
                    logger.warning("push rejected", extra={"_status": status, "_error": str(exc)[:200]})
        if sent:
            logger.info("push sent", extra={"_devices": sent, "_tag": message.tag})
