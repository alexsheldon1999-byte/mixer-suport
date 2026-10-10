from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx


class EmbeddingProvider(Protocol):
    provider: str
    model: str
    query_prefix: str
    passage_prefix: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True, slots=True)
class OpenAiCompatibleEmbeddingProvider:
    """Embeddings client for OpenAI-compatible endpoints.

    Kept separate from chat completions so vector RAG can use another model or
    provider without touching answer generation.

    `query_prefix` / `passage_prefix` exist because the multilingual models that
    handle Russian best (E5, BGE) are trained asymmetrically: the same sentence
    must be encoded as `query: ...` when asked and `passage: ...` when indexed.
    Feed them without the prefixes and recall drops for no visible reason.
    OpenAI models are symmetric — leave both empty there.
    """

    base_url: str
    api_key: str
    model: str
    timeout: float = 15.0
    proxy: str = ""
    provider: str = "openai-compatible"
    query_prefix: str = ""
    passage_prefix: str = ""
    dimensions: int = 0
    # Ниже какой близости фрагмент считается «не найден». У векторного поиска
    # нет нуля: он ранжирует всё подряд и на вопрос «как испечь шарлотку»
    # уверенно вернёт регламент. Порог — единственное, что отличает «нашлось» от
    # «ничего похожего», а значит и работу правила «цитировать нечего».
    #
    # Величина привязана к модели: у разных моделей косинус распределён по-своему,
    # так что при смене модели порог надо перекалибровать (см. docs/AI.md §6.6).
    min_similarity: float = 0.0

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        payload: dict = {"model": self.model, "input": texts}
        # Matryoshka-модели (Qwen3, text-embedding-3-*) обучены так, что вектор
        # можно обрезать почти без потери качества. Для нас это прямая экономия:
        # косинус считается перебором на Python, и 4096 измерений против 1024 —
        # это вчетверо больше и по диску, и по времени поиска.
        if self.dimensions:
            payload["dimensions"] = self.dimensions
        proxy = self.proxy.replace("socks5h://", "socks5://") if self.proxy else None
        with httpx.Client(proxy=proxy, timeout=self.timeout) as client:
            response = client.post(
                self.base_url.rstrip("/") + "/embeddings",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}", "User-Agent": "SuperMixerRAG/1.0"},
            )
        response.raise_for_status()
        rows = response.json().get("data") or []
        rows = sorted(rows, key=lambda item: int(item.get("index", 0)))
        return [list(map(float, row["embedding"])) for row in rows]
