"""Faithfulness scoring against retrieved evidence."""

from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from app.core.exceptions import LLMOutputError, LLMProviderError
from app.prompts.faithfulness import FAITHFULNESS_SYSTEM, FAITHFULNESS_USER
from app.providers.base import LLMProvider
from app.providers.json_parser import parse_model
from app.schemas.retrieval import RetrievedChunk

logger = logging.getLogger(__name__)


class FaithfulnessResult(BaseModel):
    supported: bool
    hallucinated_spans: list[str] = Field(default_factory=list)
    rationale: str = ""


class FaithfulnessChecker:
    def __init__(self, llm: LLMProvider) -> None:
        self._llm = llm

    async def check(
        self,
        *,
        query: str,
        answer: str,
        chunks: list[RetrievedChunk],
        tool_results_text: str,
    ) -> FaithfulnessResult:
        evidence = "\n".join(f"[{c.chunk_id}] {c.content}" for c in chunks[:8]) or "(none)"
        for attempt in range(2):
            # Retry invalid structured output once with a smaller evidence
            # window. Do not treat a failed judge as evidence of hallucination.
            retry = attempt == 1
            retry_evidence = (
                "\n".join(f"[{c.chunk_id}] {c.content[:450]}" for c in chunks[:4])
                if retry
                else evidence
            )
            user_prompt = FAITHFULNESS_USER.format(
                query=query,
                answer=answer,
                evidence=retry_evidence or "(none)",
                tool_results=(tool_results_text[:1800] if retry else tool_results_text) or "(none)",
            )
            try:
                response = await self._llm.generate(
                    [
                        {"role": "system", "content": FAITHFULNESS_SYSTEM},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=0.0,
                    max_tokens=2048 if retry else 1400,
                    response_format={"type": "json_object"},
                )
            except LLMProviderError as exc:
                logger.warning("faithfulness_checker_unavailable: %s", exc)
                break
            try:
                return parse_model(response.content, FaithfulnessResult)
            except LLMOutputError as exc:
                logger.warning(
                    "faithfulness_checker_invalid_output attempt=%s error=%s content_chars=%s completion_tokens=%s",
                    attempt + 1,
                    exc,
                    len(response.content),
                    response.usage.completion_tokens,
                )
        return FaithfulnessResult(supported=False, rationale="checker_unavailable")
