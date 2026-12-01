"""Adaptive five-route classifier for the publicity assistant."""

from __future__ import annotations

import re

from app.core.constants import PROMPT_VERSION_COMPLEXITY
from app.core.enums import IntentLabel, QueryComplexity, RetrievalStrategy
from app.core.exceptions import LLMOutputError, LLMProviderError
from app.core.review_boundary import is_review_guidance_query
from app.prompts.complexity import COMPLEXITY_SYSTEM, COMPLEXITY_USER
from app.providers.base import LLMProvider
from app.providers.fake import OfflineLLMProvider
from app.providers.json_parser import parse_model
from app.schemas.agent import ComplexityResult, IntentResult

_STRUCTURED_ID = re.compile(r"\b(?:ACT|DRAFT|REVIEW)-DEMO-[A-Z0-9-]+\b", re.I)
_STATE_CUES = (
    "查活动",
    "有哪些活动",
    "活动列表",
    "活动详情",
    "稿件状态",
    "稿件进度",
    "有哪些稿件",
    "稿件列表",
    "审核到哪",
    "审核进度",
    "审核情况",
    "发布了吗",
    "发布记录",
    "审核任务",
    "审核意见",
    "提交审核",
    "追加备注",
    "活动素材",
    "有哪些素材",
    "可用配图",
)

_MULTI_ASPECTS = {
    "planning": ("策划", "方案", "准备清单", "宣传准备", "怎么准备"),
    "writing": ("宣传稿", "报道", "推文", "文案", "写稿", "标题", "内容"),
    "materials": ("素材", "采集", "照片", "视频", "采访", "配图"),
    "privacy": ("未成年人", "肖像", "隐私", "授权", "正脸", "脱敏"),
    "review": ("审核", "发布前", "事实核查", "校对"),
}


def _is_multi_topic(text: str) -> bool:
    if any(
        cue in text
        for cue in (
            "策划与执行",
            "策划和执行",
            "通用指导或原型规则",
            "哪些内容还需组织确认",
            "完整宣传清单",
        )
    ):
        return True
    aspects = {
        name
        for name, cues in _MULTI_ASPECTS.items()
        if any(cue in text for cue in cues)
    }
    substantive = aspects - {"planning"}
    if {"writing", "materials"} <= aspects:
        return True
    if "privacy" in aspects and bool(aspects & {"writing", "materials"}):
        return True
    if "planning" in aspects and len(substantive) >= 2:
        return True
    return any(cue in text for cue in ("综合", "结合多份", "分别说明")) and len(aspects) >= 2


def rule_based_complexity(query: str, intent: IntentResult) -> ComplexityResult:
    text = query.strip()
    # Backward compatibility for stored requests from the source project. The
    # publicity classifier no longer emits these labels.
    if intent.label in {IntentLabel.ORDER_INQUIRY, IntentLabel.LOGISTICS} or re.search(
        r"\bORD[-_]?\d+\b", text, re.I
    ):
        return ComplexityResult(
            complexity=QueryComplexity.TOOL_REQUIRED,
            strategy=RetrievalStrategy.AGENT,
            confidence=0.8,
            rationale="legacy_structured_request",
        )
    if intent.label == IntentLabel.OUT_OF_SCOPE:
        return ComplexityResult(
            complexity=QueryComplexity.OUT_OF_SCOPE,
            strategy=RetrievalStrategy.REFUSE,
            confidence=0.96,
            rationale="unsafe_or_out_of_scope",
        )
    if intent.label in {IntentLabel.GREETING, IntentLabel.CHITCHAT}:
        return ComplexityResult(
            complexity=QueryComplexity.SIMPLE,
            strategy=RetrievalStrategy.DIRECT,
            confidence=0.94,
            rationale="social_or_capability_intro",
        )
    if is_review_guidance_query(text):
        return ComplexityResult(
            complexity=QueryComplexity.SINGLE_HOP,
            strategy=RetrievalStrategy.SINGLE,
            confidence=0.95,
            rationale="review_rules_question",
        )
    tool_intents = {
        IntentLabel.ACTIVITY_INQUIRY,
        IntentLabel.DRAFT_INQUIRY,
        IntentLabel.REVIEW_INQUIRY,
        IntentLabel.REVIEW_SUBMISSION,
        IntentLabel.ASSET_INQUIRY,
    }
    if intent.label in tool_intents and (
        _STRUCTURED_ID.search(text) or any(cue in text for cue in _STATE_CUES)
    ):
        return ComplexityResult(
            complexity=QueryComplexity.TOOL_REQUIRED,
            strategy=RetrievalStrategy.AGENT,
            confidence=0.9,
            rationale="structured_state_or_action",
        )
    # Domain nouns alone never force AGENT; static guidance stays in RAG.
    if _is_multi_topic(text):
        return ComplexityResult(
            complexity=QueryComplexity.MULTI_HOP,
            strategy=RetrievalStrategy.MULTI,
            confidence=0.82,
            rationale="cross_document_guidance",
        )
    return ComplexityResult(
        complexity=QueryComplexity.SINGLE_HOP,
        strategy=RetrievalStrategy.SINGLE,
        confidence=0.8,
        rationale="single_publicity_guidance",
    )


class AdaptiveRouter:
    def __init__(self, llm: LLMProvider) -> None:
        self._llm = llm

    async def route(self, query: str, intent: IntentResult) -> ComplexityResult:
        fallback = rule_based_complexity(query, intent)
        if is_review_guidance_query(query):
            return fallback
        if isinstance(self._llm, OfflineLLMProvider):
            return fallback
        try:
            response = await self._llm.generate(
                [
                    {"role": "system", "content": COMPLEXITY_SYSTEM},
                    {
                        "role": "user",
                        "content": COMPLEXITY_USER.format(
                            query=query,
                            intent=intent.label.value,
                            prompt_version=PROMPT_VERSION_COMPLEXITY,
                        ),
                    },
                ],
                temperature=0.0,
                max_tokens=256,
                response_format={"type": "json_object"},
            )
            parsed = parse_model(response.content, ComplexityResult)
            # Deterministic safety/transaction decisions override model drift.
            if fallback.strategy in {
                RetrievalStrategy.AGENT,
                RetrievalStrategy.REFUSE,
                RetrievalStrategy.DIRECT,
                RetrievalStrategy.MULTI,
            }:
                return fallback
            if parsed.strategy == RetrievalStrategy.AGENT and fallback.strategy != parsed.strategy:
                return fallback
            return parsed
        except (LLMProviderError, LLMOutputError):
            return fallback
