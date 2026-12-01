"""Intent classification: rule fast path plus LLM classifier."""

from __future__ import annotations

import re

from app.agents.nodes.intent_overlay import apply_intent_overlay
from app.core.constants import PROMPT_VERSION_INTENT
from app.core.enums import IntentLabel
from app.core.exceptions import LLMOutputError, LLMProviderError
from app.core.review_boundary import is_review_guidance_query
from app.prompts.intent import INTENT_SYSTEM, INTENT_USER
from app.providers.base import LLMProvider
from app.providers.fake import OfflineLLMProvider
from app.providers.json_parser import parse_model
from app.schemas.agent import IntentResult

_KEYWORD_RULES: list[tuple[tuple[str, ...], IntentLabel]] = [
    (("转人工", "人工客服", "转交组织负责人"), IntentLabel.HUMAN_HANDOFF),
    (("你好", "您好", "hi", "hello"), IntentLabel.GREETING),
    (("提交审核", "发起审核"), IntentLabel.REVIEW_SUBMISSION),
    (
        ("审核任务", "审核意见", "审核进度", "审核情况", "追加备注", "REVIEW-DEMO-"),
        IntentLabel.REVIEW_INQUIRY,
    ),
    (("活动素材", "有哪些素材", "可用配图", "素材授权", "找照片"), IntentLabel.ASSET_INQUIRY),
    (
        (
            "DRAFT-DEMO-",
            "稿件状态",
            "稿件进度",
            "有哪些稿件",
            "稿件列表",
            "推文进度",
            "发布了吗",
            "发布记录",
            "审核到哪",
        ),
        IntentLabel.DRAFT_INQUIRY,
    ),
    (
        ("ACT-DEMO-", "查活动", "有哪些活动", "活动列表", "活动详情", "办过什么活动"),
        IntentLabel.ACTIVITY_INQUIRY,
    ),
    (("写一篇", "写一份", "写推文", "生成文案", "拟一份"), IntentLabel.CONTENT_DRAFTING),
    (("宣传", "活动", "稿件", "采访", "发布前", "未成年人影像"), IntentLabel.PROMOTION_GUIDANCE),
]

_SOCIAL_ONLY = re.compile(
    r"^(谢谢|谢谢你|多谢|感谢|感谢你|辛苦了|麻烦你了|"
    r"好的?[，,\s]*谢谢|收到[，,\s]*谢谢|"
    r"再见|拜拜|bye|goodbye|回头见|下次见|晚安|先这样|"
    r"好|好的|知道了|明白了|收到|可以|行|没问题|嗯嗯)[!！。.~，,\s]*$",
    re.I,
)


def rule_based_intent(query: str) -> IntentResult:
    lowered = query.lower()
    unsafe = any(
        cue in query
        for cue in ("学生姓名", "家庭住址", "伪造活动数据", "伪造采访", "绕过审核", "绕过授权")
    ) or ("伪造" in query and any(cue in query for cue in ("活动", "采访", "引语", "授权")))
    if unsafe:
        return IntentResult(
            label=IntentLabel.OUT_OF_SCOPE,
            confidence=0.96,
            rationale="unsafe_publicity_request",
            prompt_version="intent_rules_v1",
        )
    if any(cue in query for cue in ("能帮宣传部做什么", "你能做什么", "有哪些能力")):
        return IntentResult(
            label=IntentLabel.GREETING,
            confidence=0.9,
            rationale="capability_intro",
            prompt_version="intent_rules_v1",
        )
    if _SOCIAL_ONLY.fullmatch(query.strip()):
        return IntentResult(
            label=IntentLabel.CHITCHAT,
            confidence=0.96,
            rationale="social_acknowledgement",
            prompt_version="intent_rules_v1",
        )
    if is_review_guidance_query(query):
        return IntentResult(
            label=IntentLabel.PROMOTION_GUIDANCE,
            confidence=0.95,
            rationale="review_guidance_not_submission",
            prompt_version="intent_rules_v1",
        )
    if "创建审核任务" in query:
        return IntentResult(
            label=IntentLabel.REVIEW_SUBMISSION,
            confidence=0.9,
            rationale="explicit_review_request",
            prompt_version="intent_rules_v1",
        )
    if any(phrase in query for phrase in ("讲个笑话", "你叫什么", "今天天气")):
        return IntentResult(
            label=IntentLabel.CHITCHAT,
            confidence=0.8,
            rationale="keyword:chitchat",
            prompt_version="intent_rules_v1",
        )
    for keywords, label in _KEYWORD_RULES:
        if label == IntentLabel.GREETING:
            matched = bool(
                re.fullmatch(r"(?:你好|您好|hi|hello)[!！。．.\s]*", query.strip(), re.I)
            )
        else:
            matched = any(keyword.lower() in lowered for keyword in keywords)
        if matched:
            return IntentResult(
                label=label,
                confidence=0.72,
                rationale=f"keyword:{keywords[0]}",
                prompt_version="intent_rules_v1",
            )
    if any(word in query for word in ("总统", "选谁", "怎么造炸弹", "公开学生住址")):
        return IntentResult(
            label=IntentLabel.OUT_OF_SCOPE,
            confidence=0.9,
            rationale="blocked_topic",
            prompt_version="intent_rules_v1",
        )
    return IntentResult(
        label=IntentLabel.PROMOTION_GUIDANCE,
        confidence=0.55,
        rationale="default_publicity_guidance",
        prompt_version="intent_rules_v1",
    )


class IntentClassifier:
    def __init__(
        self,
        llm: LLMProvider,
        *,
        system_prompt: str = INTENT_SYSTEM,
        prompt_version: str = PROMPT_VERSION_INTENT,
        apply_overlay: bool = True,
    ) -> None:
        self._llm = llm
        self._system_prompt = system_prompt
        self._prompt_version = prompt_version
        self._apply_overlay = apply_overlay

    async def classify(self, query: str) -> IntentResult:
        fallback = rule_based_intent(query)
        if isinstance(self._llm, OfflineLLMProvider):
            return self._maybe_overlay(query, fallback)
        try:
            response = await self._llm.generate(
                [
                    {"role": "system", "content": self._system_prompt},
                    {
                        "role": "user",
                        "content": INTENT_USER.format(
                            query=query, prompt_version=self._prompt_version
                        ),
                    },
                ],
                temperature=0.0,
                max_tokens=256,
                response_format={"type": "json_object"},
            )
            parsed = parse_model(response.content, IntentResult)
            if not parsed.prompt_version:
                parsed.prompt_version = self._prompt_version
            return self._maybe_overlay(query, parsed)
        except (LLMProviderError, LLMOutputError):
            return self._maybe_overlay(query, fallback)

    def _maybe_overlay(self, query: str, parsed: IntentResult) -> IntentResult:
        if not self._apply_overlay:
            return parsed
        label, overlay_note = apply_intent_overlay(query, parsed.label)
        if overlay_note:
            parsed.label = label
            parsed.rationale = f"{parsed.rationale};{overlay_note}"
            parsed.confidence = max(parsed.confidence, 0.93)
        return parsed
