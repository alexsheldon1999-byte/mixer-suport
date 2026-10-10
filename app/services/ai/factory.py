"""Builds the AI pieces from settings — shared by the web process and the
Discord worker, so tickets are handled whichever one received them.

Returns None when AI is off or unconfigured; every caller treats that as
"work exactly as before".
"""
from __future__ import annotations

import logging

from app.core.config import Settings
from app.services.ai.embeddings import OpenAiCompatibleEmbeddingProvider
from app.services.ai.provider import OpenAiCompatibleProvider
from app.services.ai.worker import AiWorker
from app.storage.ai_usage import AiUsageRepository
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository
from app.storage.settings import SettingsRepository
from app.storage.suggestions import SuggestionRepository

logger = logging.getLogger(__name__)


def build_embedding_provider(settings: Settings):
    if not settings.ai_embeddings_ready():
        return None
    return OpenAiCompatibleEmbeddingProvider(
        base_url=settings.ai_embedding_base_url or settings.ai_base_url,
        api_key=settings.ai_embedding_api_key or settings.ai_api_key or "",
        model=settings.ai_embedding_model,
        timeout=settings.ai_timeout_seconds,
        proxy=settings.ai_socks_proxy,
        query_prefix=settings.ai_embedding_query_prefix,
        passage_prefix=settings.ai_embedding_passage_prefix,
        dimensions=settings.ai_embedding_dimensions,
        min_similarity=settings.ai_embedding_min_similarity,
    )


def build_worker(db: Database, tickets, settings: Settings, service=None) -> AiWorker | None:
    if not settings.ai_ready():
        logger.info("ai disabled", extra={"_enabled": settings.ai_enabled})
        return None
    provider = OpenAiCompatibleProvider(
        base_url=settings.ai_base_url,
        api_key=settings.ai_api_key or "",
        model=settings.ai_model,
        timeout=settings.ai_timeout_seconds,
        proxy=settings.ai_socks_proxy,
        reasoning_enabled=settings.ai_reasoning_enabled,
        temperature=settings.ai_temperature,
    )
    usage = AiUsageRepository(
        db, settings.ai_model, settings.ai_price_input_per_mtok, settings.ai_price_output_per_mtok
    )
    embedding_provider = build_embedding_provider(settings)
    logger.info("ai worker enabled", extra={"_model": settings.ai_model})
    # Режим читается из БД на каждом обращении: супервайзер переключает ИИ из
    # панели, без перезапуска процесса.
    return AiWorker(
        provider,
        tickets,
        usage=usage,
        settings_repo=SettingsRepository(db),
        suggestions=SuggestionRepository(db),
        scripts=ScriptRepository(db),
        knowledge=KnowledgeRepository(db),
        embedding_provider=embedding_provider,
        service=service,
        model=settings.ai_model,
        min_confidence=settings.ai_min_confidence,
    )
