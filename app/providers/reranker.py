"""Rerank providers: local Cross-Encoder and lexical fallback."""

from __future__ import annotations

import asyncio
import logging
from threading import Lock
from typing import Any

from app.config.settings import Settings
from app.providers.device import resolve_torch_device
from app.retrieval.tokenizer import tokenize

logger = logging.getLogger(__name__)


class LexicalRerankProvider:
    """Token-overlap fallback. CI / missing weights only — not a Cross-Encoder."""

    backend = "lexical"

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int,
    ) -> list[tuple[int, float]]:
        stopwords = {"什么", "哪些", "怎么", "需要", "一下", "一下子", "请问", "帮我"}
        query_tokens = {token for token in tokenize(query) if token not in stopwords}
        substantial = {token for token in query_tokens if len(token) > 1}
        asks_preparation = any(cue in query for cue in ("之前", "提前", "前需要", "前要", "前准备"))
        scored: list[tuple[int, float]] = []
        for index, document in enumerate(documents):
            heading, _, body = document.partition("\n")
            doc_tokens = set(tokenize(document))
            heading_tokens = set(tokenize(heading))
            score = (
                2.0 * len(substantial & doc_tokens)
                + len((query_tokens - substantial) & doc_tokens) * 0.25
                + 2.0 * len(substantial & heading_tokens)
            )
            if asks_preparation and any(word in heading for word in ("准备", "采集前", "采访前")):
                score += 5.0
            if not substantial and body:
                score += len(query_tokens & doc_tokens) * 0.25
            scored.append((index, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_n]


class CrossEncoderRerankProvider:
    """Local Cross-Encoder rerank (query+doc joint encoding).

    Default checkpoint is BAAI/bge-reranker-base. Tests do not download weights:
    APP_ENV=testing uses lexical unless a model is injected or CROSS_ENCODER_FORCE=true.
    """

    def __init__(self, settings: Settings, model: Any | None = None) -> None:
        self._settings = settings
        self._model = model
        self._fallback = LexicalRerankProvider()
        self._load_lock = Lock()
        self._load_error: str | None = None

    @property
    def backend(self) -> str:
        return "cross-encoder" if self.available else "lexical"

    @property
    def available(self) -> bool:
        return self._ensure_model() is not None

    @property
    def load_error(self) -> str | None:
        return self._load_error

    def _should_load(self) -> bool:
        if not self._settings.cross_encoder_enabled:
            return False
        if self._settings.app_env == "testing" and not self._settings.cross_encoder_force:
            return False
        return True

    def _ensure_model(self) -> Any | None:
        if self._model is not None:
            return self._model
        if not self._should_load():
            return None
        with self._load_lock:
            if self._model is not None:
                return self._model
            if self._load_error is not None:
                return None
            try:
                from sentence_transformers import CrossEncoder
            except ImportError:
                self._load_error = "sentence-transformers missing; pip install -e '.[rerank]'"
                logger.warning("cross_encoder_sdk_missing")
                return None
            device = resolve_torch_device(self._settings.cross_encoder_device)
            try:
                logger.info(
                    "cross_encoder_loading",
                    extra={"model": self._settings.cross_encoder_model, "device": device},
                )
                self._model = CrossEncoder(
                    self._settings.cross_encoder_model,
                    device=device,
                    max_length=self._settings.cross_encoder_max_length,
                )
            except Exception as exc:  # model download / CUDA / Hub errors
                self._load_error = str(exc)
                logger.warning("cross_encoder_load_failed", extra={"error": str(exc)})
                return None
            return self._model

    async def rerank(
        self,
        query: str,
        documents: list[str],
        *,
        top_n: int,
    ) -> list[tuple[int, float]]:
        model = self._ensure_model()
        if model is None:
            return await self._fallback.rerank(query, documents, top_n=top_n)
        pairs = [(query, document) for document in documents]
        scores = await asyncio.to_thread(self._predict, model, pairs)
        ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)
        return [(index, score) for index, score in ranked[:top_n]]

    @staticmethod
    def _predict(model: Any, pairs: list[tuple[str, str]]) -> list[float]:
        raw = model.predict(pairs, show_progress_bar=False)
        return [float(score) for score in raw]
