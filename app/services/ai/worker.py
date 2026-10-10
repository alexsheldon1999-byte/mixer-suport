"""Фоновый воркер ИИ: тема, черновик, автоответ — в зависимости от режима.

Работает **вне пути приёма сообщений**: тикет создаётся мгновенно, воркер
догоняет через несколько секунд. Telegram отдаёт апдейты последовательно, и
блокирующий вызов модели затормозил бы приём остальных (docs/AI.md §6.3).
"""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass, replace

from app.services.ai import modes
from app.services.ai.classifier import classify_topic
from app.services.ai.first_line import compose_answer
from app.services.ai.knowledge import build_policy
from app.services.ai.retrieval import retrieval_query, retrieve_knowledge
from app.services.ai.rules import must_escalate
from app.services.richtext import html_to_plain
from app.services.sources import source_label
from app.services.topics import UNKNOWN, priority_of
from app.services.tournaments import tournament_label

logger = logging.getLogger(__name__)

# По скольким символам узнаём уже отправленный скрипт. Первые строки у скриптов
# различаются заголовком, а сравнивать целиком нельзя: при отправке текст
# проходит через рендер и меняется в мелочах.
_SENT_MATCH_CHARS = 60


def _already_sent(content: str, dialogue) -> bool:
    """Отправляли ли этот готовый ответ в текущей переписке."""
    head = html_to_plain(content).strip()[:_SENT_MATCH_CHARS]
    if not head:
        return False
    return any(who != "user" and head in html_to_plain(text or "") for who, text in dialogue)

# Что модель имеет право видеть в режиме автоответа: только фрагменты, которые
# супервайзер разрешил произносить без человека.
AUTO_SAFETY = ("auto",)


@dataclass(frozen=True, slots=True)
class Job:
    ticket_id: int
    text: str
    has_attachments: bool = False
    message_id: int | None = None


class AiWorker:
    """Одна демон-нить, очередь заданий.

    ponytail: при 100 обращениях в день очередь не растёт дальше пары элементов.
    Апгрейд — настоящая очередь задач за тем же `schedule()`.
    """

    def __init__(
        self, provider, tickets, *, usage=None, settings_repo=None, suggestions=None,
        scripts=None, knowledge=None, embedding_provider=None, service=None, model: str = "",
        min_confidence: float = 0.7,
    ) -> None:
        self._provider = provider
        self._tickets = tickets
        self._usage = usage
        self._settings = settings_repo
        self._suggestions = suggestions
        self._scripts = scripts
        self._knowledge = knowledge
        self._embedding_provider = embedding_provider
        self._service = service  # для отправки ответа пользователю
        self._model = model
        self._min_confidence = min_confidence
        self._queue: queue.Queue[Job] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="ai-worker", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ api
    def schedule(self, ticket_id: int, text: str | None, *, has_attachments: bool = False,
                 message_id: int | None = None) -> bool:
        mode = self._mode()
        if mode == modes.OFF:
            logger.info("ai schedule skipped", extra={"_ticket_id": ticket_id, "_reason": "mode_off"})
            return False
        logger.info("ai scheduled", extra={"_ticket_id": ticket_id, "_mode": mode, "_message_id": message_id})
        self._queue.put(Job(ticket_id, text or "", has_attachments, message_id))
        return True

    def handles_reply(self) -> bool:
        """True, если ответ пользователю (или его отсутствие) — забота воркера.
        Тогда приём НЕ шлёт статичное подтверждение, иначе будет два сообщения."""
        return self._mode() == modes.AUTO

    def wants_followup(self, ticket) -> bool:
        """Брать ли в работу **последующие** сообщения в уже открытом тикете.

        Разные режимы отвечают по-разному:
        - classify — нет: тема определяется по первому сообщению;
        - draft    — да: черновик полезен менеджеру на каждую реплику;
        - auto     — только пока за тикет не взялся человек. Иначе бот начнёт
          говорить поверх менеджера, который уже ведёт диалог.
        """
        mode = self._mode()
        if mode in (modes.OFF, modes.CLASSIFY):
            return False
        if mode == modes.DRAFT:
            return True
        return ticket.assigned_cm_id is None and ticket.first_response_at_utc is None

    def wants_claim_backfill(self, ticket) -> bool:
        """Whether claiming an unprocessed ticket should still enqueue AI.

        Drafts are for the manager, so taking a ticket must not suppress them.
        Auto mode stays out once a human has claimed the conversation.
        """
        mode = self._mode()
        return mode in (modes.CLASSIFY, modes.DRAFT) and ticket.ai_state == "idle"

    # --------------------------------------------------------------- внутри
    def _mode(self) -> str:
        if self._settings is None:
            return modes.DEFAULT_MODE
        mode = self._settings.get(modes.SETTING_MODE, modes.DEFAULT_MODE)
        return mode if modes.is_valid_mode(mode) else modes.DEFAULT_MODE

    def _auto_topics(self) -> list[str]:
        if self._settings is None:
            return []
        return self._settings.get(modes.SETTING_AUTO_TOPICS, modes.DEFAULT_AUTO_TOPICS) or []

    def _run(self) -> None:
        while True:
            job = self._queue.get()
            try:
                self._handle(job)
            except Exception as exc:  # нить не должна умирать никогда
                logger.warning("ai worker error", extra={"_error": str(exc)}, exc_info=True)
                self._fallback(job)
            finally:
                self._queue.task_done()

    def _handle(self, job: Job) -> None:
        mode = self._mode()
        if mode == modes.OFF:
            return
        if mode == modes.CLASSIFY:
            self._classify_only(job)
            return
        self._answer(job, mode)

    def _classify_only(self, job: Job) -> None:
        topic, tokens_in, tokens_out = classify_topic(self._provider, job.text)
        self._record("classify", tokens_in, tokens_out, job.ticket_id)
        if topic != UNKNOWN:
            self._tickets.set_topic(job.ticket_id, topic, priority_of(topic))

    def _answer(self, job: Job, mode: str) -> None:
        self._tickets.set_ai_state(job.ticket_id, "handling")
        dialogue = self._dialogue(job.ticket_id)
        ticket = self._tickets.get_by_id(job.ticket_id)
        query = retrieval_query(dialogue, job.text)
        retrieval = (
            retrieve_knowledge(
                self._knowledge, self._scripts, query, embedding_provider=self._embedding_provider,
                tournament=ticket.tournament if ticket else None,
                source=ticket.source if ticket else None,
                topic=ticket.topic if ticket and ticket.topic != UNKNOWN else None,
                # В автоответе модель вообще не видит того, что произносить без
                # человека нельзя: гейт по процитированным источникам ловит уже
                # не всё — пересказать соседний абзац он не мешает.
                safety=AUTO_SAFETY if mode == modes.AUTO else None,
            )
            if self._scripts else None
        )
        knowledge = retrieval.text if retrieval is not None else ""

        if mode == modes.AUTO and retrieval is not None and not retrieval.chunks:
            # Цитировать нечего — значит и отвечать нечем. Вызов модели тут
            # только потратил бы деньги и дал бы шанс сочинить ответ из воздуха.
            reason = "в регламенте нет подходящего фрагмента"
            self._log_retrieval(job, mode, retrieval, ticket, blocked=reason,
                                final_outcome="escalated", query=query)
            self._suggest("escalate", "", 0.0, reason, job)
            self._escalate(job.ticket_id, reason, notify=True)
            return

        # Канал важен для ответа: часть правил регламента разрешена только в
        # личке бота и запрещена в публичных каналах.
        context_label = ""
        if ticket is not None:
            context_label = f"{tournament_label(ticket.tournament)} / {source_label(ticket.source)}"
        policy = build_policy(self._scripts) if self._scripts is not None else ""
        draft = compose_answer(self._provider, knowledge, dialogue, context_label, policy)
        self._record("draft" if mode == modes.DRAFT else "first_line",
                     draft.tokens_in, draft.tokens_out, job.ticket_id)

        topic = draft.topic
        if topic == UNKNOWN and draft.answered:
            # Модель дала ответ, но не заполнила тему. Без темы правило автоответа
            # отбросит готовый ответ, поэтому тему надо добрать — но сначала
            # бесплатно: у тикета она, как правило, уже определена по первому
            # сообщению. К модели идём, только если и там пусто.
            topic = ticket.topic if ticket and ticket.topic != UNKNOWN else UNKNOWN
            if topic == UNKNOWN:
                topic, extra_in, extra_out = classify_topic(self._provider, job.text)
                self._record("classify", extra_in, extra_out, job.ticket_id)
            draft = replace(draft, topic=topic)

        if topic != UNKNOWN:
            self._tickets.set_topic(job.ticket_id, topic, priority_of(topic))

        # Правила кода сильнее суждения модели.
        blocked = must_escalate(
            text=job.text,
            has_attachments=job.has_attachments,
            topic=draft.topic,
            auto_topics=self._auto_topics(),
            ai_replies=self._tickets.count_ai_replies(job.ticket_id),
            confidence=draft.confidence,
            min_confidence=self._min_confidence,
        ) if mode == modes.AUTO else None
        # Модель выбрала утверждённую формулировку — берём её целиком из
        # скрипта, а не из чанка: длинный скрипт при индексации режется, и
        # пересказ куском был бы обрывком.
        script_id, script_text = self._chosen_script(retrieval, draft, dialogue)
        if script_text:
            draft = replace(draft, reply=script_text)
        elif draft.action == "answer" and not draft.reply:
            # Модель сослалась на готовый ответ, которого нет: своего текста она
            # при этом не написала, и отправлять нечего.
            draft = replace(draft, action="escalate", reply="",
                            reason="модель выбрала несуществующий готовый ответ")

        cited = list(retrieval.resolve(draft.source_ids)[0]) if retrieval is not None else []
        if mode == modes.AUTO and not blocked:
            blocked = self._source_block(retrieval, draft)
        final_outcome = "draft" if mode == modes.DRAFT else ("escalated" if blocked or not draft.answered else "answered")

        self._log_retrieval(
            job, mode, retrieval, ticket, blocked=blocked, final_outcome=final_outcome,
            draft=draft, cited=cited, query=query,
        )
        self._suggest(draft.action, draft.reply, draft.confidence, blocked or draft.reason, job,
                      script_id=script_id)

        if mode == modes.DRAFT or not draft.answered or blocked:
            self._escalate(job.ticket_id, blocked or draft.reason, notify=mode == modes.AUTO)
            return

        self._send(job.ticket_id, draft.reply)

    def _log_retrieval(self, job: Job, mode: str, retrieval, ticket, *, blocked: str | None,
                       final_outcome: str, draft=None, cited: list[str] | None = None,
                       query: str | None = None) -> None:
        if self._knowledge is None or retrieval is None:
            return
        self._knowledge.log_retrieval(
            ticket_id=job.ticket_id,
            message_id=job.message_id,
            # Именно тот запрос, которым искали, а не исходный текст: они
            # расходятся (хвост диалога, распознанный код), и при разборе
            # кейса сырой текст сбивает с толку.
            query=query or job.text,
            mode=mode,
            retrieved=list(retrieval.chunks),
            prompt_chunk_ids=list(retrieval.chunk_ids),
            returned_source_ids=cited or [],
            action=draft.action if draft is not None else None,
            blocked_reason=blocked,
            tournament=ticket.tournament if ticket else None,
            source=ticket.source if ticket else None,
            ticket_topic=ticket.topic if ticket else None,
            draft_topic=draft.topic if draft is not None else None,
            confidence=draft.confidence if draft is not None else None,
            reason=draft.reason if draft is not None else None,
            final_outcome=final_outcome,
            model=self._model,
        )

    def _suggest(self, action: str, reply: str, confidence: float, reason: str, job: Job,
                 script_id: int | None = None) -> None:
        if self._suggestions is not None:
            self._suggestions.create(
                job.ticket_id, job.message_id, action, reply, confidence, reason, self._model,
                script_id=script_id,
            )

    def _chosen_script(self, retrieval, draft, dialogue=()) -> tuple[int | None, str]:
        """Разобрать выбранный моделью «Готовый ответ» в (id скрипта, его текст).

        Пусто, если модель ничего не выбрала, сослалась мимо, указала на
        регламент (внутреннюю инструкцию игроку отправлять нельзя) или выбрала
        то, что в этой переписке уже отправляли.
        """
        if not draft.script_ref or retrieval is None or self._scripts is None:
            return None, ""
        resolved, _unknown = retrieval.resolve([draft.script_ref])
        if not resolved:
            logger.info("ai picked unknown script", extra={"_ref": draft.script_ref})
            return None, ""
        chunk = next((c for c in retrieval.chunks if str(c.get("chunk_id")) == resolved[0]), None)
        if chunk is None or chunk.get("source_kind") != "script":
            return None, ""
        script = self._scripts.get(int(chunk["source_id"]))
        if script is None or script["kind"] != "script":
            return None, ""
        if _already_sent(script["content"], dialogue):
            # Человек это уже читал. Раз он всё равно спрашивает, повтор его не
            # продвинет — нужен ответ по существу, и писать его придётся модели.
            logger.info("ai repeated script suppressed", extra={"_script_id": script["id"]})
            return None, ""
        return int(script["id"]), str(script["content"])

    def _source_block(self, retrieval, draft) -> str | None:
        """Ответ разрешён, только если он опирается на найденные фрагменты.

        Проверка safety здесь дублирует фильтр ретривала намеренно: это граница,
        за которой ответ уходит игроку без человека, и одной точки отказа мало.
        """
        if not draft.answered:
            return None
        if retrieval is None or not retrieval.chunks:
            return "нет найденных источников для автоответа"
        resolved, unknown = retrieval.resolve(draft.source_ids)
        if unknown:
            return f"модель сослалась на неизвестный источник: {unknown[0]}"
        if not resolved:
            return "модель не указала источники"
        chunks_by_id = {str(chunk["chunk_id"]): chunk for chunk in retrieval.chunks}
        for chunk_id in resolved:
            if chunks_by_id.get(chunk_id, {}).get("safety", "auto") != "auto":
                return f"источник «{chunk_id}» не разрешён для автоответа"
        return None

    def _dialogue(self, ticket_id: int) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for message in self._tickets.get_messages(ticket_id):
            if not message.text:
                continue
            who = "user" if message.direction == "in" else "support"
            out.append((who, message.text))
        return out

    def _send(self, ticket_id: int, reply: str) -> None:
        ticket = self._tickets.get_by_id(ticket_id)
        if ticket is None or self._service is None:
            return
        result = self._service.send_as_ai(ticket, reply)
        if result is None:  # не смогли доставить — пусть разбирается человек
            self._escalate(ticket_id, "не удалось отправить ответ", notify=True)
            return
        self._tickets.mark_ai_replied(ticket_id)
        logger.info("ai answered", extra={"_ticket_id": ticket_id})

    def _escalate(self, ticket_id: int, reason: str, *, notify: bool) -> None:
        # Передача засчитывается только там, где ИИ действительно вёл разговор.
        # В режиме черновиков он не пишет игроку ни строчки, и обращение всё это
        # время было работой менеджера — его секундомер идёт с создания.
        self._tickets.mark_escalated(ticket_id, handover=self._mode() == modes.AUTO)
        if notify and self._service is not None:
            # Пользователь не должен остаться без реакции — шлём обычное
            # подтверждение приёма, то же, что и до внедрения ИИ.
            self._service.send_auto_ack(ticket_id)
        logger.info("ai escalated", extra={"_ticket_id": ticket_id, "_reason": reason})

    def _fallback(self, job: Job) -> None:
        """Аварийный путь: что бы ни сломалось, обращение уходит человеку."""
        try:
            self._escalate(job.ticket_id, "внутренняя ошибка ИИ", notify=self._mode() == modes.AUTO)
        except Exception:
            logger.exception("ai fallback failed", extra={"_ticket_id": job.ticket_id})

    def _record(self, purpose: str, tokens_in: int, tokens_out: int, ticket_id: int) -> None:
        if self._usage is not None:
            self._usage.record(purpose, tokens_in, tokens_out, ticket_id=ticket_id)
