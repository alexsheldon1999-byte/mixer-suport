import pytest

from app.services.ai import modes
from app.services.ai.retrieval import RetrievalContext, retrieval_query, retrieve_knowledge
from app.services.ai.worker import AiWorker
from app.services.ai.provider import AiResult
from app.storage.knowledge import KnowledgeRepository, chunk_script
from tests.conftest import SUPERUSER, SUPERUSER_PASSWORD, login, seed_ticket, use_recording_adapter


class CapturingProvider:
    def __init__(self, data=None):
        self.calls = []
        self.data = data or {
            "action": "answer",
            "topic": "gameplay",
            "reply": "Финал в пятницу.",
            "confidence": 0.95,
            "source_ids": ["regulation:1:0"],
        }

    def complete_json(self, system, user):
        self.calls.append((system, user))
        return AiResult(data=self.data, tokens_in=100, tokens_out=10)


class FakeEmbeddingProvider:
    provider = "fake"
    model = "tiny"

    def __init__(self):
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(texts)
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        lowered = text.casefold()
        if "cashout" in lowered or "выплат" in lowered or "вывод" in lowered:
            return [1.0, 0.0]
        if "финал" in lowered or "final" in lowered:
            return [0.0, 1.0]
        return [0.0, 0.1]


def _context(*chunk_ids):
    return RetrievalContext("", tuple({"chunk_id": cid, "safety": "auto"} for cid in chunk_ids))


def test_model_may_cite_sources_by_number():
    """Мелкие модели надёжно попадают в «1», но не в «regulation:12:0»."""
    resolved, unknown = _context("regulation:12:0", "script:3:1").resolve(["1", "2"])
    assert resolved == ["regulation:12:0", "script:3:1"] and unknown == []


def test_full_chunk_id_is_still_accepted():
    resolved, unknown = _context("regulation:12:0").resolve(["regulation:12:0"])
    assert resolved == ["regulation:12:0"] and unknown == []


@pytest.mark.parametrize("cited", [["9"], ["0"], ["regulation:99:0"], ["мусор"]])
def test_sources_outside_the_prompt_are_not_resolved(cited):
    """Номер вне выдачи — такая же выдумка, как несуществующий id."""
    resolved, unknown = _context("regulation:12:0").resolve(cited)
    assert resolved == [] and unknown == cited


def test_follow_up_question_is_searched_with_its_context():
    """«А если опоздал?» сам по себе не ищется ничем — смысл в прошлой реплике."""
    dialogue = [("user", "как проходит регистрация"), ("support", "…"), ("user", "а если опоздал?")]
    query = retrieval_query(dialogue, "а если опоздал?")
    assert "регистрация" in query and "опоздал" in query


def test_retrieval_query_falls_back_to_the_message():
    assert retrieval_query([], "когда финал") == "когда финал"


def test_repeated_message_does_not_eat_the_query_window():
    """Игрок повторил себя от нетерпения — обе копии занимали всё окно, и хвост
    диалога пропадал."""
    dialogue = [("user", "как зарегистрироваться"), ("user", "что мне делать?"), ("user", "что мне делать?")]
    query = retrieval_query(dialogue, "что мне делать?")
    assert "зарегистрироваться" in query


def test_reply_without_content_words_is_searched_by_what_support_just_said():
    """«Хорошо, что мне делать?» не содержит ни одного слова для поиска.

    Разбор живого случая: бот сказал «регистрация состоит из трёх шагов»,
    игрок ответил этой фразой, и поиск ушёл в пустоту — нужный скрипт «Шаг 1»
    не попал в выдачу вовсе, а модель сочинила шаг сама.
    """
    dialogue = [
        ("user", "MIXER24"),
        ("support", "Регистрация состоит из трёх коротких шагов. Начинаем?"),
        ("user", "хорошо. что мне делать?"),
    ]
    query = retrieval_query(dialogue, "хорошо. что мне делать?")
    assert "трёх коротких шагов" in query


def test_meaningful_follow_up_is_not_overridden_by_support(client):
    """Запасной путь включается только когда искать нечем: осмысленное уточнение
    должно искаться по себе, а не по реплике поддержки."""
    dialogue = [("support", "Регистрация состоит из трёх шагов."), ("user", "а какой нужен ммр?")]
    query = retrieval_query(dialogue, "а какой нужен ммр?")
    assert "Регистрация состоит" not in query and "ммр" in query


def test_chunks_are_stable_and_semantic():
    row = {
        "id": 7,
        "kind": "regulation",
        "title": "Расписание",
        "content": "Первый пункт.\n\nВторой пункт.",
        "position": 2,
        "updated_at_utc": "2026-08-25T10:00:00+00:00",
    }

    chunks = chunk_script(row)

    assert [c.chunk_id for c in chunks] == ["regulation:7:0"]
    assert chunks[0].content == "Первый пункт.\n\nВторой пункт."


def test_long_document_is_split_into_several_chunks():
    """При прежнем пороге в 1800 символов регламент не резался вовсе: 42
    документа давали ровно 42 чанка, и в промпт уезжал целый раздел."""
    paragraphs = [f"Пункт {i}. " + "Подробное описание правила турнира. " * 8 for i in range(6)]
    chunks = chunk_script({
        "id": 1, "kind": "regulation", "title": "Большой регламент",
        "content": "\n\n".join(paragraphs),
    })

    assert len(chunks) > 1
    assert all(len(chunk.content) <= 700 for chunk in chunks)
    assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))


def test_tiny_tail_is_glued_to_the_previous_chunk():
    """Огрызок в пару символов отдельным фрагментом занимает место в top-k и
    ничего не объясняет."""
    body = "Правило. " * 90  # заведомо больше одного чанка
    chunks = chunk_script({
        "id": 2, "kind": "regulation", "title": "Правила", "content": f"{body}\n\nДа.",
    })

    assert all(len(chunk.content) > 10 for chunk in chunks)


def test_short_document_stays_one_chunk():
    chunks = chunk_script({"id": 3, "kind": "script", "title": "Привет", "content": "Здравствуйте!"})
    assert len(chunks) == 1 and chunks[0].content == "Здравствуйте!"


def test_knowledge_index_retrieves_relevant_chunk(client):
    scripts = client.app.state.scripts
    keep = scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    scripts.create("Выплаты", "Выплаты проверяет менеджер вручную.", kind="regulation")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    rows = repo.search("когда финал super mixer", limit=1)

    assert rows[0]["source_id"] == keep["id"]
    assert "пятницу" in rows[0]["content"]


def test_chunks_inherit_script_metadata(client):
    scripts = client.app.state.scripts
    row = scripts.create(
        "Выплаты", "Заявки на выплаты проверяет менеджер вручную.",
        kind="regulation", tournament="super_mixer", source="discord",
        topic="finance", safety="human_only",
    )
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    rows = repo.search("выплаты менеджер", limit=1)

    assert rows[0]["source_id"] == row["id"]
    assert rows[0]["tournament"] == "super_mixer"
    assert rows[0]["source"] == "discord"
    assert rows[0]["topic"] == "finance"
    assert rows[0]["safety"] == "human_only"


def test_retrieval_filters_by_source_metadata(client):
    scripts = client.app.state.scripts
    scripts.create(
        "Личка", "Инвайт-код активируется в личке бота.",
        kind="regulation", source="bot_dm", topic="authorization",
    )
    public = scripts.create(
        "Публичный канал", "В публичном канале отправляем игрока в Direct сообщества.",
        kind="regulation", source="channel_direct", topic="authorization",
    )
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    rows = repo.hybrid_search("инвайт код direct", source="channel_direct", topic="authorization", limit=3)

    assert rows
    assert {row["source_id"] for row in rows} == {public["id"]}


def test_mixer_cup_participation_prefers_reduction_over_super_mixer_invite(client):
    scripts = client.app.state.scripts
    reduction = scripts.create(
        "Mixer Cup: редукцион",
        "Как принять участие в Mixer Cup: зарегистрироваться на mixer-cup.gg, пополнить кошелёк Tb+/PayCash и сделать взнос через редукцион.",
        kind="regulation", tournament="mixer_cup", source="any", topic="authorization", safety="auto",
    )
    scripts.create(
        "Super Mixer: приглашение",
        "В Super Mixer участие возможно по приглашению.",
        kind="regulation", tournament="super_mixer", source="channel_direct", topic="authorization", safety="auto",
    )
    scripts.create(
        "Mixer Cup: инвайт",
        "Инвайт относится только к бесплатному входу и не используется для общего вопроса как принять участие.",
        kind="regulation", tournament="mixer_cup", source="channel_direct", topic="authorization", safety="auto",
    )
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    rows = repo.hybrid_search(
        "как мне принять участие в турнире",
        tournament="mixer_cup",
        source="channel_direct",
        topic="authorization",
        limit=3,
    )

    assert rows[0]["source_id"] == reduction["id"]
    assert all(row["tournament"] != "super_mixer" for row in rows)


def test_embeddings_are_incremental_by_content_hash(client):
    scripts = client.app.state.scripts
    scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    repo = KnowledgeRepository(client.app.state.db)
    provider = FakeEmbeddingProvider()

    assert repo.rebuild_from_scripts(scripts, provider) == 1
    assert len(provider.calls) == 1
    assert repo.rebuild_from_scripts(scripts, provider) == 1
    assert len(provider.calls) == 1, "unchanged chunks must not be embedded again"


class WiderFakeProvider(FakeEmbeddingProvider):
    """Та же модель, но вектор другой длины — как после смены DIMENSIONS."""

    dimensions = 3

    def _one(self, text: str) -> list[float]:
        return super()._one(text) + [0.0]


def test_vectors_of_another_dimension_are_never_mixed_in(client):
    """Сменили размерность, а старые векторы остались — косинус по ним вернул бы
    ровно ноль для всего подряд, и выдача выглядела бы правдоподобно пустой.

    Правильное поведение — не найти ничего и откатиться на лексику.
    """
    scripts = client.app.state.scripts
    scripts.create("Выплаты", "Заявки на выплаты проверяет менеджер вручную.", kind="regulation")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts, FakeEmbeddingProvider())

    assert repo.vector_search("выплаты", FakeEmbeddingProvider(), limit=3), "свои векторы находятся"
    assert repo.vector_search("выплаты", WiderFakeProvider(), limit=3) == []


def test_stale_dimension_is_treated_as_a_missing_vector(client):
    """Пересчитать вектор нужной длины — иначе поиск останется без векторов
    навсегда: строка в базе есть, а пользоваться ею нельзя."""
    scripts = client.app.state.scripts
    scripts.create("Выплаты", "Заявки на выплаты проверяет менеджер вручную.", kind="regulation")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts, FakeEmbeddingProvider())

    wider = WiderFakeProvider()
    assert repo.embed_missing(wider) == 1, "вектор другой размерности считается отсутствующим"
    assert repo.vector_search("выплаты", wider, limit=3)


def test_one_document_cannot_fill_the_whole_result(client):
    """Соседние абзацы одного текста похожи на запрос одинаково и выстраиваются
    подряд, вытесняя другие документы.

    Разбор живого случая: на «что мне делать дальше» три слота из восьми заняла
    одна статья, и в контекст не попали ни порядок шагов, ни нужный скрипт —
    модель придумала шаг сама.
    """
    scripts = client.app.state.scripts
    long_doc = "\n\n".join(f"Пункт {i}. Регистрация проходит в несколько шагов подряд. " * 6
                           for i in range(6))
    scripts.create("Длинная статья про регистрацию", long_doc, kind="regulation")
    scripts.create("Шаг 1. Создай кошелёк", "Регистрация начинается с кошелька Tb+ или PayCash.", kind="script")
    scripts.create("Шаг 2. Войди на сайт", "Регистрация продолжается входом на сайт.", kind="script")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    # limit=4 при трёх документах: ограничение связывает, добор не нужен.
    rows = repo.hybrid_search("регистрация шаги", limit=4)

    per_document: dict[int, int] = {}
    for row in rows:
        per_document[row["source_id"]] = per_document.get(row["source_id"], 0) + 1
    assert max(per_document.values()) <= 2, "один документ не должен занимать выдачу"
    assert len(per_document) >= 3, "в выдаче должны остаться другие документы"


def test_capped_chunks_are_reused_when_nothing_else_matches(client):
    """Отсечённые дубли не выбрасываются: если больше ничего не нашлось, лучше
    вернуть их, чем пустоту."""
    scripts = client.app.state.scripts
    paragraphs = "\n\n".join(f"Абзац {i} про выплаты и призовые деньги турнира. " * 8 for i in range(5))
    scripts.create("Единственная статья", paragraphs, kind="regulation")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    rows = repo.hybrid_search("выплаты призовые", limit=4)

    assert len(rows) == 4, "выдача не должна усыхать из-за ограничения"


def test_hybrid_retrieval_uses_vector_when_fts_misses(client):
    scripts = client.app.state.scripts
    payouts = scripts.create("Выплаты", "Заявки на выплаты проверяет менеджер вручную.", kind="regulation")
    scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    repo = KnowledgeRepository(client.app.state.db)
    provider = FakeEmbeddingProvider()
    repo.rebuild_from_scripts(scripts, provider)

    rows = repo.hybrid_search("cashout status", provider, limit=1)

    assert rows[0]["source_id"] == payouts["id"]
    assert rows[0]["vector_score"] > 0


def test_worker_uses_retrieved_knowledge_instead_of_full_regulation(client):
    ticket = seed_ticket(client, text="когда финал super mixer")
    use_recording_adapter(client)
    scripts = client.app.state.scripts
    source = scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    scripts.create("Лишний большой раздел", "Это нерелевантный текст про выплаты и документы.", kind="regulation")

    provider = CapturingProvider({"action": "answer", "topic": "gameplay", "reply": "Финал в пятницу.",
                                  "confidence": 0.95, "source_ids": [f"regulation:{source['id']}:0"]})
    client.app.state.settings.set(modes.SETTING_MODE, modes.AUTO)
    client.app.state.settings.set(modes.SETTING_AUTO_TOPICS, ["gameplay"])
    worker = AiWorker(
        provider,
        client.app.state.service.tickets,
        settings_repo=client.app.state.settings,
        scripts=scripts,
        knowledge=client.app.state.knowledge,
        service=client.app.state.service,
    )

    worker.schedule(ticket.id, "когда финал super mixer")
    worker._queue.join()

    system, user = provider.calls[0]
    assert "Финал Super Mixer проходит" in user
    assert "Лишний большой раздел" not in user
    assert "## [1]" in user, "фрагменты нумеруются — по номерам модель и ссылается"
    # Найденное живёт в изменяемой части: системный промпт — кэшируемый префикс,
    # и меняться от вопроса к вопросу он не имеет права (docs/AI.md §6.2).
    assert "Финал Super Mixer проходит" not in system


def test_system_prompt_stays_byte_stable_between_tickets(client):
    """Кэш провайдера держится на неизменном префиксе. Один изменившийся байт —
    и вход перестаёт считаться по цене кэша."""
    use_recording_adapter(client)
    scripts = client.app.state.scripts
    scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    scripts.create("Выплаты", "Выплаты проверяет менеджер вручную.", kind="regulation")

    provider = CapturingProvider()
    client.app.state.settings.set(modes.SETTING_MODE, modes.DRAFT)
    worker = AiWorker(
        provider, client.app.state.service.tickets,
        settings_repo=client.app.state.settings, scripts=scripts,
        knowledge=client.app.state.knowledge, service=client.app.state.service,
    )

    first = seed_ticket(client, text="когда финал super mixer")
    worker.schedule(first.id, "когда финал super mixer")
    worker._queue.join()
    second = seed_ticket(client, text="кто проверяет выплаты", user_id="99", msg_id="99")
    worker.schedule(second.id, "кто проверяет выплаты")
    worker._queue.join()

    assert provider.calls[0][0] == provider.calls[1][0]
    assert provider.calls[0][1] != provider.calls[1][1], "вопросы разные — user-часть обязана отличаться"


def test_autoanswer_requires_returned_source_ids_from_retrieval(client):
    ticket = seed_ticket(client, text="когда финал super mixer")
    adapter = use_recording_adapter(client)
    scripts = client.app.state.scripts
    scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")

    provider = CapturingProvider({"action": "answer", "topic": "gameplay", "reply": "Финал в пятницу.",
                                  "confidence": 0.95, "source_ids": []})
    client.app.state.settings.set(modes.SETTING_MODE, modes.AUTO)
    client.app.state.settings.set(modes.SETTING_AUTO_TOPICS, ["gameplay"])
    worker = AiWorker(
        provider,
        client.app.state.service.tickets,
        settings_repo=client.app.state.settings,
        scripts=scripts,
        knowledge=client.app.state.knowledge,
        service=client.app.state.service,
    )

    worker.schedule(ticket.id, "когда финал super mixer")
    worker._queue.join()

    assert "Финал в пятницу." not in [text for _, text in adapter.sent]
    assert any("принят в работу" in text for _, text in adapter.sent)
    assert client.app.state.service.tickets.get_by_id(ticket.id).ai_state == "escalated"


def test_human_only_source_never_reaches_the_model(client):
    """Запрет на автоответ — это фильтр ретривала, а не просьба к модели.

    Раньше такой фрагмент уезжал в промпт с пометкой «Доступность: human_only», и
    удержать модель от пересказа могла только её добрая воля: процитировать она
    имела право соседний разрешённый абзац.
    """
    ticket = seed_ticket(client, text="когда финал super mixer")
    adapter = use_recording_adapter(client)
    scripts = client.app.state.scripts
    scripts.create(
        "Финал", "Финал Super Mixer проходит в пятницу вечером.",
        kind="regulation", safety="human_only",
    )

    provider = CapturingProvider()
    client.app.state.settings.set(modes.SETTING_MODE, modes.AUTO)
    client.app.state.settings.set(modes.SETTING_AUTO_TOPICS, ["gameplay"])
    worker = AiWorker(
        provider,
        client.app.state.service.tickets,
        settings_repo=client.app.state.settings,
        scripts=scripts,
        knowledge=client.app.state.knowledge,
        service=client.app.state.service,
    )

    worker.schedule(ticket.id, "когда финал super mixer")
    worker._queue.join()

    assert provider.calls == [], "цитировать нечего — вызов модели не нужен и не оплачивается"
    assert "Финал в пятницу." not in [text for _, text in adapter.sent]
    assert any("принят в работу" in text for _, text in adapter.sent)
    assert client.app.state.service.tickets.get_by_id(ticket.id).ai_state == "escalated"


def test_human_only_source_is_still_offered_to_the_manager(client):
    """В режиме черновика запрет не действует: черновик читает человек, и
    правило «только для человека» — ровно то, что ему нужно увидеть."""
    ticket = seed_ticket(client, text="когда финал super mixer")
    scripts = client.app.state.scripts
    scripts.create(
        "Финал", "Финал Super Mixer проходит в пятницу вечером.",
        kind="regulation", safety="human_only",
    )

    provider = CapturingProvider()
    client.app.state.settings.set(modes.SETTING_MODE, modes.DRAFT)
    worker = AiWorker(
        provider,
        client.app.state.service.tickets,
        settings_repo=client.app.state.settings,
        scripts=scripts,
        knowledge=client.app.state.knowledge,
        service=client.app.state.service,
    )

    worker.schedule(ticket.id, "когда финал super mixer")
    worker._queue.join()

    assert provider.calls, "черновик должен строиться"
    assert "Финал Super Mixer проходит" in provider.calls[0][1]


def test_retrieval_log_records_prompt_and_model_sources(client):
    ticket = seed_ticket(client, text="когда финал super mixer")
    use_recording_adapter(client)
    scripts = client.app.state.scripts
    source = scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    source_id = f"regulation:{source['id']}:0"

    provider = CapturingProvider({"action": "answer", "topic": "gameplay", "reply": "Финал в пятницу.",
                                  "confidence": 0.95, "source_ids": [source_id]})
    client.app.state.settings.set(modes.SETTING_MODE, modes.AUTO)
    client.app.state.settings.set(modes.SETTING_AUTO_TOPICS, ["gameplay"])
    worker = AiWorker(
        provider,
        client.app.state.service.tickets,
        settings_repo=client.app.state.settings,
        scripts=scripts,
        knowledge=client.app.state.knowledge,
        service=client.app.state.service,
    )

    worker.schedule(ticket.id, "когда финал super mixer")
    worker._queue.join()

    with client.app.state.db.connect() as conn:
        row = conn.execute("SELECT * FROM knowledge_retrieval_logs WHERE ticket_id = ?", (ticket.id,)).fetchone()
    assert row is not None
    assert source_id in row["prompt_chunk_ids_json"]
    assert source_id in row["returned_source_ids_json"]
    assert row["blocked_reason"] is None
    assert row["tournament"] == "super_mixer"
    assert row["draft_topic"] == "gameplay"
    assert row["confidence"] == 0.95
    assert row["final_outcome"] == "answered"
    assert row["retrieval_count"] >= 1
    assert row["top_score"] is not None

    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    logs = client.get("/api/scripts/knowledge/logs?tournament=super_mixer").json()["logs"]
    assert logs[0]["ticket_id"] == ticket.id
    assert logs[0]["final_outcome"] == "answered"
    assert logs[0]["prompt_chunk_ids"] == [source_id]
    assert logs[0]["returned_source_ids"] == [source_id]
    assert logs[0]["retrieved"][0]["chunk_id"] == source_id


def test_bot_instructions_never_compete_with_facts_in_retrieval(client):
    """Инструкции для бота — не факты, и в поисковом индексе им не место.

    Замер до разделения: на вопрос «где мои деньги» в выдачу попадал документ
    «Что можно отвечать автоматически» — из него нельзя составить ответ игроку,
    но место в top-k он занимал.
    """
    ticket = seed_ticket(client, text="когда финал super mixer")
    use_recording_adapter(client)
    scripts = client.app.state.scripts
    scripts.create("Финал", "Финал Super Mixer проходит в пятницу вечером.", kind="regulation")
    scripts.create(
        "Что можно отвечать автоматически",
        "Никогда не называй суммы. Про деньги всегда зови человека.",
        kind="policy",
    )

    provider = CapturingProvider()
    client.app.state.settings.set(modes.SETTING_MODE, modes.DRAFT)
    worker = AiWorker(
        provider, client.app.state.service.tickets,
        settings_repo=client.app.state.settings, scripts=scripts,
        knowledge=client.app.state.knowledge, service=client.app.state.service,
    )
    worker.schedule(ticket.id, "когда финал super mixer")
    worker._queue.join()

    system, user = provider.calls[0]
    assert "Никогда не называй суммы" in system, "инструкция обязана доходить до модели всегда"
    assert "Никогда не называй суммы" not in user, "но не через поиск — она не факт"
    assert client.app.state.knowledge.search("называй суммы деньги", limit=5) == []


def test_document_pulls_in_the_ready_answer_it_names(client):
    """Порядок шагов поиском не берётся: «создай кошелёк» не похоже на разговор
    про рейтинг, и скрипт первого шага в выдачу не попадал. Но документ про
    порядок прямо называет его заголовок — этого достаточно, чтобы дотянуть.
    """
    scripts = client.app.state.scripts
    scripts.create(
        "Порядок шагов",
        "Регистрация идёт по порядку. Первым делом отправь готовый ответ "
        "«Шаг 1 из 3. Создай кошелёк», и только потом остальные.",
        kind="regulation",
    )
    scripts.create("Шаг 1 из 3. Создай кошелёк",
                   "Скачай приложение Tb+ или PayCash и заведи кошелёк.", kind="script")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    context = retrieve_knowledge(repo, scripts, "порядок регистрации")

    titles = [chunk["title"] for chunk in context.chunks]
    assert "Порядок шагов" in titles
    assert "Шаг 1 из 3. Создай кошелёк" in titles, "названный готовый ответ должен дотянуться"
    assert "Tb+" in context.text, "и его текст обязан попасть в промпт"


def test_referenced_script_still_obeys_the_safety_filter(client):
    """Сослаться можно на что угодно, а показывать игроку — только разрешённое."""
    scripts = client.app.state.scripts
    scripts.create(
        "Порядок шагов", "Отправь готовый ответ «Только для менеджера».", kind="regulation",
    )
    scripts.create("Только для менеджера", "Внутренняя заготовка.", kind="script", safety="human_only")
    repo = KnowledgeRepository(client.app.state.db)
    repo.rebuild_from_scripts(scripts)

    context = retrieve_knowledge(repo, scripts, "порядок регистрации", safety=("auto",))

    assert "Только для менеджера" not in [chunk["title"] for chunk in context.chunks]


def test_scripts_api_rebuilds_knowledge_index(client):
    login(client, SUPERUSER, SUPERUSER_PASSWORD)
    res = client.post(
        "/api/scripts",
        json={
            "kind": "regulation", "title": "Discord", "content": "В Discord отвечаем только в треде.",
            "tournament": "super_mixer", "source": "discord", "topic": "gameplay", "safety": "draft",
        },
    )
    assert res.status_code == 201
    assert res.json()["source"] == "discord"
    assert res.json()["safety"] == "draft"

    rows = client.app.state.knowledge.search("где отвечаем discord", limit=1)

    assert rows and rows[0]["title"] == "Discord"
    assert rows[0]["source"] == "discord"
    assert rows[0]["safety"] == "draft"
