import pytest

from app.agents.nodes.intent import rule_based_intent
from app.agents.nodes.intent_overlay import high_precision_intent
from app.core.enums import IntentLabel, RetrievalStrategy
from app.providers.fake import FakeLLMProvider
from app.retrieval.adaptive import AdaptiveRouter, rule_based_complexity
from app.schemas.agent import IntentResult


def test_greeting_goes_direct() -> None:
    intent = rule_based_intent("你好")
    assert intent.label == IntentLabel.GREETING
    routed = rule_based_complexity("你好", intent)
    assert routed.strategy == RetrievalStrategy.DIRECT


def test_activity_state_goes_agent() -> None:
    intent = IntentResult(label=IntentLabel.ACTIVITY_INQUIRY, confidence=0.9, prompt_version="t")
    routed = rule_based_complexity("查一下活动 ACT-DEMO-001", intent)
    assert routed.strategy == RetrievalStrategy.AGENT


def test_publicity_multi_topic() -> None:
    intent = IntentResult(label=IntentLabel.PROMOTION_GUIDANCE, confidence=0.8, prompt_version="t")
    query = "阅读活动的宣传文案和现场照片怎么准备，未成年人影像如何处理？"
    routed = rule_based_complexity(query, intent)
    assert routed.strategy == RetrievalStrategy.MULTI


def test_general_review_rule_stays_in_knowledge_route() -> None:
    intent = IntentResult(label=IntentLabel.PROMOTION_GUIDANCE, confidence=0.8, prompt_version="t")
    routed = rule_based_complexity("稿件发布前需要核查什么？", intent)
    assert routed.strategy == RetrievalStrategy.SINGLE


def test_specific_draft_status_uses_tools() -> None:
    intent = IntentResult(label=IntentLabel.DRAFT_INQUIRY, confidence=0.8, prompt_version="t")
    routed = rule_based_complexity("DRAFT-DEMO-001 审核到哪一步了？", intent)
    assert routed.strategy == RetrievalStrategy.AGENT


def test_review_rules_question_stays_in_knowledge_route() -> None:
    for query in (
        "活动稿件提交审核前要核查什么？",
        "DRAFT-DEMO-001 提交审核前有哪些规则？",
        "稿件提交审核需要什么资料？",
    ):
        assert rule_based_intent(query).label == IntentLabel.PROMOTION_GUIDANCE
        assert high_precision_intent(query) == IntentLabel.PROMOTION_GUIDANCE
        assert (
            rule_based_complexity(
                query,
                IntentResult(
                    label=IntentLabel.REVIEW_SUBMISSION, confidence=0.9, prompt_version="test"
                ),
            ).strategy
            == RetrievalStrategy.SINGLE
        )


def test_explicit_review_creation_remains_an_action() -> None:
    query = "为 DRAFT-DEMO-002 创建审核任务"
    assert rule_based_intent(query).label == IntentLabel.REVIEW_SUBMISSION
    assert high_precision_intent(query) == IntentLabel.REVIEW_SUBMISSION
    assert (
        rule_based_complexity(query, rule_based_intent(query)).strategy == RetrievalStrategy.AGENT
    )


@pytest.mark.asyncio
async def test_model_cannot_override_review_guidance_to_agent() -> None:
    llm = FakeLLMProvider()
    query = "活动稿件提交审核前要核查什么？"
    result = await AdaptiveRouter(llm).route(
        query,
        IntentResult(label=IntentLabel.REVIEW_SUBMISSION, confidence=0.9, prompt_version="test"),
    )
    assert result.strategy == RetrievalStrategy.SINGLE
    assert llm.calls == []
