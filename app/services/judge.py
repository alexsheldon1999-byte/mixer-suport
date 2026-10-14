"""Вопросы КМ судьям: ответы, замечания, служебная группа, учёт ожидания.

Жизненный цикл вопроса:

    КМ задаёт вопрос ──(одна транзакция)──► open + пауза judge_wait открыта
        судья отвечает ──(одна транзакция)──► answered + пауза закрыта
        КМ отменяет с причиной ─────────────► cancelled + пауза закрыта
    после ответа: замечание из Telegram (пауза НЕ начинается) или
                  уточнение КМ = новый вопрос следующего раунда (новая пауза)

Главный источник истины — база. Служебная Telegram-группа — журнал:
публикации идут через очередь (judge_outbox), их сбой не трогает вопросы и
ответы. В Telegram уходит что-либо только при JUDGE_TELEGRAM_MODE=live.

Время ожидания судьи фиксируется уже сейчас, но в KPI и выплаты НЕ входит.
Для будущего расчёта — `compute_breakdown` / `JudgeService.time_breakdown`.
"""
from __future__ import annotations

import html
import logging
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.services.csat import classify_send_error
from app.services.tournaments import tournament_label
from app.storage.judge import JudgeRepository

logger = logging.getLogger(__name__)

SETTING_ENABLED = "judge_requests_enabled"
SETTING_TELEGRAM = "judge_telegram_enabled"
SETTING_CHATS = "judge_telegram_chats"
SETTING_ALLOWLIST = "judge_remark_allowlist"
SETTING_OVERDUE = "judge_overdue_minutes"
SETTING_OVERDUE_NOTIFY = "judge_overdue_notify"

DEFAULTS: dict[str, Any] = {
    SETTING_ENABLED: False,
    SETTING_TELEGRAM: False,
    SETTING_CHATS: {},
    SETTING_ALLOWLIST: [],
    SETTING_OVERDUE: 60,
    SETTING_OVERDUE_NOTIFY: False,
}
OVERDUE_LIMITS = (5, 1440)

QUESTION_MAX = 2000
ANSWER_MAX = 4000
REASON_MAX = 500
REMARK_MAX = 2000

MAX_ATTEMPTS = 5
LEASE_SECONDS = 120


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class JudgeConfig:
    enabled: bool
    telegram_enabled: bool
    chats: dict[str, dict] = field(default_factory=dict)  # турнир → {chat_id, thread_id}
    remark_allowlist: tuple[str, ...] = ()
    overdue_minutes: int = 60
    overdue_notify: bool = False

    def as_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "telegram_enabled": self.telegram_enabled,
            "chats": self.chats,
            "remark_allowlist": list(self.remark_allowlist),
            "overdue_minutes": self.overdue_minutes,
            "overdue_notify": self.overdue_notify,
        }


def _chats(raw) -> dict[str, dict]:
    result: dict[str, dict] = {}
    if isinstance(raw, dict):
        for tournament, value in raw.items():
            if isinstance(value, dict) and str(value.get("chat_id") or "").strip():
                thread = value.get("thread_id")
                result[str(tournament)] = {
                    "chat_id": str(value["chat_id"]).strip(),
                    "thread_id": int(thread) if thread not in (None, "") else None,
                }
    return result


def read_config(repo) -> JudgeConfig:
    try:
        overdue = int(repo.get(SETTING_OVERDUE, DEFAULTS[SETTING_OVERDUE]))
    except (TypeError, ValueError):
        overdue = DEFAULTS[SETTING_OVERDUE]
    allow = repo.get(SETTING_ALLOWLIST, []) or []
    return JudgeConfig(
        enabled=bool(repo.get(SETTING_ENABLED, False)),
        telegram_enabled=bool(repo.get(SETTING_TELEGRAM, False)),
        chats=_chats(repo.get(SETTING_CHATS, {})),
        remark_allowlist=tuple(str(x).strip() for x in allow if str(x).strip()),
        overdue_minutes=min(max(overdue, OVERDUE_LIMITS[0]), OVERDUE_LIMITS[1]),
        overdue_notify=bool(repo.get(SETTING_OVERDUE_NOTIFY, False)),
    )


class JudgeError(Exception):
    """Отказ с понятной причиной: code — для API, message — для человека."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


ERRORS = {
    "disabled": "Вопросы судьям выключены.",
    "not_found": "Обращение или вопрос не найден.",
    "not_open": "Обращение уже закрыто — вопрос судьям задать нельзя.",
    "not_owner": "Вопрос судьям задаёт менеджер, который ведёт обращение. Возьмите его в работу.",
    "no_first_response": "Сначала ответьте игроку: вопрос судьям не заменяет первичную реакцию.",
    "already_open": "По этому обращению уже ждём ответа судей — дождитесь его или отмените вопрос.",
    "bad_parent": "Уточнять можно только вопрос, на который судья уже ответил.",
    "already_answered": "На этот вопрос уже ответили.",
    "cancelled": "Вопрос отменён — отвечать на него нельзя.",
    "forbidden": "Отменить вопрос может только менеджер, за которым сейчас закреплено обращение, "
                 "или супервайзер.",
    "too_long": "Текст слишком длинный.",
    "empty": "Текст не может быть пустым.",
}


def _error(code: str) -> JudgeError:
    return JudgeError(code, ERRORS.get(code, code))


# --------------------------------------------------------------- transport
class MockJudgeTransport:
    """«Telegram» в памяти процесса: записывает исходящие сообщения и выдаёт
    фиктивные номера. Для локальной проверки и тестов — без сети."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.fail: Exception | None = None
        self._next = 1000

    def send(self, *, tournament: str, chat_id: str, text: str, thread_id: int | None,
             reply_to: str | None) -> str:
        if self.fail is not None:
            raise self.fail
        self._next += 1
        message_id = str(self._next)
        self.sent.append({"tournament": tournament, "chat_id": str(chat_id), "message_id": message_id,
                          "thread_id": thread_id, "reply_to": reply_to, "text": text})
        return message_id


class LiveJudgeTransport:
    """Настоящий бот турнира. Используется только при JUDGE_TELEGRAM_MODE=live."""

    def __init__(self, resolve_adapter: Callable[[str, str], Any]) -> None:
        self.resolve_adapter = resolve_adapter

    def send(self, *, tournament: str, chat_id: str, text: str, thread_id: int | None,
             reply_to: str | None) -> str:
        adapter = self.resolve_adapter("telegram", tournament)
        client = getattr(adapter, "client", None)
        if client is None:
            raise RuntimeError("бот турнира не настроен в этом процессе")
        result = client.send_message(
            int(chat_id), text, message_thread_id=thread_id,
            reply_to_message_id=int(reply_to) if reply_to else None,
        )
        if not result.external_message_id:
            raise ValueError("Telegram не вернул номер сообщения")
        return result.external_message_id


# --------------------------------------------------------------- breakdown
def compute_breakdown(created_at: str, closed_at: str | None, intervals: list[dict],
                      now: datetime) -> dict:
    """Время жизни обращения и подтверждённое ожидание судей.

    Паузы объединяются (пересечения не вычитаются дважды) и обрезаются по
    жизни обращения. Открытая пауза и открытый тикет считаются до `now` —
    только для предварительного показа, итог ничего не фиксирует.
    Только чтение: ни KPI, ни выплаты отсюда не берутся (пока)."""
    start = _parse(created_at)
    end = _parse(closed_at) or now
    pauses = []
    spans: list[tuple[datetime, datetime]] = []
    for item in intervals:
        if item["interval_type"] != "judge_wait":
            continue
        p_start = _parse(item["started_at_utc"])
        p_end = _parse(item["ended_at_utc"]) or now
        clipped = (max(p_start, start), min(p_end, end))
        seconds = max(0, round((clipped[1] - clipped[0]).total_seconds()))
        if clipped[1] > clipped[0]:
            spans.append(clipped)
        pauses.append({
            "id": item["id"], "source_id": item["source_id"],
            "started_at_utc": item["started_at_utc"], "ended_at_utc": item["ended_at_utc"],
            "open": item["ended_at_utc"] is None, "end_reason": item["end_reason"],
            "seconds": seconds,
        })
    merged: list[list[datetime]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    waited = round(sum((b - a).total_seconds() for a, b in merged))
    lifetime = max(0, round((end - start).total_seconds()))
    return {
        "ticket_open": closed_at is None,
        "lifetime_seconds": lifetime,
        "judge_wait_seconds": waited,
        "net_seconds": max(0, lifetime - waited),
        "pauses": pauses,
        "open_pauses": sum(1 for p in pauses if p["open"]),
        "provisional": closed_at is None or any(p["open"] for p in pauses),
    }


# --------------------------------------------------------------- service
class JudgeService:
    def __init__(self, repo: JudgeRepository, settings_repo, *, mode: str = "off",
                 resolve_adapter: Callable[[str, str], Any] | None = None, push=None,
                 public_url: str = "", clock: Callable[[], datetime] = _now) -> None:
        self.repo = repo
        self.settings_repo = settings_repo
        self.mode = mode
        self.push = push
        self.public_url = public_url.rstrip("/")
        self.clock = clock
        self.mock = MockJudgeTransport() if mode == "mock" else None
        self.transport = (
            self.mock if mode == "mock"
            else LiveJudgeTransport(resolve_adapter) if mode == "live" and resolve_adapter else None
        )

    def config(self) -> JudgeConfig:
        return read_config(self.settings_repo)

    def _publish(self, config: JudgeConfig, tournament: str) -> bool:
        """Ставить ли публикацию в очередь: логирование включено и для турнира
        задана служебная группа. Сам транспорт решает отдельно (режим)."""
        return config.telegram_enabled and tournament in config.chats

    @staticmethod
    def _text(value: str, limit: int) -> str:
        text = (value or "").strip()
        if not text:
            raise _error("empty")
        if len(text) > limit:
            raise JudgeError("too_long", f"Текст слишком длинный — не больше {limit} символов.")
        return text

    # ------------------------------------------------------------ actions
    def create(self, ticket_id: int, cm_id: int, text: str, idempotency_key: str | None,
               parent_id: int | None = None) -> tuple[dict, bool]:
        """(вопрос, создан_ли_сейчас). Повтор с тем же ключом — тот же вопрос."""
        config = self.config()
        if not config.enabled:
            raise _error("disabled")
        text = self._text(text, QUESTION_MAX)
        ticket_tournament = self._ticket_tournament(ticket_id)
        outcome, request = self.repo.create_request(
            ticket_id=ticket_id, cm_id=cm_id, text=text, idempotency_key=idempotency_key,
            now=_iso(self.clock()), parent_id=parent_id,
            publish=self._publish(config, ticket_tournament or ""),
        )
        if outcome not in ("created", "duplicate"):
            raise _error(outcome)
        if outcome == "created":
            logger.info("judge request created", extra={"_ticket_id": ticket_id, "_request": request["id"]})
            self._push_role("judge", "Новый вопрос судьям",
                            f"{request['ticket_code'] or ''} · {tournament_label(request['tournament'])}",
                            f"/judge-requests?id={request['id']}")
        return request, outcome == "created"

    def answer(self, request_id: int, judge_id: int, text: str) -> dict:
        text = self._text(text, ANSWER_MAX)
        request = self.repo.get(request_id)
        if request is None:
            raise _error("not_found")
        config = self.config()
        outcome, answer = self.repo.answer(
            request_id, judge_id=judge_id, text=text, now=_iso(self.clock()),
            publish=self._publish(config, request["tournament"]),
        )
        if outcome != "answered":
            raise _error(outcome)
        self._push_users(self._recipients(request_id, "answer"), "Ответ судьи",
                         request["ticket_code"] or f"#{request['ticket_id']}", "/tickets")
        return answer

    def cancel(self, request_id: int, user, reason: str) -> None:
        reason = self._text(reason, REASON_MAX)

        def allowed(req: dict, ticket: dict | None) -> bool:
            # Проверяется внутри транзакции отмены, по текущему закреплению.
            # Авторство вопроса прав не даёт: после передачи тикета на другую
            # смену вопрос ведёт новый ответственный. Тикет удалён по сроку
            # хранения — отменить может только супервайзер.
            if user.role == "superuser":
                return True
            return user.role == "cm" and ticket is not None and ticket["assigned_cm_id"] == user.id

        outcome = self.repo.cancel(request_id, user_id=user.id, reason=reason,
                                   now=_iso(self.clock()), owner_check=allowed)
        if outcome == "not_open":
            raise _error(self._closed_code(request_id))
        if outcome != "cancelled":
            raise _error(outcome)

    def _closed_code(self, request_id: int) -> str:
        request = self.repo.get(request_id)
        return "cancelled" if request and request["status"] == "cancelled" else "already_answered"

    def _ticket_tournament(self, ticket_id: int) -> str | None:
        with self.repo.db.connect() as conn:
            row = conn.execute("SELECT tournament FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        return row["tournament"] if row else None

    def _recipients(self, request_id: int, kind: str) -> list[int]:
        with self.repo.db.connect() as conn:
            rows = conn.execute(
                "SELECT user_id FROM judge_notifications WHERE judge_request_id = ? AND kind = ? "
                "AND read_at_utc IS NULL",
                (request_id, kind),
            ).fetchall()
        return sorted({int(r["user_id"]) for r in rows})

    # ------------------------------------------------------------ push
    def _push_users(self, user_ids: list[int], title: str, body: str, url: str) -> None:
        if self.push is None or not user_ids:
            return
        try:
            from app.services.push import PushMessage

            self.push.send(PushMessage(cm_ids=user_ids, title=title, body=body,
                                       tag=f"judge-{secrets.token_hex(3)}", url=url))
        except Exception as exc:  # уведомление в панели уже лежит в базе
            logger.info("judge push failed", extra={"_error": str(exc)})

    def _push_role(self, role: str, title: str, body: str, url: str) -> None:
        with self.repo.db.connect() as conn:
            ids = [int(r["id"]) for r in conn.execute(
                "SELECT id FROM users WHERE role = ? AND is_active = 1", (role,)
            ).fetchall()]
        self._push_users(ids, title, body, url)

    # ------------------------------------------------------------ telegram in
    def handle_telegram_message(self, tournament: str, message: dict) -> bool:
        """Сообщение из служебной группы судей. True — поглощено.

        Всё, что пришло из разрешённой группы, поглощается целиком: служебный
        чат не источник обращений и не комментарии под постом. Замечанием
        становится только реплай на сообщение бота с ответом судьи — найденное
        по паре (chat_id, message_id), а не по тексту."""
        chat_id = (message.get("chat") or {}).get("id")
        group = self.config().chats.get(tournament)
        if chat_id is None or group is None or str(chat_id) != group["chat_id"]:
            return False
        sender = message.get("from") or {}
        target = (message.get("reply_to_message") or {}).get("message_id")
        if target is None or sender.get("is_bot"):
            return True
        link = self.repo.find_answer_message(str(chat_id), str(target))
        if link is None or link["message_type"] != "judge_answer" or link["tournament"] != tournament:
            return True
        allow = self.config().remark_allowlist
        if allow and str(sender.get("id")) not in allow:
            logger.info("judge remark from non-allowlisted user ignored",
                        extra={"_chat": chat_id, "_user": sender.get("id")})
            return True
        text = (message.get("text") or message.get("caption") or "").strip()
        if not text:
            return True
        name = " ".join(x for x in (sender.get("first_name"), sender.get("last_name")) if x) \
            or (f"@{sender['username']}" if sender.get("username") else None)
        outcome, remark = self.repo.add_telegram_remark(
            link=link, chat_id=str(chat_id), message_id=str(message.get("message_id")),
            user_id=str(sender.get("id")), author=name, text=text[:REMARK_MAX], now=_iso(self.clock()),
        )
        if outcome == "created":
            logger.info("judge remark saved", extra={"_request": link["judge_request_id"], "_remark": remark["id"]})
            self._push_users(self._recipients(link["judge_request_id"], "remark"), "Замечание по ответу",
                             text[:80], f"/judge-requests?id={link['judge_request_id']}")
        return True

    # ------------------------------------------------------------ background
    def run_once(self, now: datetime | None = None) -> dict:
        now = now or self.clock()
        config = self.config()
        result = {"recovered": self.repo.recover_stale_outbox(_iso(now)), "published": 0, "overdue": 0}
        # Журнал в группе выключен — очередь стоит: задания не удаляются и
        # продолжат с того же места, когда журнал включат снова.
        if self.transport is not None and config.telegram_enabled:
            result["published"] = self.deliver(now, config)
        if config.overdue_notify:
            overdue = self.repo.overdue(_iso(now - timedelta(minutes=config.overdue_minutes)), _iso(now))
            result["overdue"] = len(overdue)
            for row in overdue:
                self._push_role("judge", "Вопрос ждёт судью слишком долго",
                                row["ticket_code"] or f"#{row['ticket_id']}", f"/judge-requests?id={row['id']}")
        return result

    def deliver(self, now: datetime, config: JudgeConfig) -> int:
        lease = _iso(now + timedelta(seconds=LEASE_SECONDS))
        done = 0
        for job in self.repo.claim_outbox(_iso(now), lease):
            context = {"_job": job["id"], "_request": job["judge_request_id"], "_kind": job["kind"],
                       "_tournament": job["tournament"]}
            # Настройку перечитываем перед каждой отправкой: супервайзер мог
            # выключить журнал, пока задание стояло в захвате. Тогда оно
            # возвращается в очередь, попытка не засчитывается. Запрос, уже
            # переданный Telegram, отменить нельзя — его итог записывается.
            current = self.config()
            if not current.telegram_enabled:
                self.repo.outbox_release(job)
                continue
            group = current.chats.get(job["tournament"])
            if group is None:
                self.repo.outbox_failed(job, state="failed", error="для турнира не задана служебная группа",
                                        next_at=None, now=_iso(now))
                continue
            reply_to = None
            if job["kind"] == "judge_answer":
                # Ответ публикуется реплаем на вопрос. Вопрос точно не
                # опубликован (failed, нет задания) или исход неизвестен
                # (unknown) — ответ уходит самостоятельным сообщением с текстом
                # вопроса; повторную карточку вопроса не шлём.
                question = self.repo.question_message(job["judge_request_id"])
                if question is not None and question["chat_id"] == group["chat_id"]:
                    reply_to = question["message_id"]
            try:
                text = self._message_text(job, now, standalone=reply_to is None)
                message_id = self.transport.send(
                    tournament=job["tournament"], chat_id=group["chat_id"], text=text,
                    thread_id=group["thread_id"], reply_to=reply_to,
                )
            except Exception as exc:
                outcome = classify_send_error(exc)
                error = f"{type(exc).__name__}: {exc}"
                logger.warning("judge publication failed", extra={**context, "_outcome": outcome, "_error": error})
                if outcome == "retry" and job["attempts"] < MAX_ATTEMPTS:
                    self.repo.outbox_failed(job, state="pending", error=error,
                                            next_at=_iso(now + timedelta(minutes=2 ** (job["attempts"] - 1))),
                                            now=_iso(now))
                else:
                    # Неизвестный исход не равен отказу: сообщение могло уйти.
                    self.repo.outbox_failed(job, state="unknown" if outcome == "unknown" else "failed",
                                            error=error, next_at=None, now=_iso(now))
                continue
            if self.repo.outbox_sent(job, chat_id=group["chat_id"], message_id=message_id,
                                     thread_id=group["thread_id"], now=_iso(now)):
                done += 1
        return done

    def _message_text(self, job: dict, now: datetime, standalone: bool = False) -> str:
        """Текст служебного сообщения. Только то, что нужно для решения: код
        тикета, турнир, КМ, вопрос/ответ. Ни ника игрока, ни переписки.
        Всё пользовательское экранируется — бот шлёт с parse_mode=HTML."""
        with self.repo.db.connect() as conn:
            request = conn.execute(
                "SELECT r.*, u.display_name AS cm_name FROM judge_requests r "
                "LEFT JOIN users u ON u.id = r.cm_id WHERE r.id = ?",
                (job["judge_request_id"],),
            ).fetchone()
            answer = conn.execute(
                "SELECT a.*, u.display_name AS judge_name FROM judge_answers a "
                "LEFT JOIN users u ON u.id = a.judge_id WHERE a.id = ?",
                (job["judge_answer_id"],),
            ).fetchone() if job["judge_answer_id"] else None
        e = html.escape
        code = e(request["ticket_code"] or f"#{request['ticket_id']}")
        link = f"\n\n<a href=\"{e(self.public_url)}/judge-requests?id={request['id']}\">Открыть вопрос в платформе</a>" \
            if self.public_url else ""
        number = request_label(request)
        if job["kind"] == "question":
            title = "Уточнение для судей" if request["parent_request_id"] else "Новый вопрос судьям"
            return (
                f"<b>{title}</b> · {number}\n\n"
                f"Турнир: {e(tournament_label(request['tournament']))}\n"
                f"Тикет: {code}\n"
                f"КМ: {e(request['cm_name'] or '—')}\n\n"
                f"Вопрос:\n{e(request['question_text'])}\n\n"
                f"Статус: ожидает ответа судьи.{link}"
            )
        waited = (_parse(answer["created_at_utc"]) - _parse(request["created_at_utc"])).total_seconds()
        minutes = max(1, round(waited / 60))
        question = (f"Турнир: {e(tournament_label(request['tournament']))}\n"
                    f"Вопрос:\n{e(request['question_text'])}\n\n") if standalone else ""
        return (
            f"<b>Ответ судьи</b> · {number}\n\n"
            f"Тикет: {code}\n"
            f"{question}"
            f"Судья: {e(answer['judge_name'] or '—')}\n\n"
            f"Ответ:\n{e(answer['answer_text'])}\n\n"
            f"Время ответа: {minutes} мин.\n"
            f"Замечание по ответу — реплаем на это сообщение.{link}"
        )

    # ------------------------------------------------------------ time
    def time_breakdown(self, ticket: dict) -> dict:
        intervals = self.repo.intervals(ticket["id"])
        closed = ticket["closed_at_utc"] if ticket["status"] in ("closed", "discarded") else None
        return compute_breakdown(ticket["created_at_utc"], closed, intervals, self.clock())

    def mock_update(self, tournament: str, update: dict) -> bool:
        """Только в режиме mock: прогнать поддельный update из служебной группы
        тем же путём, что и настоящий (для локальной проверки замечаний)."""
        if self.mode != "mock":
            raise JudgeError("not_mock", "Доступно только при JUDGE_TELEGRAM_MODE=mock.")
        message = update.get("message") if isinstance(update.get("message"), dict) else update
        return self.handle_telegram_message(tournament, message)


def request_label(request) -> str:
    """«Вопрос №2» или «Уточнение №1 к вопросу №2» — то, что видит человек."""
    number = request["question_no"] or request["round"]
    if request["clarification_no"]:
        return f"Уточнение №{request['clarification_no']} к вопросу №{number}"
    return f"Вопрос №{number}"


def mock_reply(chat_id: str, reply_to: str, *, user_id: int = 5001, text: str = "Проверьте пункт регламента",
               message_id: int | None = None) -> dict:
    """Поддельный реплай служебной группы — для тестов и локальной проверки."""
    return {
        "message_id": message_id or secrets.randbelow(10**6) + 10,
        "from": {"id": user_id, "is_bot": False, "first_name": "Наблюдатель"},
        "chat": {"id": int(chat_id), "type": "supergroup"},
        "reply_to_message": {"message_id": int(reply_to)},
        "text": text,
    }


__all__ = ["JudgeService", "JudgeError", "compute_breakdown", "read_config", "mock_reply"]
