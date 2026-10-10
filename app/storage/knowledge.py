from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.services.ai.russian import fts_query as _fts_query
from app.services.ai.russian import stem_text
from app.services.richtext import html_to_plain
from app.storage.db import Database, utc_now_iso

# Меньше документа: при 1800 символах регламент почти не резался (42 документа
# давали 42 чанка), и в промпт уезжал целый раздел ради одного абзаца, а вектор
# документа получался «средним по больнице».
MAX_CHUNK_CHARS = 700
MIN_CHUNK_CHARS = 200

# Версия формата индекса. Меняется, когда меняется способ подготовки текста для
# поиска (нормализация, размер чанка): по несовпадению индекс пересобирается сам.
INDEX_VERSION = "2"
_INDEX_VERSION_KEY = "index_version"

# Reciprocal rank fusion. k маленькое намеренно: классическое k=60 рассчитано на
# выдачу в тысячи документов, а у нас их десятки — при нём разница между первым
# и десятым местом стирается в шум.
_RRF_K = 10

# Сколько чанков одного документа пускать в выдачу. Два — компромисс: правило
# нередко разнесено по соседним абзацам, но три и больше уже вытесняют другие
# документы (замер: см. _cap_per_document).
MAX_CHUNKS_PER_DOCUMENT = 2

# Кэш векторов запросов: ключ включает провайдера и модель, так что смена модели
# его не отравляет.
_QUERY_VECTORS: dict[tuple[str, str, str], list[float]] = {}
_QUERY_CACHE_SIZE = 512

# Бонусы за совпадение метаданных — в единицах шкалы RRF, где одна позиция в
# выдаче стоит примерно 0.007. Тема весит больше остальных: она единственная,
# кто не фильтрует, и вся её сила — в ранжировании.
#
# Вес темы подобран прогоном `scripts/seed_rag_eval_cases.py --run`: плато
# 0.010–0.015 даёт 130/131 и top-1 111, при 0.020 и выше тема перевешивает
# лексику и уносит с собой два-три кейса. Менять — тем же прогоном.
BONUS_TOURNAMENT = 0.010
BONUS_SOURCE = 0.004
BONUS_TOPIC = 0.015


@dataclass(frozen=True, slots=True)
class KnowledgeChunk:
    chunk_id: str
    source_id: int
    source_kind: str
    chunk_index: int
    title: str
    content: str
    position: int = 0
    updated_at_utc: str | None = None
    tournament: str = "all"
    source: str = "any"
    topic: str = "unknown"
    safety: str = "auto"

    @property
    def content_hash(self) -> str:
        # Версия формата входит в хэш: сменился способ подготовки текста —
        # значит и старые эмбеддинги посчитаны не от того, что мы шлём теперь.
        return _content_hash(
            INDEX_VERSION, self.title, self.content, self.source_kind,
            self.tournament, self.source, self.topic, self.safety,
        )


class KnowledgeRepository:
    """Persistent retrieval index for the support knowledge base.

    Source documents are still edited through `scripts`. This repository stores
    deterministic chunks and an FTS index so the AI prompt can receive only the
    relevant rules instead of the entire regulation.
    """

    def __init__(self, db: Database) -> None:
        self.db = db

    def rebuild_from_scripts(self, scripts_repo, embedding_provider=None) -> int:
        rows = scripts_repo.list()
        chunks: list[KnowledgeChunk] = []
        for row in rows:
            if row["kind"] not in ("regulation", "script"):
                continue
            chunks.extend(chunk_script(row))

        with self.db.connect() as conn:
            existing = {
                row["chunk_id"]: row["content_hash"]
                for row in conn.execute("SELECT chunk_id, content_hash FROM knowledge_chunks").fetchall()
            }
            next_ids = {chunk.chunk_id for chunk in chunks}
            stale_ids = [chunk_id for chunk_id in existing if chunk_id not in next_ids]
            if stale_ids:
                placeholders = ",".join("?" * len(stale_ids))
                conn.execute(f"DELETE FROM knowledge_chunks_fts WHERE chunk_id IN ({placeholders})", stale_ids)
                conn.execute(f"DELETE FROM knowledge_chunks WHERE chunk_id IN ({placeholders})", stale_ids)
            for chunk in chunks:
                changed = existing.get(chunk.chunk_id) != chunk.content_hash
                if changed:
                    conn.execute("DELETE FROM knowledge_chunks_fts WHERE chunk_id = ?", (chunk.chunk_id,))
                conn.execute(
                    """
                    INSERT INTO knowledge_chunks
                        (chunk_id, source_id, source_kind, chunk_index, title, content, position, updated_at_utc,
                         tournament, source, topic, safety, content_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(chunk_id) DO UPDATE SET
                        source_id = excluded.source_id,
                        source_kind = excluded.source_kind,
                        chunk_index = excluded.chunk_index,
                        title = excluded.title,
                        content = excluded.content,
                        position = excluded.position,
                        updated_at_utc = excluded.updated_at_utc,
                        tournament = excluded.tournament,
                        source = excluded.source,
                        topic = excluded.topic,
                        safety = excluded.safety,
                        content_hash = excluded.content_hash
                    """,
                    (
                        chunk.chunk_id, chunk.source_id, chunk.source_kind, chunk.chunk_index,
                        chunk.title, chunk.content, chunk.position, chunk.updated_at_utc,
                        chunk.tournament, chunk.source, chunk.topic, chunk.safety, chunk.content_hash,
                    ),
                )
                if changed:
                    # В FTS уходит нормализованный текст, а не исходный: русские
                    # окончания иначе не находятся. Показываем всегда оригинал
                    # из knowledge_chunks — индекс для отображения не читается.
                    conn.execute(
                        """
                        INSERT INTO knowledge_chunks_fts (chunk_id, title, content, source_kind)
                        VALUES (?, ?, ?, ?)
                        """,
                        (chunk.chunk_id, stem_text(chunk.title), stem_text(chunk.content), chunk.source_kind),
                    )
            conn.execute(
                "INSERT INTO knowledge_index_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_INDEX_VERSION_KEY, INDEX_VERSION),
            )
        if embedding_provider is not None:
            self.embed_missing(embedding_provider)
        return len(chunks)

    def ensure_built(self, scripts_repo, embedding_provider=None) -> None:
        """Собрать индекс, если его нет или он собран в старом формате.

        Пересборка по версии — то, что переживает деплой: код приезжает с новым
        способом нормализации, а чанки в базе остаются от прежнего, и молча
        перестают находиться.
        """
        with self.db.connect() as conn:
            count = int(conn.execute("SELECT COUNT(*) AS n FROM knowledge_chunks").fetchone()["n"])
            row = conn.execute(
                "SELECT value FROM knowledge_index_meta WHERE key = ?", (_INDEX_VERSION_KEY,)
            ).fetchone()
            version = row["value"] if row else None
        if version != INDEX_VERSION:
            with self.db.connect() as conn:
                # Полная пересборка: чанки режутся иначе, старые id больше не
                # соответствуют содержимому. Эмбеддинги уедут по каскаду — они
                # посчитаны от прежнего текста и всё равно непригодны.
                conn.execute("DELETE FROM knowledge_chunks_fts")
                conn.execute("DELETE FROM knowledge_chunks")
                conn.execute(
                    "INSERT INTO knowledge_index_meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (_INDEX_VERSION_KEY, INDEX_VERSION),
                )
            count = 0
        if count == 0 and scripts_repo.list():
            self.rebuild_from_scripts(scripts_repo, embedding_provider)

    def search(
        self, query: str, *, limit: int = 8, tournament: str | None = None,
        source: str | None = None, topic: str | None = None,
        safety: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        clean = _fts_query(query)
        if not clean:
            return []
        filters, params = _metadata_filters(
            tournament=tournament, source=source, topic=topic, safety=safety
        )
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.chunk_id, c.source_id, c.source_kind, c.chunk_index, c.title, c.content,
                       c.tournament, c.source, c.topic, c.safety,
                       bm25(knowledge_chunks_fts) AS score
                FROM knowledge_chunks_fts
                JOIN knowledge_chunks c ON c.chunk_id = knowledge_chunks_fts.chunk_id
                WHERE knowledge_chunks_fts MATCH ? {filters}
                ORDER BY score, c.position, c.chunk_index
                LIMIT ?
                """,
                (clean, *params, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def embed_missing(self, provider, *, batch_size: int = 16) -> int:
        rows = self._chunks_missing_embeddings(provider)
        done = 0
        for start in range(0, len(rows), batch_size):
            batch = rows[start:start + batch_size]
            vectors = provider.embed([_embedding_text(row, provider) for row in batch])
            self._store_embeddings(provider, batch, vectors)
            done += len(vectors)
        return done

    def vector_search(
        self, query: str, provider, *, limit: int = 8, tournament: str | None = None,
        source: str | None = None, topic: str | None = None,
        safety: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        query_vector = _embed_query(provider, query)
        if query_vector is None:
            return []
        filters, params = _metadata_filters(
            tournament=tournament, source=source, topic=topic, safety=safety
        )
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.chunk_id, c.source_id, c.source_kind, c.chunk_index, c.title, c.content,
                       c.tournament, c.source, c.topic, c.safety, e.embedding
                FROM knowledge_embeddings e
                JOIN knowledge_chunks c ON c.chunk_id = e.chunk_id
                WHERE e.provider = ? AND e.model = ? AND e.content_hash = c.content_hash
                  AND e.dimension = ?
                {filters}
                """,
                # Размерность в условии не для скорости, а ради честности: после
                # смены AI_EMBEDDING_DIMENSIONS старые векторы несопоставимы с
                # новым запросом, и косинус по ним молча вернул бы ноль. Лучше
                # не найти ничего и откатиться на лексику, чем тихо врать.
                (provider.provider, provider.model, len(query_vector), *params),
            ).fetchall()
        floor = float(getattr(provider, "min_similarity", 0.0) or 0.0)
        scored = []
        for row in rows:
            vector = json.loads(row["embedding"])
            score = _cosine(query_vector, vector)
            if score < floor:
                continue  # «похоже на всё» — это то же самое, что «не нашлось»
            scored.append(({key: row[key] for key in row.keys() if key != "embedding"}, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return [{**row, "vector_score": score} for row, score in scored[:limit]]

    def hybrid_search(
        self, query: str, provider=None, *, limit: int = 8, pool: int = 30,
        tournament: str | None = None, source: str | None = None, topic: str | None = None,
        safety: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Лексика и векторы, слитые по рангам (RRF).

        Складывать bm25 с косинусом напрямую нельзя: это несопоставимые шкалы, и
        косинус (обычно 0.7–0.9) забивал лексику со второй позиции. Ранг —
        единственное, что у двух поисков общего.
        """
        scope = dict(tournament=tournament, source=source, topic=topic, safety=safety)
        by_id: dict[str, dict[str, Any]] = {}
        for rank, row in enumerate(self.search(query, limit=pool, **scope)):
            by_id[row["chunk_id"]] = {
                **row, "fts_rank": rank + 1, "fts_score": _rrf(rank), "vector_score": 0.0,
            }
        if provider is not None:
            for rank, row in enumerate(self.vector_search(query, provider, limit=pool, **scope)):
                current = by_id.get(row["chunk_id"], {**row, "fts_score": 0.0})
                current["vector_score"] = float(row["vector_score"])
                current["vector_rank"] = rank + 1
                by_id[row["chunk_id"]] = current

        rows = list(by_id.values())
        for row in rows:
            row["score"] = row.get("fts_score", 0.0) + _rrf_rank(row.get("vector_rank"))
            row["score"] += _metadata_score_adjustment(
                query, row, tournament=tournament, source=source, topic=topic,
                lexical_only=provider is None,
            )
        rows.sort(key=lambda row: row["score"], reverse=True)
        return _cap_per_document(rows, limit)

    def script_titles(self) -> list[str]:
        """Заголовки готовых ответов — по ним документы на них ссылаются."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT title FROM knowledge_chunks WHERE source_kind = 'script'"
            ).fetchall()
            return [row["title"] for row in rows]

    def chunks_by_title(
        self, title: str, *, tournament: str | None = None, source: str | None = None,
        safety: Sequence[str] | None = None, limit: int = 2,
    ) -> list[dict[str, Any]]:
        """Чанки одного готового ответа, с теми же ограничениями видимости.

        Область видимости проверяется заново, а не наследуется от документа,
        который сослался: сослаться можно на что угодно, а показывать игроку —
        только разрешённое в его контуре и канале.
        """
        filters, params = _metadata_filters(tournament=tournament, source=source, safety=safety)
        with self.db.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT c.chunk_id, c.source_id, c.source_kind, c.chunk_index, c.title, c.content,
                       c.tournament, c.source, c.topic, c.safety
                FROM knowledge_chunks c
                WHERE c.title = ? AND c.source_kind = 'script' {filters}
                ORDER BY c.chunk_index
                LIMIT ?
                """,
                (title, *params, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def log_retrieval(
        self,
        *,
        ticket_id: int,
        message_id: int | None,
        query: str,
        mode: str,
        retrieved: list[dict[str, Any]],
        prompt_chunk_ids: list[str],
        returned_source_ids: list[str] | tuple[str, ...] | None = None,
        action: str | None = None,
        blocked_reason: str | None = None,
        tournament: str | None = None,
        source: str | None = None,
        ticket_topic: str | None = None,
        draft_topic: str | None = None,
        confidence: float | None = None,
        reason: str | None = None,
        final_outcome: str | None = None,
        model: str | None = None,
    ) -> int:
        top = max(retrieved, key=lambda row: float(row.get("score") or 0), default={})
        compact = [
            {
                "chunk_id": row.get("chunk_id"),
                "score": row.get("score"),
                "fts_score": row.get("fts_score"),
                "vector_score": row.get("vector_score"),
                "source_kind": row.get("source_kind"),
                "title": row.get("title"),
            }
            for row in retrieved
        ]
        with self.db.connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO knowledge_retrieval_logs
                    (at_utc, ticket_id, message_id, query, mode, retrieved_json, prompt_chunk_ids_json,
                     returned_source_ids_json, action, blocked_reason, tournament, source, ticket_topic,
                     draft_topic, confidence, reason, final_outcome, retrieval_count, top_score,
                     top_fts_score, top_vector_score, model)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utc_now_iso(), ticket_id, message_id, query, mode,
                    json.dumps(compact, ensure_ascii=False),
                    json.dumps(prompt_chunk_ids, ensure_ascii=False),
                    json.dumps(list(returned_source_ids or []), ensure_ascii=False),
                    action, blocked_reason, tournament, source, ticket_topic, draft_topic,
                    confidence, reason, final_outcome, len(retrieved),
                    top.get("score"), top.get("fts_score"), top.get("vector_score"), model,
                ),
            )
            return int(cursor.lastrowid)

    def _chunks_missing_embeddings(self, provider) -> list[dict[str, Any]]:
        dimensions = int(getattr(provider, "dimensions", 0) or 0)
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT c.chunk_id, c.title, c.content, c.source_kind, c.content_hash
                FROM knowledge_chunks c
                LEFT JOIN knowledge_embeddings e
                  ON e.chunk_id = c.chunk_id AND e.provider = ? AND e.model = ?
                 AND e.content_hash = c.content_hash
                 AND (? = 0 OR e.dimension = ?)
                WHERE e.chunk_id IS NULL
                ORDER BY c.position, c.chunk_index
                """,
                # Вектор нужной длины, но посчитанный под другую размерность, —
                # это отсутствующий вектор: его надо пересчитать, а не оставить.
                (provider.provider, provider.model, dimensions, dimensions),
            ).fetchall()
            return [dict(row) for row in rows]

    def _store_embeddings(self, provider, rows: list[dict[str, Any]], vectors: list[list[float]]) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            for row, vector in zip(rows, vectors):
                conn.execute(
                    """
                    INSERT INTO knowledge_embeddings
                        (chunk_id, provider, model, dimension, content_hash, embedding, created_at_utc)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(chunk_id, provider, model) DO UPDATE SET
                        dimension = excluded.dimension,
                        content_hash = excluded.content_hash,
                        embedding = excluded.embedding,
                        created_at_utc = excluded.created_at_utc
                    """,
                    (
                        row["chunk_id"], provider.provider, provider.model, len(vector),
                        row["content_hash"], json.dumps(vector, separators=(",", ":")), now,
                    ),
                )


def chunk_script(row: dict[str, Any]) -> list[KnowledgeChunk]:
    text = html_to_plain(row["content"]).strip()
    if not text:
        return []
    title = str(row["title"]).strip()
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text]

    blocks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(paragraph) > MAX_CHUNK_CHARS:
            if current:
                blocks.append(current)
                current = ""
            blocks.extend(_split_long(paragraph))
            continue
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if current and len(candidate) > MAX_CHUNK_CHARS and len(current) >= MIN_CHUNK_CHARS:
            blocks.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        blocks.append(current)
    blocks = _merge_orphans(blocks)

    source_id = int(row["id"])
    kind = str(row["kind"])
    return [
        KnowledgeChunk(
            chunk_id=f"{kind}:{source_id}:{index}",
            source_id=source_id,
            source_kind=kind,
            chunk_index=index,
            title=title,
            content=content,
            position=int(row.get("position") or 0),
            updated_at_utc=row.get("updated_at_utc"),
            tournament=str(row.get("tournament") or "all"),
            source=str(row.get("source") or "any"),
            topic=str(row.get("topic") or "unknown"),
            safety=str(row.get("safety") or "auto"),
        )
        for index, content in enumerate(blocks)
    ]


def _merge_orphans(blocks: list[str]) -> list[str]:
    """Приклеить огрызки к предыдущему блоку.

    Хвост абзаца в пару символов — самостоятельным фрагментом бесполезен: в
    выдаче он ничего не объясняет, а место в top-k занимает. Единственный блок
    документа не трогаем, даже если он короткий: короткий скрипт — это нормально.
    """
    merged: list[str] = []
    for block in blocks:
        if merged and len(block) < MIN_CHUNK_CHARS and len(merged[-1]) + len(block) <= MAX_CHUNK_CHARS * 2:
            merged[-1] = f"{merged[-1]}\n\n{block}"
        else:
            merged.append(block)
    return merged


def _split_long(text: str) -> list[str]:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    blocks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > MAX_CHUNK_CHARS:
            if current:
                blocks.append(current)
                current = ""
            blocks.extend(sentence[i:i + MAX_CHUNK_CHARS] for i in range(0, len(sentence), MAX_CHUNK_CHARS))
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if current and len(candidate) > MAX_CHUNK_CHARS:
            blocks.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        blocks.append(current)
    return blocks


def _cap_per_document(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Не давать одному документу занять всю выдачу.

    Соседние абзацы одного текста похожи на запрос примерно одинаково, поэтому
    без ограничения они выстраиваются подряд и вытесняют другие документы.
    Живой случай: на вопрос «что мне делать дальше» три слота из восьми заняла
    одна статья про бесплатный вход, и в контекст не попали ни порядок шагов,
    ни сам «Шаг 1» — модель придумала шаг сама.

    Отсечённые чанки не выбрасываются: если после ограничения набралось меньше
    нужного, добираем ими же. Ослабить разнообразие лучше, чем вернуть пустоту.
    """
    picked: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    seen: dict[Any, int] = {}
    for row in rows:
        source_id = row.get("source_id")
        if seen.get(source_id, 0) >= MAX_CHUNKS_PER_DOCUMENT:
            overflow.append(row)
            continue
        seen[source_id] = seen.get(source_id, 0) + 1
        picked.append(row)
        if len(picked) >= limit:
            return picked
    return (picked + overflow)[:limit]


def _rrf(rank_index: int) -> float:
    """Вклад позиции в reciprocal rank fusion; rank_index — от нуля."""
    return 1.0 / (_RRF_K + rank_index + 1)


def _rrf_rank(rank: int | None) -> float:
    return 0.0 if not rank else 1.0 / (_RRF_K + rank)


def _embed_query(provider, query: str) -> list[float] | None:
    """Вектор запроса с кэшом: один и тот же вопрос переспрашивают и уточняющие
    сообщения, и прогон eval — платить за него дважды незачем."""
    # Размерность в ключе обязательна: та же модель с обрезкой до 1024 отдаёт
    # другой вектор, и без неё кэш вернул бы ответ от прежней настройки.
    key = (
        provider.provider,
        f"{provider.model}@{getattr(provider, 'dimensions', 0) or 0}",
        _query_prefix(provider) + query,
    )
    cached = _QUERY_VECTORS.get(key)
    if cached is not None:
        return cached
    vectors = provider.embed([_query_prefix(provider) + query])
    if not vectors:
        return None
    if len(_QUERY_VECTORS) >= _QUERY_CACHE_SIZE:
        _QUERY_VECTORS.clear()  # ponytail: примитивное вытеснение, ключей мало
    _QUERY_VECTORS[key] = vectors[0]
    return vectors[0]


def _query_prefix(provider) -> str:
    """E5/BGE-подобные модели требуют разных префиксов для запроса и документа;
    у OpenAI их нет. Пусто — значит модель симметричная."""
    return getattr(provider, "query_prefix", "") or ""


def _metadata_filters(
    *, tournament: str | None = None, source: str | None = None, topic: str | None = None,
    safety: Sequence[str] | None = None,
) -> tuple[str, list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    if tournament and tournament != "all":
        clauses.append("AND c.tournament IN ('all', ?)")
        params.append(tournament)
    if source and source != "any":
        clauses.append("AND c.source IN ('any', ?)")
        params.append(source)
    # Тема сознательно НЕ фильтрует, а только повышает вес в ранжировании
    # (_metadata_score_adjustment). Контур и канал — граница: чужие правила
    # показывать нельзя. Тема — догадка классификатора по первому сообщению, и
    # жёстким фильтром она вычёркивала верный документ с другим тегом: «как
    # принять участие» классифицируется как authorization, а отвечает на него
    # регламент, помеченный gameplay.
    if safety:
        levels = list(safety)
        clauses.append(f"AND c.safety IN ({','.join('?' * len(levels))})")
        params.extend(levels)
    return (" " + " ".join(clauses)) if clauses else "", params


def _content_hash(*parts: str) -> str:
    payload = "\n\0\n".join(parts)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _embedding_text(row: dict[str, Any], provider=None) -> str:
    """Текст документа для эмбеддинга: заголовок даёт вектору тему, служебному
    `source_kind` там делать нечего — он только зашумлял вектор."""
    prefix = (getattr(provider, "passage_prefix", "") or "") if provider is not None else ""
    return f"{prefix}{row['title']}\n{row['content']}"


def _metadata_score_adjustment(
    query: str, row: dict[str, Any], *, tournament: str | None, source: str | None,
    topic: str | None, lexical_only: bool = False,
) -> float:
    score = 0.0
    if tournament and tournament != "all" and row.get("tournament") == tournament:
        score += BONUS_TOURNAMENT
    if source and source != "any" and row.get("source") == source:
        score += BONUS_SOURCE
    if topic and topic != "unknown" and row.get("topic") == topic:
        score += BONUS_TOPIC
    if lexical_only:
        score += _lexical_only_patch(query, row, tournament=tournament)
    return score


def _lexical_only_patch(query: str, row: dict[str, Any], *, tournament: str | None) -> float:
    """Заплатка для режима без эмбеддингов.

    «Как принять участие» одинаково хорошо совпадает и с правилами входа, и с
    оговоркой «инвайт для этого не используется», а оговорка короче — bm25 любит
    короткие документы и ставит её первой. Отличить их лексически нечем: разница
    смысловая.

    ponytail: правило написано под один контур и живёт до включения векторного
    поиска — при `provider is not None` оно не вызывается вовсе. Критерий
    удаления: кейс «как принять участие» проходит eval в режиме hybrid.
    """
    if tournament != "mixer_cup":
        return 0.0
    query_l = query.casefold()
    if not any(term in query_l for term in ("принять участ", "попасть", "вступить", "зарегистр")):
        return 0.0
    text = f"{row.get('title') or ''}\n{row.get('content') or ''}".casefold()
    score = 0.0
    if any(term in text for term in ("редукцион", "сделать взнос", "mixer-cup.gg")):
        score += 0.020
    if "не использ" in text and any(term in text for term in ("приглаш", "инвайт")):
        score -= 0.015
    return score


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)
