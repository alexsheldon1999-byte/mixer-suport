from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.services.ai.factory import build_embedding_provider
from app.storage.db import Database
from app.storage.knowledge import KnowledgeRepository
from app.storage.scripts import ScriptRepository


def main() -> None:
    parser = argparse.ArgumentParser(description="Build missing vectors for the RAG knowledge index.")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild knowledge chunks before embedding.")
    args = parser.parse_args()

    settings = get_settings()
    db = Database(settings.sqlite_path)
    db.initialize()
    provider = build_embedding_provider(settings)
    if provider is None:
        raise SystemExit(
            "Embeddings provider is not configured. Set AI_EMBEDDINGS_ENABLED=true "
            "and AI_EMBEDDING_* or AI_* credentials."
        )

    knowledge = KnowledgeRepository(db)
    if args.rebuild:
        chunks = knowledge.rebuild_from_scripts(ScriptRepository(db), provider)
        print(f"knowledge chunks rebuilt: {chunks}")
    # Считаем по факту, а не по возвращённому числу: при --rebuild векторы
    # строятся внутри пересборки, и отчёт «добавлено 0» вводил в заблуждение.
    embedded = knowledge.embed_missing(provider)
    with db.connect() as conn:
        total = int(conn.execute("SELECT COUNT(*) AS n FROM knowledge_chunks").fetchone()["n"])
        stored = int(conn.execute(
            "SELECT COUNT(*) AS n FROM knowledge_embeddings WHERE provider = ? AND model = ?",
            (provider.provider, provider.model),
        ).fetchone()["n"])
    print(f"knowledge embeddings added now: {embedded}")
    print(f"knowledge embeddings total: {stored} / {total} chunks")


if __name__ == "__main__":
    main()
