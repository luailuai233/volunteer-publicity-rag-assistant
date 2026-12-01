"""A malformed judge response must not be mistaken for a factual verdict."""

import pytest

from app.guardrails.hallucination import FaithfulnessChecker
from app.providers.base import LLMResponse
from app.schemas.common import TokenUsage


class SequenceJudge:
    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.max_tokens: list[int] = []

    async def generate(self, messages, **kwargs) -> LLMResponse:
        self.max_tokens.append(kwargs["max_tokens"])
        return LLMResponse(
            content=self.responses.pop(0),
            usage=TokenUsage(completion_tokens=5),
            model="fake",
        )


@pytest.mark.asyncio
async def test_invalid_judge_output_retries_once() -> None:
    llm = SequenceJudge(
        ["", '{"supported":true,"hallucinated_spans":[],"rationale":"ok"}']
    )
    result = await FaithfulnessChecker(llm).check(
        query="问题", answer="回答", chunks=[], tool_results_text=""
    )
    assert result.supported is True
    assert llm.max_tokens == [1400, 2048]


@pytest.mark.asyncio
async def test_twice_invalid_judge_output_remains_unavailable() -> None:
    llm = SequenceJudge(["", "not-json"])
    result = await FaithfulnessChecker(llm).check(
        query="问题", answer="回答", chunks=[], tool_results_text=""
    )
    assert result.supported is False
    assert result.rationale == "checker_unavailable"
    assert len(llm.max_tokens) == 2
