"""Черновики (фаза 2) и автоответ (фаза 4).

Главное, что здесь проверяется: **что бы ни сделала модель, обращение не
теряется** — оно либо получает ответ, либо уходит человеку с подтверждением.
"""
import json

import pytest

from app.services.ai import modes
from app.services.ai.first_line import compose_answer
from app.services.ai.provider import AiResult
from app.services.ai.rules import must_escalate
from app.services.ai.worker import AiWorker
from app.storage.suggestions import SuggestionRepository
from tests.conftest import seed_ticket, use_recording_adapter


class FakeProvider:
    def __init__(self, data=None, error=None):
        self.data = data or {}
        self.error = error
        self.calls = []

    def complete_json(self, system, user):
        self.calls.append((system, user))
        if self.error:
            raise self.error
        return AiResult(data=self.data, tokens_in=300, tokens_out=40)


def _worker(client, provider, mode, topics=("gameplay", "other")):
    app = client.app
    app.state.settings.set(modes.SETTING_MODE, mode)
    app.state.settings.set(modes.SETTING_AUTO_TOPICS, list(topics))
    return AiWorker(
        provider, app.state.service.tickets,
        settings_repo=app.state.settings,
        suggestions=app.state.suggestions,
        scripts=app.state.scripts,
        knowledge=app.state.knowledge,
        service=app.state.service,
        model="test-model",
    )


def _regulation_source(client, title: str, content: str) -> str:
    row = client.app.state.scripts.create(title, content, kind="regulation")
    return f"regulation:{row['id']}:0"


# --------------------------------------------------------------- разбор ответа
def test_answer_is_sanitized_and_capped():
    provider = FakeProvider({"action": "answer", "topic": "gameplay",
                             "reply": "<b>Турнир</b> в пятницу<script>alert(1)</script>",
                             "confidence": 0.9})
    draft = compose_answer(provider, "регламент", [("user", "когда турнир")])
    assert draft.answered
    assert "<script>" not in draft.reply and "alert" not in draft.reply
    assert "<b>Турнир</b>" in draft.reply


@pytest.mark.parametrize("data", [
    {"action": "escalate", "topic": "finance", "reason": "нет данных"},
    {"action": "нечто", "topic": "gameplay"},
    {"action": "answer", "topic": "gameplay", "reply": "   "},
    {},
])
def test_any_bad_answer_becomes_escalation(data):
    draft = compose_answer(FakeProvider(data), "регламент", [("user", "вопрос")])
    assert not draft.answered


def test_dead_model_escalates_instead_of_raising():
    draft = compose_answer(FakeProvider(error=TimeoutError()), "рег", [("user", "?")])
    assert draft.action == "escalate" and draft.reason == "модель недоступна"


def test_channel_reaches_the_model_but_not_the_cached_prefix():
    """Часть правил регламента привязана к каналу, поэтому канал обязан дойти
    до модели. Но только в изменяемой части: попади он в системный промпт —
    кэш провайдера обнулялся бы на каждом обращении из другого источника."""
    provider = FakeProvider({"action": "answer", "topic": "gameplay", "reply": "ок"})
    compose_answer(provider, "регламент", [("user", "?")], "Сообщения канала")
    system, user = provider.calls[0]
    assert "Сообщения канала" in user
    assert "Сообщения канала" not in system


def _rate_limit(retry_after: str | None = None):
    import httpx

    request = httpx.Request("POST", "https://example/api")
    headers = {"retry-after": retry_after} if retry_after else {}
    response = httpx.Response(429, request=request, headers=headers)
    return httpx.HTTPStatusError("429", request=request, response=response)


def test_exhausted_quota_is_not_retried():
    """Суточная квота: повтор её не вылечит, зато спишет ещё один запрос.
    Попытка должна быть ровно одна, а причина — названа отдельно от сбоя связи."""
    provider = FakeProvider(error=_rate_limit())
    draft = compose_answer(provider, "рег", [("user", "?")])
    assert draft.action == "escalate"
    assert draft.reason == "исчерпан лимит запросов к модели"
    assert len(provider.calls) == 1


def test_minute_limit_is_waited_out(monkeypatch):
    """Минутный лимит — наоборот: он отпускает через секунды, и подождать
    дешевле, чем зря отправить обращение менеджеру. Ждём ровно столько,
    сколько просит провайдер, плюс секунда на освобождение счётчика."""
    slept: list[float] = []
    monkeypatch.setattr("app.services.ai.first_line.time.sleep", slept.append)

    provider = FakeProvider(error=_rate_limit("7"))
    compose_answer(provider, "рег", [("user", "?")])
    assert len(provider.calls) == 2
    assert slept == [8.0]


def test_absurdly_long_wait_is_not_honoured(monkeypatch):
    """Пользователь не будет ждать час — такой лимит равносилен суточному."""
    monkeypatch.setattr("app.services.ai.first_line.time.sleep",
                        lambda _: pytest.fail("ждать так долго нельзя"))
    provider = FakeProvider(error=_rate_limit("3600"))
    assert compose_answer(provider, "рег", [("user", "?")]).action == "escalate"
    assert len(provider.calls) == 1


# ------------------------------------------------------------------- правила
@pytest.mark.parametrize("kwargs,expected_fragment", [
    (dict(has_attachments=True), "файл"),
    (dict(text="дайте оператора"), "оператора"),
    (dict(topic="finance"), "не включена"),
    (dict(ai_replies=3), "несколько раз"),
    (dict(confidence=0.2), "уверенность"),
])
def test_hard_rules_win_over_the_model(kwargs, expected_fragment):
    base = dict(text="вопрос", has_attachments=False, topic="gameplay",
                auto_topics=["gameplay"], ai_replies=0, confidence=0.95, min_confidence=0.7)
    reason = must_escalate(**{**base, **kwargs})
    assert reason and expected_fragment in reason


def test_allowed_case_is_not_escalated():
    assert must_escalate(text="когда турнир", has_attachments=False, topic="gameplay",
                         auto_topics=["gameplay"], ai_replies=0, confidence=0.9,
                         min_confidence=0.7) is None


# ------------------------------------------------ вопрос про личные данные
@pytest.mark.parametrize("text", [
    "какой у меня баланс",
    "где мои деньги за турнир",
    "почему мою заявку отклонили",
    "когда придёт моя выплата",
    "мне не пришли деньги",
    "мой приз не зачислили",
    "проверьте статус моей заявки",
    "наша команда не получила выплату",
])
def test_question_about_own_money_or_application_goes_to_a_human(text):
    """Ответа на такой вопрос нет ни в одном регламенте: это состояние игрока.

    Ретривал их не отсекает и не должен — «какой у меня баланс» сводится к терму
    «баланс», а он в регламенте есть. Значит выдача не пустая, эскалация «нечего
    цитировать» не срабатывает, и без этого правила последним барьером остаётся
    суждение модели.
    """
    reason = must_escalate(
        text=text, has_attachments=False, topic="finance", auto_topics=["finance", "authorization"],
        ai_replies=0, confidence=0.99, min_confidence=0.7,
    )
    assert reason == "вопрос про личные данные игрока — их у бота нет"


@pytest.mark.parametrize("text", [
    "какие бывают выплаты",
    "как начисляются бонусы",
    "когда придут выплаты победителям",
    "что такое редукцион",
    "мне дадут дисквалификацию за третью неявку?",
    "какое наказание за неявку",
])
def test_general_rule_questions_still_get_answered(text):
    """Правило ловит пару «личное местоимение + предмет». Вопрос про правила —
    даже со словом «мне» — остаётся в автоответе, иначе бот замолчит вовсе."""
    assert must_escalate(
        text=text, has_attachments=False, topic="finance", auto_topics=["finance"],
        ai_replies=0, confidence=0.9, min_confidence=0.7,
    ) is None


# ------------------------------------------------------------- режим черновика
def test_draft_mode_never_writes_to_the_user(client):
    ticket = seed_ticket(client, text="когда начнётся турнир")
    adapter = use_recording_adapter(client)
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "gameplay", "reply": "Турнир стартует в пятницу.", "confidence": 0.9}
    ), modes.DRAFT)

    worker.schedule(ticket.id, "когда начнётся турнир")
    worker._queue.join()

    assert adapter.sent == [], "в режиме черновика пользователю ничего не уходит"
    draft = SuggestionRepository(client.app.state.db).pending_for_ticket(ticket.id)
    assert draft["reply"] == "Турнир стартует в пятницу."
    assert client.app.state.service.tickets.get_by_id(ticket.id).ai_state == "escalated"


def test_cm_accepts_the_draft_and_it_is_sent(client):
    from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

    ticket = seed_ticket(client, text="когда турнир")
    adapter = use_recording_adapter(client)
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "gameplay", "reply": "В пятницу.", "confidence": 0.9}
    ), modes.DRAFT)
    worker.schedule(ticket.id, "когда турнир")
    worker._queue.join()

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm7", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm7", "cm-password-1")

    body = client.get(f"/api/tickets/{ticket.id}").json()
    assert body["suggestion"]["reply"] == "В пятницу."

    res = client.post(f"/api/tickets/{ticket.id}/suggestion/{body['suggestion']['id']}",
                      json={"outcome": "accepted"})
    assert res.status_code == 200
    assert adapter.sent[-1][1] == "В пятницу."
    # Решение принято — черновик больше не висит.
    assert client.get(f"/api/tickets/{ticket.id}").json()["suggestion"] is None


def test_model_picks_a_ready_answer_and_it_is_sent_verbatim(client):
    """Утверждённые формулировки для того и утверждались.

    Раньше модель пересказывала скрипт своими словами: игроку уходил похожий,
    но другой текст, а картинка из скрипта терялась совсем — её пересказать
    нельзя. Теперь модель возвращает номер готового ответа, а отправляется сам
    скрипт целиком.
    """
    from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

    ticket = seed_ticket(client, text="как пройти верификацию профиля")
    adapter = use_recording_adapter(client)
    script = client.app.state.scripts.create(
        "Шаг 3 из 3. Верифицируй профиль",
        "Осталось заполнить игровой профиль и пройти верификацию.\n"
        "1. Открой свой профиль на сайте.\n2. Нажми кнопку верификации.",
        kind="script",
    )
    # Модель отвечает номером фрагмента, а не текстом.
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "gameplay", "reply": "", "script_id": "1", "confidence": 0.9}
    ), modes.DRAFT)
    worker.schedule(ticket.id, "как пройти верификацию профиля")
    worker._queue.join()

    draft = SuggestionRepository(client.app.state.db).pending_for_ticket(ticket.id)
    assert draft is not None, "черновик должен появиться"
    assert draft["script_id"] == script["id"], "выбран именно готовый ответ"
    assert "Нажми кнопку верификации" in draft["reply"], "в карточке виден текст скрипта"

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm-script", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm-script", "cm-password-1")

    body = client.get(f"/api/tickets/{ticket.id}").json()
    assert body["suggestion"]["script_title"] == "Шаг 3 из 3. Верифицируй профиль"

    res = client.post(f"/api/tickets/{ticket.id}/suggestion/{body['suggestion']['id']}",
                      json={"outcome": "accepted"})
    assert res.status_code == 200
    assert any("Нажми кнопку верификации" in text for _, text in adapter.sent)


def test_ready_answer_is_not_sent_twice(client):
    """Игрок прочитал скрипт и всё равно спрашивает — повтор его не продвинет.

    Живой случай: после «Шага 1» игрок спросил, где найти приложение, и получил
    тот же шаг целиком вместо ответа на вопрос.
    """
    ticket = seed_ticket(client, text="как пройти верификацию профиля")
    use_recording_adapter(client)
    scripts = client.app.state.scripts
    scripts.create(
        "Шаг 1 из 3. Создай кошелёк",
        "Скачай приложение Tb+ или PayCash и заведи кошелёк для верификации профиля.",
        kind="script",
    )
    tickets = client.app.state.service.tickets
    # Скрипт уже отправлен менеджером в этой переписке.
    tickets.add_message(ticket.id, direction="out", author_type="cm",
                        text="Скачай приложение Tb+ или PayCash и заведи кошелёк для верификации профиля.")
    tickets.add_message(ticket.id, direction="in", author_type="user",
                        text="не могу найти Tb+, есть ссылка?")

    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "gameplay", "reply": "Ссылка на приложение есть в App Store.",
         "script_id": "1", "confidence": 0.9}
    ), modes.DRAFT)
    worker.schedule(ticket.id, "не могу найти Tb+, есть ссылка?")
    worker._queue.join()

    draft = SuggestionRepository(client.app.state.db).pending_for_ticket(ticket.id)
    assert draft["script_id"] is None, "повторно тот же готовый ответ не предлагаем"
    assert draft["reply"] == "Ссылка на приложение есть в App Store.", "остаётся ответ по существу"


def test_regulation_is_never_sent_as_a_ready_answer(client):
    """Регламент — внутренняя инструкция. Модель может сослаться на него
    номером, но отправлять его игроку нельзя."""
    ticket = seed_ticket(client, text="как проверить заявку в админке")
    use_recording_adapter(client)
    client.app.state.scripts.create(
        "Внутренняя инструкция", "Не показывать игроку: сначала проверь заявку в админке.",
        kind="regulation",
    )
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "gameplay", "reply": "Проверяю вашу заявку.",
         "script_id": "1", "confidence": 0.9}
    ), modes.DRAFT)
    worker.schedule(ticket.id, "как проверить заявку в админке")
    worker._queue.join()

    draft = SuggestionRepository(client.app.state.db).pending_for_ticket(ticket.id)
    assert draft["script_id"] is None, "регламент не может стать готовым ответом"
    assert "Не показывать игроку" not in draft["reply"]


def test_rejected_draft_is_not_sent(client):
    from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

    ticket = seed_ticket(client, text="вопрос")
    adapter = use_recording_adapter(client)
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "other", "reply": "Ответ.", "confidence": 0.9}
    ), modes.DRAFT)
    worker.schedule(ticket.id, "вопрос")
    worker._queue.join()

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm8", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm8", "cm-password-1")

    sid = client.get(f"/api/tickets/{ticket.id}").json()["suggestion"]["id"]
    client.post(f"/api/tickets/{ticket.id}/suggestion/{sid}", json={"outcome": "rejected"})
    assert adapter.sent == []


def test_escalated_draft_is_visible_to_cm(client):
    from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login

    ticket = seed_ticket(client, text="тест")
    worker = _worker(client, FakeProvider(
        {"action": "escalate", "topic": "other", "reason": "нет конкретного вопроса"}
    ), modes.DRAFT)
    worker.schedule(ticket.id, "тест")
    worker._queue.join()

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    client.post("/api/cms", json={"username": "cm-escalated-draft", "password": "cm-password-1", "display_name": "CM"})
    client.cookies.clear()
    login(client, "cm-escalated-draft", "cm-password-1")

    body = client.get(f"/api/tickets/{ticket.id}").json()
    assert body["suggestion"]["action"] == "escalate"
    assert body["suggestion"]["reason"] == "нет конкретного вопроса"
    assert client.post(
        f"/api/tickets/{ticket.id}/suggestion/{body['suggestion']['id']}",
        json={"outcome": "accepted"},
    ).status_code == 400


# --------------------------------------------------------------- автоответ
def test_auto_mode_answers_an_allowed_topic(client):
    ticket = seed_ticket(client, text="когда турнир")
    adapter = use_recording_adapter(client)
    source_id = _regulation_source(client, "Турнир", "Турнир проходит в пятницу.")
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "gameplay", "reply": "Турнир в пятницу.",
         "confidence": 0.95, "source_ids": [source_id]}
    ), modes.AUTO)

    worker.schedule(ticket.id, "когда турнир")
    worker._queue.join()

    assert adapter.sent[-1][1] == "Турнир в пятницу."
    updated = client.app.state.service.tickets.get_by_id(ticket.id)
    assert updated.ai_state == "answered"
    assert updated.ai_replied_at_utc is not None
    # Ответ ИИ не считается реакцией живого менеджера.
    assert updated.first_response_at_utc is None


def test_auto_mode_escalates_money_and_still_reassures_the_user(client):
    ticket = seed_ticket(client, text="не пришла выплата")
    adapter = use_recording_adapter(client)
    worker = _worker(client, FakeProvider(
        {"action": "answer", "topic": "finance", "reply": "Деньги придут завтра.", "confidence": 0.99}
    ), modes.AUTO, topics=("gameplay",))

    worker.schedule(ticket.id, "не пришла выплата")
    worker._queue.join()

    sent = [text for _, text in adapter.sent]
    assert "Деньги придут завтра." not in sent, "тема не включена — выдумка модели не должна уйти игроку"
    assert any("принят в работу" in text for text in sent), "пользователь получил подтверждение"
    updated = client.app.state.service.tickets.get_by_id(ticket.id)
    assert updated.ai_state == "escalated" and updated.escalated_at_utc is not None


def test_cm_reaction_is_measured_from_escalation(client):
    """Минуты, пока с игроком общался ИИ, не должны идти менеджеру в минус."""
    ticket = seed_ticket(client, text="вопрос")
    tickets = client.app.state.service.tickets
    tickets.mark_escalated(ticket.id)

    rows = tickets.reaction_rows("2000-01-01", "2100-01-01")
    tickets.claim(ticket.id, 1)
    tickets.mark_first_response(ticket.id, 1)
    rows = tickets.reaction_rows("2000-01-01", "2100-01-01")

    escalated = tickets.get_by_id(ticket.id).escalated_at_utc
    assert rows[0]["created_at_utc"] == escalated


def test_escalation_after_the_answer_does_not_start_the_clock(client):
    """Менеджер обогнал воркера, пока тот ходил в модель.

    Отметка передачи, поставленная после ответа, запускала секундомер после
    финиша: время реакции выходило отрицательным, и обращение молча выпадало из
    среднего. Выпадали при этом самые быстрые — обогнать модель может только
    тот, кто ответил за секунды.
    """
    ticket = seed_ticket(client, text="вопрос")
    tickets = client.app.state.service.tickets
    tickets.claim(ticket.id, 1)
    tickets.mark_first_response(ticket.id, 1)

    tickets.mark_escalated(ticket.id)  # воркер закончил уже после ответа

    updated = tickets.get_by_id(ticket.id)
    assert updated.ai_state == "escalated", "что делал ИИ — по-прежнему видно"
    assert updated.escalated_at_utc is None, "но секундомер этим не сдвигается"

    row = tickets.reaction_rows("2000-01-01", "2100-01-01")[0]
    assert row["created_at_utc"] == updated.created_at_utc


def test_draft_mode_never_stamps_a_handover(client):
    """В режиме черновиков ИИ не пишет игроку ни строчки: передавать нечего,
    обращение было работой менеджера с самого начала."""
    ticket = seed_ticket(client, text="как вывести деньги")
    use_recording_adapter(client)
    worker = _worker(client, FakeProvider(
        {"action": "escalate", "topic": "finance", "reply": "", "confidence": 0.4,
         "reason": "нужен оператор"}
    ), modes.DRAFT)

    worker.schedule(ticket.id, "как вывести деньги")
    worker._queue.join()

    updated = client.app.state.service.tickets.get_by_id(ticket.id)
    assert updated.ai_state == "escalated"
    assert updated.escalated_at_utc is None, "черновик — не передача разговора"


def test_a_stale_escalation_mark_does_not_skew_the_average(client):
    """Уже записанные «поздние» отметки не должны портить среднее.

    Правка старта живёт в запросе, а не в миграции: отчёты чинятся сами, без
    переписывания данных.
    """
    from app.services.analytics import average_reaction

    tickets = client.app.state.service.tickets
    fast = seed_ticket(client, text="быстрый", user_id="91", msg_id="f1")
    slow = seed_ticket(client, text="медленный", user_id="92", msg_id="s1")
    for ticket in (fast, slow):
        tickets.claim(ticket.id, 1)
        tickets.mark_first_response(ticket.id, 1)

    with client.app.state.db.connect() as conn:
        # Быстрый: ответ за 10 секунд, отметка эскалации — на минуту позже него.
        conn.execute(
            "UPDATE tickets SET created_at_utc = ?, first_response_at_utc = ?, escalated_at_utc = ? "
            "WHERE id = ?",
            ("2026-08-26T10:00:00+00:00", "2026-08-26T10:00:10+00:00",
             "2026-08-26T10:01:10+00:00", fast.id),
        )
        # Медленный: честные 200 секунд, эскалации не было.
        conn.execute(
            "UPDATE tickets SET created_at_utc = ?, first_response_at_utc = ?, escalated_at_utc = NULL "
            "WHERE id = ?",
            ("2026-08-26T10:00:00+00:00", "2026-08-26T10:03:20+00:00", slow.id),
        )

    rows = tickets.reaction_rows("2026-08-26", "2026-08-27")
    assert len(rows) == 2, "оба обращения участвуют в среднем"
    # (10 + 200) / 2 — а не 200, как было бы с выброшенным быстрым.
    assert average_reaction(rows) == 105


def test_topic_of_the_ticket_is_reused_instead_of_asking_again(client):
    """Если модель не заполнила тему, а у тикета она уже есть — берём готовую,
    без лишнего вызова. Именно здесь ответ терялся на живом тесте."""
    ticket = seed_ticket(client, text="как зарегистрироваться?")
    adapter = use_recording_adapter(client)
    tickets = client.app.state.service.tickets
    tickets.set_topic(ticket.id, "authorization", 2)
    source_id = _regulation_source(
        client, "Регистрация", "Чтобы зарегистрироваться в Super Mixer, создайте кошелёк и войдите."
    )

    provider = FakeProvider({"action": "answer", "reply": "Создайте кошелёк и войдите.",
                             "confidence": 0.9, "source_ids": [source_id]})  # темы в ответе нет
    worker = _worker(client, provider, modes.AUTO, topics=("authorization",))
    worker.schedule(ticket.id, "а как в super mixer?")
    worker._queue.join()

    assert len(provider.calls) == 1, "тема есть у тикета — второй вызов не нужен"
    assert adapter.sent[-1][1] == "Создайте кошелёк и войдите."
    assert tickets.get_by_id(ticket.id).ai_state == "answered"


def test_answer_without_a_topic_is_not_thrown_away(client):
    """Модель иногда отвечает, но не заполняет тему. Готовый ответ нельзя терять
    из-за этого — тема добирается отдельным дешёвым вызовом."""
    ticket = seed_ticket(client, text="как зарегистрироваться в турнире?")
    adapter = use_recording_adapter(client)
    source_id = _regulation_source(client, "Регистрация", "Для участия в турнире зарегистрируйтесь на сайте.")

    class Flaky:
        """Первый вызов — ответ без темы, второй — классификация."""
        def __init__(self):
            self.calls = 0

        def complete_json(self, system, user):
            self.calls += 1
            if self.calls == 1:
                return AiResult(data={"action": "answer", "reply": "Зарегистрируйтесь на сайте.",
                                      "confidence": 0.95, "source_ids": [source_id]},
                                tokens_in=2600, tokens_out=550)
            return AiResult(data={"topic": "gameplay"}, tokens_in=120, tokens_out=8)

    provider = Flaky()
    worker = _worker(client, provider, modes.AUTO, topics=("gameplay",))
    worker.schedule(ticket.id, "как зарегистрироваться в турнире?")
    worker._queue.join()

    assert provider.calls == 2, "тема должна добираться вторым вызовом"
    assert adapter.sent[-1][1] == "Зарегистрируйтесь на сайте."
    updated = client.app.state.service.tickets.get_by_id(ticket.id)
    assert (updated.ai_state, updated.topic) == ("answered", "gameplay")


def _followup(client, text, user_id="42", msg_id="2"):
    """Второе сообщение того же пользователя в тот же открытый тикет."""
    from datetime import datetime, timezone

    from app.models import InboundMessage

    return client.app.state.service.ingest_inbound(InboundMessage(
        platform="telegram", external_user_id=user_id, display_name="Ann",
        conversation_ref={"chat_id": 555}, external_username="ann", text=text,
        external_message_id=msg_id, sent_at=datetime(2026, 8, 8, 12, 51, tzinfo=timezone.utc),
    ))


def test_ai_answers_follow_up_questions(client):
    """Пользователь уточняет — ИИ отвечает, а не замолкает после первой реплики."""
    ticket = seed_ticket(client, text="как зарегистрироваться?")
    adapter = use_recording_adapter(client)
    source_id = _regulation_source(
        client, "Регистрация", "В Super Mixer регистрация одинакова для обоих турниров."
    )
    provider = FakeProvider({"action": "answer", "topic": "gameplay",
                             "reply": "Регистрация одинакова для обоих турниров.",
                             "confidence": 0.9, "source_ids": [source_id]})
    client.app.state.service.classifier = _worker(client, provider, modes.AUTO)

    _followup(client, "а как в super mixer?")
    client.app.state.service.classifier._queue.join()

    assert adapter.sent[-1][1] == "Регистрация одинакова для обоих турниров."
    assert len(provider.calls) == 1, "уточнение должно дойти до модели"


def test_ai_stays_out_once_a_human_took_the_ticket(client):
    """Менеджер ведёт диалог — бот молчит, иначе он говорит поверх человека."""
    ticket = seed_ticket(client, text="как зарегистрироваться?")
    adapter = use_recording_adapter(client)
    provider = FakeProvider({"action": "answer", "topic": "gameplay", "reply": "Ответ бота.", "confidence": 0.9})
    client.app.state.service.classifier = _worker(client, provider, modes.AUTO)

    client.app.state.service.tickets.claim(ticket.id, 1)
    client.app.state.service.tickets.mark_first_response(ticket.id, 1)
    adapter.sent.clear()

    _followup(client, "а как в super mixer?")
    client.app.state.service.classifier._queue.join()

    assert provider.calls == [], "модель не должна вызываться по чужому тикету"
    assert adapter.sent == []


def test_draft_mode_backfills_idle_ticket_on_claim(client):
    ticket = seed_ticket(client, text="как принять участие")
    provider = FakeProvider({"action": "answer", "topic": "gameplay", "reply": "Черновик участия.", "confidence": 0.9})
    client.app.state.service.classifier = _worker(client, provider, modes.DRAFT)

    claimed = client.app.state.service.claim(ticket.id, 1)
    client.app.state.service.classifier._queue.join()

    assert claimed is not None
    draft = SuggestionRepository(client.app.state.db).pending_for_ticket(ticket.id)
    assert draft["reply"] == "Черновик участия."


def test_draft_mode_keeps_suggesting_on_follow_ups(client):
    """В режиме черновика подсказка нужна на каждую реплику, даже после ответа КМ."""
    ticket = seed_ticket(client, text="как зарегистрироваться?")
    use_recording_adapter(client)
    provider = FakeProvider({"action": "answer", "topic": "gameplay", "reply": "Черновик.", "confidence": 0.9})
    client.app.state.service.classifier = _worker(client, provider, modes.DRAFT)
    client.app.state.service.tickets.claim(ticket.id, 1)
    client.app.state.service.tickets.mark_first_response(ticket.id, 1)

    _followup(client, "а как в super mixer?")
    client.app.state.service.classifier._queue.join()

    assert SuggestionRepository(client.app.state.db).pending_for_ticket(ticket.id) is not None
