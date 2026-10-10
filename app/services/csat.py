"""Оценки поддержки (CSAT) и персональный рейтинг КМ.

Жизненный цикл опроса:

    закрытие тикета ──(та же транзакция)──► опрос pending
    фоновый цикл: pending → sending → sent | unknown (исход неизвестен) | failed
                  sending без живого обработчика → unknown (НЕ повтор)
                  unknown в Discord → сверка с тредом → sent | pending
                  unknown в Telegram остаётся unknown (истории сообщений у бота нет)
    игрок: 5★ → голос принят, конец; 1–4★ → голос принят, ждём комментарий
           комментарий | «пропустить» | срок комментария → конец
    срок опроса без голоса → expired (рейтинг не меняется)
    Discord: после конца тред архивируется и блокируется (из БД, с повторами)

Рейтинг КМ — среднее всех действительных оценок за всю историю, по всем
турнирам. В KPI и выплаты он пока НЕ входит: точка будущей интеграции —
`CsatService.rating()`.

Выключение функции: новые опросы не создаются, неотправленные отменяются
(их треды Discord архивируются), а уже отправленные доживают свой срок —
человек видит кнопки, и отказ принять нажатие выглядел бы поломкой.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.services.sources import BOT_DM, CHANNEL_COMMENT
from app.storage.csat import CsatRepository
from app.storage.tickets import OPEN_STATUSES

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ settings
SETTING_ENABLED = "csat_enabled"
SETTING_DISCORD_VOTE = "csat_discord_vote_minutes"
SETTING_TELEGRAM_VOTE = "csat_telegram_vote_minutes"
SETTING_COMMENT = "csat_comment_minutes"
SETTING_COMMENTS_ENABLED = "csat_comments_enabled"
SETTING_COMMENT_MAX = "csat_comment_max_length"

DEFAULTS: dict[str, Any] = {
    # Выключено, пока функцию не проверили на стенде: включает супервайзер.
    SETTING_ENABLED: False,
    SETTING_DISCORD_VOTE: 120,
    SETTING_TELEGRAM_VOTE: 1440,
    SETTING_COMMENT: 10,
    SETTING_COMMENTS_ENABLED: True,
    SETTING_COMMENT_MAX: 1000,
}

# Пределы настроек. Discord ограничен сутками: тред держится открытым ради
# опроса, а автоархив треда ставится на неделю (см. DiscordClient.prepare_thread)
# — с большим запасом, чтобы Discord не закрыл тред раньше нашего расписания.
LIMITS: dict[str, tuple[int, int]] = {
    SETTING_DISCORD_VOTE: (5, 1440),
    SETTING_TELEGRAM_VOTE: (5, 10080),
    SETTING_COMMENT: (1, 120),
    SETTING_COMMENT_MAX: (100, 2000),
}


@dataclass(frozen=True)
class CsatConfig:
    enabled: bool
    discord_vote_minutes: int
    telegram_vote_minutes: int
    comment_minutes: int
    comments_enabled: bool
    comment_max_length: int

    def vote_minutes(self, platform: str) -> int:
        return self.discord_vote_minutes if platform == "discord" else self.telegram_vote_minutes

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "discord_vote_minutes": self.discord_vote_minutes,
            "telegram_vote_minutes": self.telegram_vote_minutes,
            "comment_minutes": self.comment_minutes,
            "comments_enabled": self.comments_enabled,
            "comment_max_length": self.comment_max_length,
        }


def _int_setting(repo, key: str) -> int:
    low, high = LIMITS[key]
    try:
        value = int(repo.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        value = DEFAULTS[key]
    return min(max(value, low), high)


def read_config(repo) -> CsatConfig:
    return CsatConfig(
        enabled=bool(repo.get(SETTING_ENABLED, DEFAULTS[SETTING_ENABLED])),
        discord_vote_minutes=_int_setting(repo, SETTING_DISCORD_VOTE),
        telegram_vote_minutes=_int_setting(repo, SETTING_TELEGRAM_VOTE),
        comment_minutes=_int_setting(repo, SETTING_COMMENT),
        comments_enabled=bool(repo.get(SETTING_COMMENTS_ENABLED, DEFAULTS[SETTING_COMMENTS_ENABLED])),
        comment_max_length=_int_setting(repo, SETTING_COMMENT_MAX),
    )


# -------------------------------------------------------------------- texts
TELEGRAM_SURVEY_TEXT = "Ваше обращение закрыто. Пожалуйста, оцените качество работы поддержки"
DISCORD_SURVEY_TEXT = (
    "🔒 Обращение закрыто оператором.\n"
    "Пожалуйста, оцените качество работы поддержки.\n"
    "Новый вопрос — через кнопку «Создать тикет» в канале поддержки."
)
THANKS_TOP = "Спасибо за оценку {stars}! Рады, что смогли помочь."
THANKS_LOW = (
    "Спасибо, оценка {stars} учтена. Если хотите, расскажите, что не понравилось, — "
    "это поможет нам стать лучше. Комментарий необязателен."
)
THANKS_FINAL = "Спасибо, оценка {stars} учтена."
COMMENT_PROMPT = (
    "Напишите ответом на это сообщение, что не понравилось в обслуживании. "
    "Комментарий необязателен — можно нажать «Пропустить» выше."
)
COMMENT_THANKS = "Спасибо, комментарий передан команде поддержки."
COMMENT_SKIPPED = "Хорошо, спасибо за оценку!"
COMMENT_TOO_LONG = "Комментарий слишком длинный — не больше {limit} символов. Попробуйте короче."
COMMENT_TEXT_ONLY = "Комментарий принимается только текстом."
COMMENT_CLOSED = "Время для комментария истекло, но ваша оценка учтена."
ALREADY_VOTED = "Ваша оценка уже учтена."
EXPIRED = "Срок оценки истёк."
NOT_YOURS = "Эта оценка относится к чужому обращению."
NOT_FOUND = "Опрос не найден."
SURVEY_CLOSED = "Опрос уже завершён."
EXPIRED_MARK = "Ваше обращение закрыто. Срок оценки истёк."

SKIP_LABEL = "Пропустить комментарий"
COMMENT_LABEL = "Оставить комментарий"


def stars(score: int) -> str:
    return "★" * score + "☆" * (5 - score)


# custom_id / callback_data: префикс, токен опроса и выбор. Данные о человеке
# сюда не кладём никогда — автор берётся из самого события платформы.
_VOTE = re.compile(r"^csat:([A-Za-z0-9_-]{10}):([1-5])$")
_SKIP = re.compile(r"^csats:([A-Za-z0-9_-]{10})$")
_COMMENT = re.compile(r"^csatc:([A-Za-z0-9_-]{10})$")
_MODAL = re.compile(r"^csatm:([A-Za-z0-9_-]{10})$")


def vote_id(token: str, score: int) -> str:
    return f"csat:{token}:{score}"


def skip_id(token: str) -> str:
    return f"csats:{token}"


def comment_id(token: str) -> str:
    return f"csatc:{token}"


def modal_id(token: str) -> str:
    return f"csatm:{token}"


def parse_custom_id(value: str | None) -> tuple[str, str, int | None] | None:
    """('vote'|'skip'|'comment'|'modal', токен, оценка) или None для чужих id."""
    if not value:
        return None
    if m := _VOTE.match(value):
        return "vote", m.group(1), int(m.group(2))
    if m := _SKIP.match(value):
        return "skip", m.group(1), None
    if m := _COMMENT.match(value):
        return "comment", m.group(1), None
    if m := _MODAL.match(value):
        return "modal", m.group(1), None
    return None


# ------------------------------------------------------------------ ratings
def summarize(distribution: dict[str, int] | None) -> dict:
    """Агрегат по исходным целым оценкам. Округление — только для показа:
    среднее считается из суммы и количества, а не из прошлых средних."""
    dist = {str(s): int((distribution or {}).get(str(s), 0)) for s in range(1, 6)}
    count = sum(dist.values())
    total = sum(int(score) * n for score, n in dist.items())
    positive = dist["4"] + dist["5"]
    return {
        "average_rating": round(total / count, 4) if count else None,
        "rating_count": count,
        "rating_sum": total,
        "distribution": dist,
        # Доля 4–5 — аналитика, а не основной рейтинг.
        "positive_percent": round(positive / count * 100, 2) if count else None,
    }


class ThreadGone(Exception):
    """Тред удалён или недоступен навсегда — архивировать нечего."""


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def classify_send_error(exc: Exception) -> str:
    """Что известно об отправке, упавшей с этим исключением.

    * 'retry'   — запрос заведомо не обработан: соединение не установилось
                  или не ушло тело (urllib заворачивает это в URLError), либо
                  платформа просит подождать (429). Повтор безопасен.
    * 'failed'  — платформа отказала окончательно (4xx): повтор бесполезен.
    * 'gone'    — тред удалён.
    * 'unknown' — запрос мог быть обработан: таймаут чтения, обрыв после
                  отправки, 5xx, ошибка разбора ответа, что угодно ещё.
                  Повтор без проверки рискует второй карточкой.
    """
    if isinstance(exc, ThreadGone):
        return "gone"
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            return "retry"
        if exc.code >= 500:
            return "unknown"
        return "failed"
    if isinstance(exc, urllib.error.URLError):
        return "retry"
    return "unknown"


MAX_DELIVERY_ATTEMPTS = 5
MAX_ARCHIVE_ATTEMPTS = 6
MAX_RECONCILE_ATTEMPTS = 3
LEASE_SECONDS = 120


@dataclass(frozen=True)
class Reply:
    """Что ответить человеку на нажатие в Discord.

    kind: 'final' — заменить карточку текстом и убрать кнопки (затем архив);
          'ask_comment' — заменить карточку и предложить комментарий;
          'modal' — открыть окно комментария; 'notice' — личное уведомление.
    """

    kind: str
    text: str = ""
    token: str = ""
    survey_id: int | None = None
    max_length: int = 1000


class CsatService:
    def __init__(self, repo: CsatRepository, settings_repo, resolve_adapter: Callable[[str, str], Any],
                 *, clock: Callable[[], datetime] = _now) -> None:
        self.repo = repo
        self.settings_repo = settings_repo
        self.resolve_adapter = resolve_adapter
        self.clock = clock

    def config(self) -> CsatConfig:
        return read_config(self.settings_repo)

    # ------------------------------------------------------------ closing
    def close_hook(self):
        """Колбэк для TicketRepository.close: заводит опрос в той же транзакции.

        Конфигурация читается до транзакции — внутри неё нельзя ходить ни в
        сеть, ни в другие соединения. None — функция выключена.
        """
        if not self.config().enabled:
            return None
        return _SurveyOnClose(self.clock)

    # ------------------------------------------------------- background
    def run_once(self, now: datetime | None = None) -> dict:
        """Один проход фонового цикла: восстановление, отправка, сверка,
        сроки, архив. Идемпотентен — его можно звать из любого процесса и
        сколько угодно раз."""
        now = now or self.clock()
        config = self.config()
        result = {"recovered": 0, "sent": 0, "reconciled": 0, "expired": 0,
                  "comment_expired": 0, "archived": 0, "cancelled": 0}
        result["recovered"] = len(self.repo.recover_stale_sending(
            _iso(now), lambda platform: _iso(now + timedelta(minutes=config.vote_minutes(platform)))
        ))
        if config.enabled:
            result["sent"] = self.deliver_due(now, config)
        else:
            result["cancelled"] = self.repo.cancel_pending(_iso(now))
        result["reconciled"] = self.reconcile_due(now, config)
        expired = self.repo.expire_votes(_iso(now))
        result["expired"] = len(expired)
        for survey in expired:
            self._mark_expired_message(survey)
        result["comment_expired"] = len(self.repo.expire_comments(_iso(now)))
        result["archived"] = self.archive_due(now)
        return result

    def deliver_due(self, now: datetime, config: CsatConfig | None = None) -> int:
        config = config or self.config()
        lease = _iso(now + timedelta(seconds=LEASE_SECONDS))
        sent = 0
        for survey in self.repo.claim_deliveries(_iso(now), lease):
            if self._deliver(survey, now, config):
                sent += 1
        return sent

    def _deliver(self, survey: dict, now: datetime, config: CsatConfig) -> bool:
        attempt = survey["delivery_attempt_id"]
        context = {"_survey": survey["id"], "_ticket_id": survey["ticket_id"],
                   "_platform": survey["platform"], "_tournament": survey["tournament"],
                   "_op": "csat_deliver"}
        adapter = self.resolve_adapter(survey["platform"], survey["tournament"])
        sender = getattr(adapter, "send_survey", None)
        if sender is None:
            self.repo.mark_delivery_failed(
                survey["id"], attempt, error="канал не настроен в этом процессе", now=_iso(now))
            logger.warning("csat survey channel missing", extra=context)
            return False
        ref = json.loads(survey["conversation_ref"])
        text = DISCORD_SURVEY_TEXT if survey["platform"] == "discord" else TELEGRAM_SURVEY_TEXT
        expires = _iso(now + timedelta(minutes=config.vote_minutes(survey["platform"])))
        try:
            result = sender(ref, text, survey["token"])
        except Exception as exc:
            outcome = classify_send_error(exc)
            error = f"{type(exc).__name__}: {exc}"
            logger.warning("csat survey delivery failed",
                           extra={**context, "_outcome": outcome, "_error": error})
            if outcome == "unknown":
                # Запрос мог дойти. Повтор без проверки дал бы вторую карточку.
                self.repo.mark_unknown(survey["id"], attempt, error=error, sent_at=_iso(now),
                                       expires_at=expires, now=_iso(now))
            elif outcome == "retry" and survey["delivery_attempts"] < MAX_DELIVERY_ATTEMPTS:
                backoff = timedelta(minutes=2 ** (survey["delivery_attempts"] - 1))
                self.repo.mark_delivery_retry(survey["id"], attempt, error=error,
                                              next_at=_iso(now + backoff), now=_iso(now))
            else:
                self.repo.mark_delivery_failed(survey["id"], attempt, error=error, now=_iso(now),
                                               gone=outcome == "gone")
            return False
        if not self.repo.mark_sent(survey["id"], attempt, message_id=result.external_message_id,
                                   sent_at=_iso(now), expires_at=expires, now=_iso(now)):
            # Попытку у нас отобрали (восстановление решило, что мы пропали).
            # Пишем в журнал: карточка ушла, а записать это уже нельзя.
            logger.warning("csat delivery result fenced off", extra=context)
            return False
        return True

    def reconcile_due(self, now: datetime, config: CsatConfig | None = None) -> int:
        """Сверка опросов Discord с неизвестным исходом отправки.

        Discord хранит историю треда, поэтому вопрос «дошла ли карточка»
        решаем: ищем сообщение бота с кнопками этого опроса. Нашли — опрос
        отправлен (срок голоса — от времени карточки). Достоверно не нашли —
        повторная отправка безопасна. Сверка не удалась — пробуем позже.
        В Telegram истории нет: там `unknown` остаётся до конца срока.
        """
        config = config or self.config()
        lease = _iso(now + timedelta(seconds=LEASE_SECONDS))
        resolved = 0
        for survey in self.repo.claim_reconciles(_iso(now), lease, MAX_RECONCILE_ATTEMPTS):
            attempt = survey["delivery_attempt_id"]
            adapter = self.resolve_adapter(survey["platform"], survey["tournament"])
            finder = getattr(adapter, "find_survey_message", None)
            if finder is None:
                self.repo.release_reconcile(survey["id"], attempt, error="канал не настроен в этом процессе",
                                            next_at=_iso(now + timedelta(minutes=5)))
                continue
            try:
                found = finder(json.loads(survey["conversation_ref"]), survey["token"])
            except ThreadGone:
                # Треда нет — голосовать негде, архивировать нечего.
                self.repo.mark_delivery_failed(survey["id"], attempt, error="тред удалён",
                                               now=_iso(now), gone=True)
                continue
            except Exception as exc:
                self.repo.release_reconcile(survey["id"], attempt, error=f"сверка: {exc}",
                                            next_at=_iso(now + timedelta(minutes=1)))
                logger.info("csat reconcile failed", extra={"_survey": survey["id"], "_error": str(exc)})
                continue
            if found:
                message_id, sent_at = found
                sent_dt = _parse_iso(sent_at) or now
                expires = _iso(sent_dt + timedelta(minutes=config.vote_minutes(survey["platform"])))
                ok = self.repo.resolve_unknown(survey["id"], attempt, found=True, message_id=message_id,
                                               sent_at=_iso(sent_dt), expires_at=expires, now=_iso(now))
            else:
                ok = self.repo.resolve_unknown(survey["id"], attempt, found=False, message_id=None,
                                               sent_at=None, expires_at=None, now=_iso(now))
            resolved += 1 if ok else 0
        return resolved

    def archive_due(self, now: datetime, survey_id: int | None = None) -> int:
        lease = _iso(now + timedelta(seconds=LEASE_SECONDS))
        done = 0
        for survey in self.repo.claim_archives(_iso(now), lease, survey_id=survey_id):
            adapter = self.resolve_adapter(survey["platform"], survey["tournament"])
            archiver = getattr(adapter, "archive_thread", None)
            try:
                if archiver is None:
                    raise RuntimeError("канал не настроен в этом процессе")
                archiver(json.loads(survey["conversation_ref"]))
            except ThreadGone:
                self.repo.mark_archived(survey["id"], gone=True, now=_iso(now))
                done += 1
            except Exception as exc:
                attempts = survey["archive_attempts"]
                retry = None if attempts >= MAX_ARCHIVE_ATTEMPTS else _iso(now + timedelta(minutes=attempts))
                self.repo.mark_archive_retry(survey["id"], error=str(exc), retry_at=retry, now=_iso(now))
                logger.warning("csat thread archive failed",
                               extra={"_survey": survey["id"], "_error": str(exc)})
            else:
                self.repo.mark_archived(survey["id"], gone=False, now=_iso(now))
                done += 1
        return done

    def archive_now(self, survey_id: int) -> int:
        """Сразу после финального шага — не дожидаясь фонового цикла. Если не
        выйдет, задание остаётся в базе и цикл его повторит."""
        return self.archive_due(self.clock(), survey_id=survey_id)

    def _mark_expired_message(self, survey: dict) -> None:
        """Убрать кнопки с карточки Telegram, чей срок вышел. Необязательно:
        нажатие всё равно будет отклонено, это только чтобы не дразнить."""
        if survey["platform"] != "telegram" or not survey["message_id"]:
            return
        adapter = self.resolve_adapter(survey["platform"], survey["tournament"])
        editor = getattr(adapter, "edit_survey", None)
        if editor is None:
            return
        try:
            editor(json.loads(survey["conversation_ref"]), survey["message_id"], EXPIRED_MARK, None)
        except Exception as exc:
            logger.info("csat expired mark failed", extra={"_survey": survey["id"], "_error": str(exc)})

    def on_disabled(self) -> int:
        """Функцию выключили: неотправленное — отменить сейчас, не ждать цикла."""
        return self.repo.cancel_pending(_iso(self.clock()))

    # ------------------------------------------------------------- voting
    def _vote(self, survey: dict, score: int, voter: str, event_id: str | None) -> tuple[str, bool]:
        """(исход, ждём ли комментарий)."""
        config = self.config()
        now = self.clock()
        wants_comment = score < 5 and config.comments_enabled
        comment_due = _iso(now + timedelta(minutes=config.comment_minutes)) if wants_comment else None
        outcome, _response = self.repo.record_vote(
            survey["id"], score=score, voter=voter, event_id=event_id, now=_iso(now),
            comment_due=comment_due, cm_id=survey["cm_id"],
        )
        if outcome == "accepted":
            logger.info("csat vote", extra={"_survey": survey["id"], "_score": score})
        return outcome, wants_comment

    @staticmethod
    def _refusal(outcome: str) -> str:
        return {"duplicate": ALREADY_VOTED, "expired": EXPIRED}.get(outcome, SURVEY_CLOSED)

    # ----------------------------------------------------------- Telegram
    def handle_telegram_callback(self, tournament: str, callback: dict) -> bool:
        """Нажатие кнопки под опросом. True — событие наше и обработано.

        На callback отвечаем сразу после записи в базу: Telegram показывает
        человеку загрузку, пока ответа нет.
        """
        parsed = parse_custom_id(callback.get("data"))
        if parsed is None or parsed[0] not in ("vote", "skip"):
            return False
        kind, token, score = parsed
        adapter = self.resolve_adapter("telegram", tournament)
        answer = getattr(adapter, "answer_callback", None) or (lambda *_a, **_k: None)
        callback_id = callback.get("id")
        sender_id = str((callback.get("from") or {}).get("id", ""))
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")

        survey = self.repo.get_by_token(token)
        refusal = self._telegram_refusal(survey, tournament, sender_id, chat_id, message.get("message_id"))
        if refusal:
            self._safe(answer, callback_id, refusal)
            return True
        ref = json.loads(survey["conversation_ref"])

        if kind == "skip":
            if self.repo.skip_comment(survey["id"], _iso(self.clock())):
                self._safe(answer, callback_id, COMMENT_SKIPPED)
                self._edit_telegram(adapter, ref, survey["message_id"],
                                    THANKS_FINAL.format(stars=self._stars_of(survey)), None)
            else:
                self._safe(answer, callback_id, SURVEY_CLOSED)
            return True

        outcome, wants_comment = self._vote(survey, score, sender_id, f"tg:{callback_id}")
        if outcome != "accepted":
            self._safe(answer, callback_id, self._refusal(outcome))
            return True
        self._safe(answer, callback_id, "Оценка учтена")
        message_id = survey["message_id"] or (str(message["message_id"]) if message.get("message_id") else None)
        if not wants_comment:
            self._edit_telegram(adapter, ref, message_id, THANKS_TOP.format(stars=stars(score)), None)
            return True
        self._edit_telegram(adapter, ref, message_id, THANKS_LOW.format(stars=stars(score)), skip_id(token))
        prompt = getattr(adapter, "send_comment_prompt", None)
        if prompt is not None:
            try:
                result = prompt(ref, COMMENT_PROMPT, survey["source"] in (BOT_DM, CHANNEL_COMMENT))
                self.repo.set_comment_prompt(survey["id"], result.external_message_id)
            except Exception as exc:
                # Оценка уже принята; без приглашения комментарий просто не
                # придёт, и срок его ожидания закроет опрос.
                logger.warning("csat comment prompt failed", extra={"_survey": survey["id"], "_error": str(exc)})
        return True

    def _telegram_refusal(self, survey, tournament, sender_id, chat_id, message_id) -> str | None:
        if survey is None or survey["platform"] != "telegram" or survey["tournament"] != tournament:
            # Чужой бот или чужой турнир — опроса для этого бота нет.
            return NOT_FOUND
        if sender_id != survey["external_user_id"]:
            return NOT_YOURS
        ref = json.loads(survey["conversation_ref"])
        if chat_id is None or str(chat_id) != str(ref.get("chat_id")):
            return NOT_FOUND
        if survey["message_id"] and message_id is not None and str(message_id) != survey["message_id"]:
            return NOT_FOUND
        return None

    def handle_telegram_message(self, tournament: str, message: dict) -> bool:
        """Ответ игрока на приглашение оставить комментарий. True — сообщение
        поглощено и обращением не станет.

        Комментарием считается только ответ (reply) на наше приглашение от того
        же человека в том же чате. Любое другое сообщение идёт обычным путём."""
        reply_to = message.get("reply_to_message") or {}
        prompt_id = reply_to.get("message_id")
        chat_id = (message.get("chat") or {}).get("id")
        if prompt_id is None or chat_id is None:
            return False
        sender = str((message.get("from") or {}).get("id", ""))
        # Ключ — (бот, чат, сообщение): номер сообщения уникален только в чате.
        # Из совпадений берём опрос этого человека, который ждёт комментарий;
        # срок проверяется ещё раз при записи.
        candidates = [
            s for s in self.repo.find_comment_prompt("telegram", tournament, str(chat_id), str(prompt_id))
            if s["external_user_id"] == sender
        ]
        # Срок — здесь же, а не только фоновым циклом: иначе судьба опоздавшего
        # ответа зависела бы от того, успел ли цикл пройти.
        now = _iso(self.clock())
        survey = next((s for s in candidates if s["comment_state"] == "awaiting"
                       and (s["comment_due_at_utc"] or "") >= now), None)
        if survey is None:
            # Не наше приглашение, чужой человек, срок вышел или уже ответили —
            # дальше это обычное сообщение.
            return False
        ref = json.loads(survey["conversation_ref"])
        adapter = self.resolve_adapter("telegram", tournament)
        text = (message.get("text") or "").strip()
        if not text:
            self._send_text(adapter, ref, COMMENT_TEXT_ONLY)
            return True
        outcome = self.submit_comment(survey, text)
        self._send_text(adapter, ref, outcome)
        if outcome == COMMENT_THANKS:
            self._edit_telegram(adapter, ref, survey["message_id"],
                                THANKS_FINAL.format(stars=self._stars_of(survey)), None)
        return True

    # ------------------------------------------------------------ Discord
    def comment_limit(self) -> int:
        return self.config().comment_max_length

    def blocks_thread(self, tournament: str, thread_id) -> bool:
        """Тред закрытого обращения, где ещё идёт опрос: сообщения в нём не
        заводят новый тикет и не будят ИИ."""
        return self.repo.active_thread("discord", tournament, str(thread_id)) is not None

    def discord_action(self, tournament: str, custom_id: str, user_id: str, channel_id,
                       interaction_id: str | None = None, text: str | None = None) -> Reply | None:
        """Нажатие кнопки или отправка окна комментария в Discord. None — id не наш."""
        parsed = parse_custom_id(custom_id)
        if parsed is None:
            return None
        kind, token, score = parsed
        survey = self.repo.get_by_token(token)
        if survey is None or survey["platform"] != "discord" or survey["tournament"] != tournament \
                or str(channel_id) != str(survey["thread_id"]):
            return Reply("notice", NOT_FOUND)
        if str(user_id) != survey["external_user_id"]:
            return Reply("notice", NOT_YOURS)

        if kind == "vote":
            outcome, wants_comment = self._vote(survey, score, str(user_id), f"dc:{interaction_id}")
            if outcome != "accepted":
                return Reply("notice", self._refusal(outcome))
            if wants_comment:
                return Reply("ask_comment", THANKS_LOW.format(stars=stars(score)), token, survey["id"])
            return Reply("final", THANKS_TOP.format(stars=stars(score)), token, survey["id"])

        if kind == "skip":
            if self.repo.skip_comment(survey["id"], _iso(self.clock())):
                return Reply("final", THANKS_FINAL.format(stars=self._stars_of(survey)), token, survey["id"])
            return Reply("notice", SURVEY_CLOSED)

        if kind == "comment":
            fresh = self.repo.get(survey["id"])
            if fresh is None or fresh["comment_state"] != "awaiting" \
                    or fresh["comment_due_at_utc"] < _iso(self.clock()):
                return Reply("notice", COMMENT_CLOSED)
            return Reply("modal", "", token, survey["id"], self.config().comment_max_length)

        # kind == "modal": текст из окна комментария
        outcome = self.submit_comment(survey, (text or "").strip())
        if outcome == COMMENT_THANKS:
            return Reply("final", f"{THANKS_FINAL.format(stars=self._stars_of(survey))}\n{COMMENT_THANKS}",
                         token, survey["id"])
        return Reply("notice", outcome)

    # ------------------------------------------------------------- shared
    def submit_comment(self, survey: dict, text: str) -> str:
        """Принять комментарий; возвращает текст ответа человеку."""
        limit = self.config().comment_max_length
        if not text:
            return COMMENT_TEXT_ONLY
        if len(text) > limit:
            return COMMENT_TOO_LONG.format(limit=limit)
        if self.repo.record_comment(survey["id"], text, _iso(self.clock())):
            return COMMENT_THANKS
        return COMMENT_CLOSED

    def _stars_of(self, survey: dict) -> str:
        response = self.repo.response_for(survey["id"])
        return stars(int(response["score"])) if response else ""

    @staticmethod
    def _safe(fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:
            logger.info("csat channel call failed", extra={"_error": str(exc)})

    def _edit_telegram(self, adapter, ref, message_id, text, skip_token) -> None:
        editor = getattr(adapter, "edit_survey", None)
        if editor is not None and message_id:
            self._safe(editor, ref, message_id, text, skip_token)

    def _send_text(self, adapter, ref, text) -> None:
        sender = getattr(adapter, "send", None)
        if sender is not None:
            self._safe(sender, ref, text)

    # ------------------------------------------------------------ ratings
    def rating(self, cm_id: int) -> dict:
        """Персональный рейтинг КМ за всю историю, по всем турнирам.

        Точка интеграции с будущей моделью KPI: берите `average_rating` и
        `rating_count` отсюда, а не пересчитывайте по-своему."""
        return summarize(self.repo.ratings([cm_id]).get(cm_id))

    def ratings(self, cm_ids: list[int]) -> dict[int, dict]:
        raw = self.repo.ratings(cm_ids)
        return {cm_id: summarize(raw.get(cm_id)) for cm_id in cm_ids}


class _SurveyOnClose:
    """Колбэк закрытия: решает, нужен ли опрос, и пишет его в транзакции."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self.survey_id: int | None = None

    def __call__(self, conn, ticket: dict, closed_at: str) -> None:
        # Обращения без авторизации вне статистики — их и не оцениваем.
        if ticket["status"] not in OPEN_STATUSES or ticket["platform"] not in ("telegram", "discord"):
            return
        cm_id = ticket["closer_cm_id"]
        shift = conn.execute(
            "SELECT id FROM cm_shifts WHERE cm_id = ? AND closed_at_utc IS NULL", (cm_id,)
        ).fetchone()
        ref = json.loads(ticket["conversation_ref"]) if isinstance(ticket["conversation_ref"], str) \
            else ticket["conversation_ref"]
        thread_id = str(ref.get("channel_id")) if ticket["platform"] == "discord" and ref.get("channel_id") else None
        self.survey_id = CsatRepository.create_in(
            conn,
            ticket={**ticket, "conversation_ref": json.dumps(ref, ensure_ascii=False)},
            cm_id=cm_id, shift_id=int(shift["id"]) if shift else None,
            closed_at=closed_at, now=_iso(self.clock()), thread_id=thread_id,
        )
