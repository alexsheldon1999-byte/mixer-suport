from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.services.ai.knowledge import build_knowledge
from app.services.ai.russian import content_terms

# Сколько последних реплик пользователя идёт в поисковый запрос. Уточнение
# «а если опоздал?» само по себе не ищется ничем — смысл в предыдущей реплике.
QUERY_TURNS = 2


@dataclass(frozen=True, slots=True)
class RetrievalContext:
    text: str
    chunks: tuple[dict, ...] = ()

    @property
    def chunk_ids(self) -> tuple[str, ...]:
        return tuple(str(chunk["chunk_id"]) for chunk in self.chunks if chunk.get("chunk_id"))

    def resolve(self, source_ids: Sequence[str] | None) -> tuple[list[str], list[str]]:
        """Разобрать ссылки модели в (известные chunk_id, нераспознанные).

        В промпте фрагменты пронумерованы `[1]`, `[2]` — мелкие модели попадают
        в короткое число куда надёжнее, чем в `regulation:12:0`. Полный id тоже
        принимаем: так отвечали раньше, и ломать это незачем.
        """
        known = self.chunk_ids
        resolved: list[str] = []
        unknown: list[str] = []
        for raw in source_ids or ():
            value = str(raw).strip().strip("[]")
            if value.isdigit() and 1 <= int(value) <= len(known):
                resolved.append(known[int(value) - 1])
            elif value in known:
                resolved.append(value)
            else:
                unknown.append(value)
        return resolved, unknown


def retrieve_knowledge(knowledge_repo, scripts_repo, question: str, *, embedding_provider=None,
                       limit: int = 8, tournament: str | None = None, source: str | None = None,
                       topic: str | None = None, safety: Sequence[str] | None = None) -> RetrievalContext:
    """Компактный контекст из базы знаний, помеченный источниками.

    Старый сборщик «всё одним куском» остаётся только на случай, когда индекса
    ещё нет. Как только чанки построены, пустая выдача обязана оставаться
    пустой: полная база знаний подмешала бы правила чужого турнира.

    `safety` задаёт, какие фрагменты вообще имеют право попасть в промпт. Это
    граница в коде, а не просьба к модели: в автоответе она видит только то,
    что разрешено произносить без человека.
    """
    if knowledge_repo is None or scripts_repo is None:
        return RetrievalContext(build_knowledge(scripts_repo) if scripts_repo is not None else "")

    # Векторы достраиваются здесь же, но только когда индекс собирается заново:
    # раньше проверка «чего не хватает» шла полным сканом на каждый вопрос.
    knowledge_repo.ensure_built(scripts_repo, embedding_provider)
    chunks = knowledge_repo.hybrid_search(
        question, embedding_provider, limit=limit, tournament=tournament, source=source,
        topic=topic, safety=safety,
    )
    if not chunks:
        return RetrievalContext("")

    chunks = _with_referenced_scripts(
        knowledge_repo, chunks, tournament=tournament, source=source, safety=safety
    )

    scope = f"Контур обращения: {tournament or 'all'}; источник: {source or 'any'}; тема: {topic or 'unknown'}."
    parts = ["# Найденные фрагменты регламента", scope]
    for number, chunk in enumerate(chunks, start=1):
        kind = "Регламент" if chunk["source_kind"] == "regulation" else "Готовый ответ"
        parts.append(f"## [{number}] {kind}: {chunk['title']}\n{chunk['content']}")
    return RetrievalContext("\n\n".join(parts), tuple(chunks))


# Присланный код — это не вопрос, а намерение. Искать по нему нечего: «MIXER24»
# не совпадает ни с одним словом регламента и даёт пустую выдачу, из-за чего бот
# отвечал «чем могу помочь» вместо инструкции по регистрации.
_BARE_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,31}")
CODE_INTENT = "промокод код приглашения регистрация бесплатный вход"


def looks_like_bare_code(text: str | None) -> bool:
    """Сообщение целиком состоит из одного кода.

    Требуем цифру или верхний регистр: иначе под правило попадёт любое
    односложное английское слово вроде «hello».
    """
    value = (text or "").strip()
    if not _BARE_CODE.fullmatch(value):
        return False
    return any(char.isdigit() for char in value) or value.isupper()


# Сколько готовых ответов дотягивать по ссылкам. Двух хватает на «следующий шаг
# и запасной», а больше начнёт вытеснять найденное поиском.
MAX_REFERENCED_SCRIPTS = 2


def _with_referenced_scripts(knowledge_repo, chunks: list[dict], *, tournament: str | None,
                             source: str | None, safety: Sequence[str] | None) -> list[dict]:
    """Дотянуть готовые ответы, названные в найденных документах.

    Поиск по похожести не находит то, что связано не смыслом, а порядком.
    Живой случай: игрок согласился начать регистрацию, нашёлся документ «три
    шага по порядку», где прямо написано «Готовый ответ — Шаг 1 из 3», а самого
    скрипта в выдаче не было: «создай кошелёк» не похоже на разговор про MMR.
    Модель пересказала описание вместо того, чтобы отправить утверждённый текст.

    Ссылка — это обычное упоминание заголовка в тексте. Так супервайзер связывает
    документы между собой, не заводя отдельного механизма.
    """
    present = {chunk.get("title") for chunk in chunks}
    haystack = "\n".join(chunk.get("content") or "" for chunk in chunks)
    extra: list[dict] = []
    for title in knowledge_repo.script_titles():
        if title in present or title not in haystack:
            continue
        found = knowledge_repo.chunks_by_title(
            title, tournament=tournament, source=source, safety=safety
        )
        for chunk in found:
            # Дотянутые ставим в хвост: они не выиграли поиск, а приглашены.
            extra.append({**chunk, "score": 0.0, "fts_score": 0.0, "vector_score": 0.0,
                          "referenced": True})
        if found:
            present.add(title)
        if len({c["title"] for c in extra}) >= MAX_REFERENCED_SCRIPTS:
            break
    return chunks + extra


def retrieval_query(dialogue: Sequence[tuple[str, str]], fallback: str) -> str:
    """Поисковый запрос из хвоста переписки, а не из одного сообщения."""
    turns: list[str] = []
    for who, text in dialogue:
        # Повтор подряд — это нетерпение, а не новая мысль. Две копии одной
        # реплики занимали всё окно запроса, и хвост диалога пропадал.
        if who == "user" and text and text != (turns[-1] if turns else None):
            turns.append(text)
    query = " ".join(turns[-QUERY_TURNS:]) if turns else fallback
    last = turns[-1] if turns else fallback

    if looks_like_bare_code(last):
        # ponytail: словарь намерения один и жёстко задан. Потолок — другие виды
        # «сообщений без вопроса» (ник, ссылка на профиль). Апгрейд — таблица
        # «шаблон → намерение» рядом с правилами эскалации.
        return f"{query} {CODE_INTENT}"

    if not content_terms(last):
        # «Хорошо, что мне делать?» — ни одного слова, по которому можно искать.
        # Смотрим именно на текущую реплику, а не на всё окно: код из прошлого
        # сообщения формально «слово», но искать следующий шаг по нему нельзя.
        #
        # Тему держит последняя реплика поддержки: это она только что сказала,
        # про что идёт разговор («регистрация состоит из трёх шагов»).
        support = next((text for who, text in reversed(list(dialogue)) if who != "user" and text), "")
        if support:
            return f"{support} {query}".strip()
    return query
