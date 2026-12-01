"""Check structured answer generation for a local knowledge question."""

from __future__ import annotations

import asyncio
import sys

from app.agents.nodes.generate import AnswerPayload
from app.config.settings import Settings
from app.core.exceptions import LLMOutputError, LLMProviderError
from app.guardrails.hallucination import FaithfulnessChecker
from app.prompts.answer import ANSWER_SYSTEM, ANSWER_USER
from app.providers.deepseek import DeepSeekProvider
from app.providers.json_parser import parse_model
from app.services.container import build_retrieval


async def main() -> int:
    settings = Settings(unstructured_enabled=False)
    retriever, reranker, _ = await build_retrieval(settings, None)
    query = "采访志愿者前需要做什么"
    chunks = await reranker.rerank(query, await retriever.retrieve(query, top_k=15), top_n=5)
    evidence = "\n\n".join(f"[{chunk.chunk_id}] {chunk.title}\n{chunk.content}" for chunk in chunks)
    provider = DeepSeekProvider(settings)
    try:
        response = await provider.generate(
            [
                {"role": "system", "content": ANSWER_SYSTEM},
                {
                    "role": "user",
                    "content": ANSWER_USER.format(
                        query=query,
                        intent="promotion_guidance",
                        strategy="single",
                        evidence=evidence,
                        tool_results="(无)",
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=1800,
            response_format={"type": "json_object"},
        )
        print(f"response_chars={len(response.content)} tokens={response.usage.total_tokens}")
        try:
            parsed = parse_model(response.content, AnswerPayload)
            print(
                f"parsed=True answer_chars={len(parsed.answer)} citations={len(parsed.citation_chunk_ids)}"
            )
            judgement = await FaithfulnessChecker(provider).check(
                query=query,
                answer=parsed.answer,
                chunks=chunks,
                tool_results_text="(无)",
            )
            print(
                f"faithfulness_supported={judgement.supported} rationale={ascii(judgement.rationale[:160])}"
            )
        except LLMOutputError as exc:
            print(f"parsed=False error={exc} prefix={ascii(response.content[:160])}")
            return 1
    except LLMProviderError as exc:
        print(f"request_failed={exc}")
        return 1
    finally:
        await provider.aclose()
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
