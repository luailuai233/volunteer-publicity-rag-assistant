"""Regression checks for the concrete questions that previously found wrong pages."""

from __future__ import annotations

import pytest

from app.config.settings import Settings
from app.providers.fake import OfflineLLMProvider
from app.retrieval.query_rewrite import QueryRewriter
from app.retrieval.self_rag import SelfRAGLoop
from app.services.container import build_retrieval


@pytest.mark.asyncio
async def test_interview_preparation_is_first_single_result() -> None:
    settings = Settings(
        app_env="testing",
        unstructured_enabled=False,
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
    )
    retriever, reranker, _ = await build_retrieval(settings, None)
    query = "采访志愿者前需要做什么"
    candidates = await retriever.retrieve(query, top_k=15)
    ranked = await reranker.rerank(query, candidates, top_n=5)

    assert ranked[0].title.startswith("04_")
    assert ranked[0].section == "采集前准备"
    assert "采访前说明用途" in ranked[0].content


@pytest.mark.asyncio
async def test_multi_question_keeps_evidence_for_both_parts() -> None:
    settings = Settings(
        app_env="testing",
        unstructured_enabled=False,
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        max_retrieval_hops=1,
    )
    retriever, reranker, _ = await build_retrieval(settings, None)
    llm = OfflineLLMProvider()
    loop = SelfRAGLoop(retriever, reranker, QueryRewriter(llm), llm, settings)
    chunks = await loop.retrieve(
        "宣传稿提前准备哪些内容？活动当天要采集什么素材？", top_k=8
    )

    assert any(chunk.title.startswith("02_") for chunk in chunks[:5]), [
        (chunk.title, chunk.section) for chunk in chunks
    ]
    assert any(chunk.title.startswith("04_") for chunk in chunks[:5])
    assert all(chunk.section != "内容目录" for chunk in chunks)
