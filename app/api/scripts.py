from __future__ import annotations

import hashlib
import json
import math
import mimetypes
import secrets
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, Field

from app.api.deps import require_staff, require_superuser
from app.models import User
from app.services.richtext import SCRIPT_IMAGE_MARKER, html_to_plain, sanitize_telegram_html
from app.services.sources import SOURCE_LABELS
from app.services.topics import TOPICS, UNKNOWN
from app.services.tournaments import ALL_TOURNAMENTS, TOURNAMENTS
from app.storage.media import MediaStore
from app.storage.scripts import _UNSET, ScriptRepository

router = APIRouter(prefix="/api/scripts")

_MAX_IMAGE_BYTES = 10 * 1024 * 1024


SCRIPT = "script"          # canned reply, sent to the user from the ticket dialog
REGULATION = "regulation"  # internal instruction, reference only
KINDS = (SCRIPT, REGULATION)
SAFETY = ("auto", "draft", "human_only")
SOURCES = ("any", *SOURCE_LABELS.keys())
KNOWLEDGE_TOPICS = (UNKNOWN, *TOPICS.keys())
KNOWLEDGE_TOURNAMENTS = (ALL_TOURNAMENTS, *TOURNAMENTS.keys())

# Контур документа базы знаний: конкретный турнир либо 'all' — общее правило.
# Literal требует статических значений, поэтому список не вывести из TOURNAMENTS;
# зато он записан здесь один раз, а не шестью копиями по сигнатурам.
TournamentTag = Literal["all", "mixer_cup", "pari_super_mixer", "super_mixer"]


class ScriptPayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1, max_length=8000)
    image_media_id: str | None = None
    kind: Literal["script", "regulation", "policy"] = SCRIPT
    tournament: TournamentTag = ALL_TOURNAMENTS
    source: Literal["any", "bot_dm", "channel_comment", "channel_direct", "discord"] = "any"
    topic: Literal["unknown", "finance", "authorization", "gameplay", "other"] = UNKNOWN
    safety: Literal["auto", "draft", "human_only"] = "auto"


class ScriptPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    content: str | None = Field(default=None, min_length=1, max_length=8000)
    image_media_id: str | None = None
    tournament: TournamentTag | None = None
    source: Literal["any", "bot_dm", "channel_comment", "channel_direct", "discord"] | None = None
    topic: Literal["unknown", "finance", "authorization", "gameplay", "other"] | None = None
    safety: Literal["auto", "draft", "human_only"] | None = None


def get_scripts(request: Request) -> ScriptRepository:
    return request.app.state.scripts


def get_media(request: Request) -> MediaStore:
    return request.app.state.media


def get_knowledge(request: Request):
    return request.app.state.knowledge


def _rebuild_knowledge(request: Request) -> None:
    knowledge = getattr(request.app.state, "knowledge", None)
    if knowledge is not None:
        knowledge.rebuild_from_scripts(
            request.app.state.scripts,
            getattr(request.app.state, "knowledge_embedding_provider", None),
        )


def _embedding_provider(request: Request):
    return getattr(request.app.state, "knowledge_embedding_provider", None)


def _dict(row: dict) -> dict:
    return {
        "id": row["id"],
        "title": row["title"],
        "content": row["content"],
        "image_media_id": row["image_media_id"],
        "kind": row["kind"],
        "tournament": row.get("tournament", ALL_TOURNAMENTS),
        "source": row.get("source", "any"),
        "topic": row.get("topic", UNKNOWN),
        "safety": row.get("safety", "auto"),
        "preview": html_to_plain(row["content"])[:160],
        "updated_at_utc": row["updated_at_utc"],
    }


def _json_list(value: str | None) -> list:
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def _quality_log_dict(row) -> dict:
    return {
        "id": row["id"],
        "at_utc": row["at_utc"],
        "ticket_id": row["ticket_id"],
        "ticket_code": row["ticket_code"],
        "display_name": row["display_name"],
        "message_id": row["message_id"],
        "query": row["query"],
        "mode": row["mode"],
        "tournament": row["tournament"],
        "source": row["source"],
        "ticket_topic": row["ticket_topic"],
        "draft_topic": row["draft_topic"],
        "confidence": row["confidence"],
        "action": row["action"],
        "final_outcome": row["final_outcome"],
        "reason": row["reason"],
        "blocked_reason": row["blocked_reason"],
        "retrieval_count": row["retrieval_count"],
        "top_score": row["top_score"],
        "top_fts_score": row["top_fts_score"],
        "top_vector_score": row["top_vector_score"],
        "model": row["model"],
        "retrieved": _json_list(row["retrieved_json"]),
        "prompt_chunk_ids": _json_list(row["prompt_chunk_ids_json"]),
        "returned_source_ids": _json_list(row["returned_source_ids_json"]),
    }


def _normalize_content_image(content: str, image_media_id: str | None) -> str:
    """Keep script content consistent with its single optional image."""
    if not image_media_id:
        return content.replace(SCRIPT_IMAGE_MARKER, "")
    before, sep, after = content.partition(SCRIPT_IMAGE_MARKER)
    return content if not sep else before + SCRIPT_IMAGE_MARKER + after.replace(SCRIPT_IMAGE_MARKER, "")


def _knowledge_filters(
    *, tournament: str = ALL_TOURNAMENTS, source: str = "any", topic: str = UNKNOWN, alias: str = "c"
) -> tuple[str, list[str]]:
    prefix = f"{alias}."
    clauses: list[str] = []
    params: list[str] = []
    if tournament != ALL_TOURNAMENTS:
        clauses.append(f"AND {prefix}tournament IN ('all', ?)")
        params.append(tournament)
    if source != "any":
        clauses.append(f"AND {prefix}source IN ('any', ?)")
        params.append(source)
    if topic != UNKNOWN:
        clauses.append(f"AND {prefix}topic IN ('unknown', ?)")
        params.append(topic)
    return " ".join(clauses), params


def _vector_coordinates(rows: list[dict], vectors: dict[str, list[float]]) -> dict[str, tuple[float, float]]:
    if not rows:
        return {}
    raw: dict[str, tuple[float, float]] = {}
    for index, row in enumerate(rows):
        chunk_id = row["chunk_id"]
        vector = vectors.get(chunk_id)
        if vector:
            norm = math.sqrt(sum(v * v for v in vector)) or 1.0
            x = sum(v * math.sin((i + 1) * 12.9898) for i, v in enumerate(vector)) / norm
            y = sum(v * math.cos((i + 1) * 78.233) for i, v in enumerate(vector)) / norm
        else:
            topic_index = list(KNOWLEDGE_TOPICS).index(row.get("topic") or UNKNOWN)
            angle = (topic_index / max(1, len(KNOWLEDGE_TOPICS))) * math.tau
            jitter = (_stable_unit(chunk_id) - 0.5) * 0.35
            radius = 0.65 + (index % 5) * 0.06
            x = math.cos(angle + jitter) * radius
            y = math.sin(angle + jitter) * radius
        raw[chunk_id] = (x, y)
    xs = [point[0] for point in raw.values()]
    ys = [point[1] for point in raw.values()]
    return {
        chunk_id: (_normalize_axis(x, min(xs), max(xs)), _normalize_axis(y, min(ys), max(ys)))
        for chunk_id, (x, y) in raw.items()
    }


def _knowledge_edges(rows: list[dict], vectors: dict[str, list[float]]) -> list[dict]:
    if len(rows) < 2:
        return []
    if vectors:
        edges: dict[tuple[str, str], float] = {}
        ids = [row["chunk_id"] for row in rows if row["chunk_id"] in vectors]
        for left in ids:
            scored = []
            for right in ids:
                if left == right:
                    continue
                score = _cosine(vectors[left], vectors[right])
                if score >= 0.72:
                    scored.append((right, score))
            for right, score in sorted(scored, key=lambda item: item[1], reverse=True)[:2]:
                key = tuple(sorted((left, right)))
                edges[key] = max(edges.get(key, 0), score)
        return [
            {"from": left, "to": right, "weight": round(weight, 4), "kind": "vector"}
            for (left, right), weight in sorted(edges.items())[:160]
        ]

    edges = []
    by_topic: dict[str, list[dict]] = {}
    for row in rows:
        by_topic.setdefault(str(row.get("topic") or UNKNOWN), []).append(row)
    for topic_rows in by_topic.values():
        ordered = sorted(topic_rows, key=lambda row: (row.get("source_id") or 0, row.get("chunk_index") or 0))
        for left, right in zip(ordered, ordered[1:]):
            edges.append({"from": left["chunk_id"], "to": right["chunk_id"], "weight": 0.45, "kind": "metadata"})
    return edges[:160]


def _normalize_axis(value: float, low: float, high: float) -> float:
    if high <= low:
        return 0.5
    return 0.08 + ((value - low) / (high - low)) * 0.84


def _stable_unit(value: str) -> float:
    return int(hashlib.sha256(value.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


@router.get("/knowledge")
def knowledge_overview(
    request: Request,
    tournament: TournamentTag = ALL_TOURNAMENTS,
    _su: User = Depends(require_superuser),
) -> dict:
    provider = _embedding_provider(request)
    params: list[str] = []
    where = ""
    c_where = ""
    if tournament != ALL_TOURNAMENTS:
        where = "WHERE tournament IN ('all', ?)"
        c_where = "WHERE c.tournament IN ('all', ?)"
        params.append(tournament)

    with request.app.state.knowledge.db.connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) AS n FROM knowledge_chunks {where}", params).fetchone()["n"])
        by_safety = {
            row["safety"]: int(row["n"])
            for row in conn.execute(
                f"SELECT safety, COUNT(*) AS n FROM knowledge_chunks {where} GROUP BY safety", params
            ).fetchall()
        }
        by_topic = {
            row["topic"]: int(row["n"])
            for row in conn.execute(
                f"SELECT topic, COUNT(*) AS n FROM knowledge_chunks {where} GROUP BY topic", params
            ).fetchall()
        }
        by_tournament = {
            row["tournament"]: int(row["n"])
            for row in conn.execute(
                "SELECT tournament, COUNT(*) AS n FROM knowledge_chunks GROUP BY tournament"
            ).fetchall()
        }
        latest = conn.execute(f"SELECT MAX(updated_at_utc) AS ts FROM knowledge_chunks {where}", params).fetchone()["ts"]
        if provider is None:
            embedded = 0
        else:
            embedded = int(conn.execute(
                f"""
                SELECT COUNT(*) AS n
                FROM knowledge_chunks c
                JOIN knowledge_embeddings e
                  ON e.chunk_id = c.chunk_id
                 AND e.provider = ?
                 AND e.model = ?
                 AND e.content_hash = c.content_hash
                {c_where}
                """,
                [provider.provider, provider.model, *params],
            ).fetchone()["n"])

    return {
        "mode": "hybrid" if provider is not None else "fts",
        "provider_ready": provider is not None,
        "embedding_provider": provider.provider if provider is not None else None,
        "embedding_model": provider.model if provider is not None else None,
        "chunks_total": total,
        "chunks_embedded": embedded,
        "chunks_missing_embeddings": max(total - embedded, 0),
        "coverage": round(embedded / total, 4) if total else 0,
        "by_safety": by_safety,
        "by_topic": by_topic,
        "by_tournament": by_tournament,
        "latest_updated_at_utc": latest,
    }


@router.post("/knowledge/rebuild")
def rebuild_knowledge_index(
    request: Request,
    _su: User = Depends(require_superuser),
) -> dict:
    chunks = request.app.state.knowledge.rebuild_from_scripts(request.app.state.scripts, _embedding_provider(request))
    return {"chunks": chunks}


@router.post("/knowledge/embed")
def embed_knowledge_index(
    request: Request,
    _su: User = Depends(require_superuser),
) -> dict:
    provider = _embedding_provider(request)
    if provider is None:
        raise HTTPException(status_code=503, detail="Провайдер эмбеддингов не настроен")
    embedded = request.app.state.knowledge.embed_missing(provider)
    return {"embedded": embedded}


@router.get("/knowledge/logs")
def knowledge_quality_logs(
    request: Request,
    tournament: TournamentTag = ALL_TOURNAMENTS,
    outcome: Literal["any", "answered", "draft", "escalated"] = "any",
    limit: int = Query(50, ge=1, le=200),
    _su: User = Depends(require_superuser),
) -> dict:
    clauses: list[str] = []
    params: list[object] = []
    if tournament != ALL_TOURNAMENTS:
        clauses.append("l.tournament = ?")
        params.append(tournament)
    if outcome != "any":
        clauses.append("l.final_outcome = ?")
        params.append(outcome)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with request.app.state.knowledge.db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT l.*, t.ticket_code, t.display_name
            FROM knowledge_retrieval_logs l
            LEFT JOIN tickets t ON t.id = l.ticket_id
            {where}
            ORDER BY l.at_utc DESC
            LIMIT ?
            """,
            (*params, limit),
        ).fetchall()
    return {"logs": [_quality_log_dict(row) for row in rows]}


@router.get("/knowledge/search")
def search_knowledge(
    request: Request,
    q: str = Query(..., min_length=2, max_length=300),
    tournament: TournamentTag = ALL_TOURNAMENTS,
    source: Literal["any", "bot_dm", "channel_comment", "channel_direct", "discord"] = "any",
    topic: Literal["unknown", "finance", "authorization", "gameplay", "other"] = UNKNOWN,
    limit: int = Query(6, ge=1, le=12),
    _su: User = Depends(require_superuser),
) -> dict:
    provider = _embedding_provider(request)
    rows = request.app.state.knowledge.hybrid_search(
        q,
        provider,
        limit=limit,
        tournament=tournament,
        source=source,
        topic=topic,
    )
    return {
        "mode": "hybrid" if provider is not None else "fts",
        "results": [
            {
                "chunk_id": row["chunk_id"],
                "source_id": row["source_id"],
                "title": row["title"],
                "content": row["content"],
                "tournament": row["tournament"],
                "source": row["source"],
                "topic": row["topic"],
                "safety": row["safety"],
                "score": row.get("score", row.get("fts_score", 0)),
                "fts_score": row.get("fts_score", 0),
                "vector_score": row.get("vector_score", 0),
            }
            for row in rows
        ],
    }


@router.get("/knowledge/eval")
def get_rag_eval(
    request: Request,
    _su: User = Depends(require_superuser),
) -> dict:
    repo = request.app.state.rag_eval
    return {"cases": repo.list_cases(), "latest_run": repo.latest_run()}


@router.post("/knowledge/eval/run")
def run_rag_eval(
    request: Request,
    _su: User = Depends(require_superuser),
) -> dict:
    run = request.app.state.rag_eval.run(
        request.app.state.knowledge,
        embedding_provider=_embedding_provider(request),
    )
    return {"run": run}


@router.get("/knowledge/graph")
def knowledge_graph(
    request: Request,
    tournament: TournamentTag = ALL_TOURNAMENTS,
    source: Literal["any", "bot_dm", "channel_comment", "channel_direct", "discord"] = "any",
    topic: Literal["unknown", "finance", "authorization", "gameplay", "other"] = UNKNOWN,
    limit: int = Query(80, ge=1, le=200),
    _su: User = Depends(require_superuser),
) -> dict:
    provider = _embedding_provider(request)
    filters, params = _knowledge_filters(tournament=tournament, source=source, topic=topic, alias="c")
    embedding_join = ""
    select_embedding = "NULL AS embedding"
    query_params: list[object] = []
    if provider is not None:
        select_embedding = "e.embedding AS embedding"
        embedding_join = """
            LEFT JOIN knowledge_embeddings e
              ON e.chunk_id = c.chunk_id
             AND e.provider = ?
             AND e.model = ?
             AND e.content_hash = c.content_hash
        """
        query_params.extend([provider.provider, provider.model])
    query_params.extend(params)
    query_params.append(limit)

    with request.app.state.knowledge.db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT c.chunk_id, c.source_id, c.source_kind, c.title, c.tournament, c.source,
                   c.topic, c.safety, c.chunk_index, c.position, {select_embedding}
            FROM knowledge_chunks c
            {embedding_join}
            WHERE 1 = 1 {filters}
            ORDER BY c.tournament, c.topic, c.source_id, c.chunk_index
            LIMIT ?
            """,
            query_params,
        ).fetchall()

    vectors: dict[str, list[float]] = {}
    raw_nodes = []
    for row in rows:
        embedding = row["embedding"]
        vector = json.loads(embedding) if embedding else None
        if vector:
            vectors[row["chunk_id"]] = [float(v) for v in vector]
        raw_nodes.append({key: row[key] for key in row.keys() if key != "embedding"})

    coords = _vector_coordinates(raw_nodes, vectors)
    nodes = [
        {
            **row,
            "x": coords[row["chunk_id"]][0],
            "y": coords[row["chunk_id"]][1],
            "has_embedding": row["chunk_id"] in vectors,
        }
        for row in raw_nodes
    ]
    return {
        "mode": "vector" if vectors else "metadata",
        "nodes": nodes,
        "edges": _knowledge_edges(raw_nodes, vectors),
    }


@router.get("")
def list_scripts(
    kind: Literal["script", "regulation", "policy"] | None = None,
    _user: User = Depends(require_staff),
    scripts: ScriptRepository = Depends(get_scripts),
) -> dict:
    """The library, optionally narrowed to one kind (the panel's toggle)."""
    return {"scripts": [_dict(s) for s in scripts.list(kind)]}


@router.post("/image")
async def upload_script_image(
    file: UploadFile = File(...),
    _su: User = Depends(require_superuser),
    media: MediaStore = Depends(get_media),
) -> dict:
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="нужно изображение")
    data = await file.read()
    if not data or len(data) > _MAX_IMAGE_BYTES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="пустой или слишком большой файл")
    media_id = secrets.token_urlsafe(12)
    ext = Path(file.filename or "").suffix or (mimetypes.guess_extension(file.content_type or "") or ".png")
    media.save(media_id, ext, data)
    return {"media_id": media_id}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_script(
    request: Request,
    payload: ScriptPayload,
    _su: User = Depends(require_superuser),
    scripts: ScriptRepository = Depends(get_scripts),
) -> dict:
    content = _normalize_content_image(sanitize_telegram_html(payload.content), payload.image_media_id)
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="пустой текст скрипта")
    row = scripts.create(
        payload.title.strip(), content, payload.image_media_id, payload.kind,
        payload.tournament, payload.source, payload.topic, payload.safety,
    )
    _rebuild_knowledge(request)
    return _dict(row)


@router.patch("/{script_id}")
def update_script(
    script_id: int,
    payload: ScriptPatch,
    request: Request,
    _su: User = Depends(require_superuser),
    scripts: ScriptRepository = Depends(get_scripts),
) -> dict:
    current = scripts.get(script_id)
    if current is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="скрипт не найден")
    content = sanitize_telegram_html(payload.content) if payload.content is not None else None
    # only touch the image when the client explicitly sent the field
    image = payload.image_media_id if "image_media_id" in payload.model_fields_set else _UNSET
    if content is not None or image is not _UNSET:
        final_image = image if image is not _UNSET else current["image_media_id"]
        content = _normalize_content_image(content if content is not None else current["content"], final_image)
    updated = scripts.update(
        script_id,
        title=payload.title.strip() if payload.title else None,
        content=content,
        image_media_id=image,
        tournament=payload.tournament,
        source=payload.source,
        topic=payload.topic,
        safety=payload.safety,
    )
    _rebuild_knowledge(request)
    return _dict(updated)


@router.delete("/{script_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_script(
    script_id: int,
    request: Request,
    _su: User = Depends(require_superuser),
    scripts: ScriptRepository = Depends(get_scripts),
) -> None:
    scripts.delete(script_id)
    _rebuild_knowledge(request)
