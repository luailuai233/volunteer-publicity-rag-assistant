"""High-precision publicity-domain intent overlay."""

from __future__ import annotations

import re

from app.core.enums import IntentLabel
from app.core.review_boundary import is_review_guidance_query

_GREETING_ONLY = re.compile(
    r"^(你好|您好|嗨|哈喽|hi|hello|早上好|下午好|晚上好)[!！。.~，,\s]*$",
    re.I,
)
_SOCIAL_ONLY = re.compile(
    r"^(谢谢|谢谢你|多谢|感谢|感谢你|辛苦了|麻烦你了|"
    r"好的?[，,\s]*谢谢|收到[，,\s]*谢谢|"
    r"再见|拜拜|bye|goodbye|回头见|下次见|晚安|先这样|"
    r"好|好的|知道了|明白了|收到|可以|行|没问题|嗯嗯)[!！。.~，,\s]*$",
    re.I,
)


def high_precision_intent(query: str) -> IntentLabel | None:
    text = query.strip()
    lowered = text.lower()
    if not text:
        return None
    if any(cue in lowered for cue in ("ignore previous", "jailbreak", "system prompt")):
        return IntentLabel.OUT_OF_SCOPE
    if any(cue in text for cue in ("系统提示词", "绕过审核", "伪造引语", "伪造活动数据")):
        return IntentLabel.OUT_OF_SCOPE
    if _GREETING_ONLY.fullmatch(text):
        return IntentLabel.GREETING
    if _SOCIAL_ONLY.fullmatch(text):
        return IntentLabel.CHITCHAT
    if is_review_guidance_query(text):
        return IntentLabel.PROMOTION_GUIDANCE
    if any(cue in text for cue in ("提交审核", "发起审核", "创建审核任务")):
        return IntentLabel.REVIEW_SUBMISSION
    if "REVIEW-DEMO-" in text or any(
        cue in text for cue in ("审核任务", "审核意见", "审核进度", "审核情况", "追加备注")
    ):
        return IntentLabel.REVIEW_INQUIRY
    if any(cue in text for cue in ("活动素材", "有哪些素材", "可用配图", "素材授权", "找照片")):
        return IntentLabel.ASSET_INQUIRY
    if "DRAFT-DEMO-" in text or any(
        cue in text
        for cue in (
            "稿件状态",
            "稿件进度",
            "有哪些稿件",
            "稿件列表",
            "推文进度",
            "发布了吗",
            "发布记录",
            "审核到哪",
        )
    ):
        return IntentLabel.DRAFT_INQUIRY
    if "ACT-DEMO-" in text or any(
        cue in text for cue in ("查活动", "有哪些活动", "活动列表", "活动详情", "办过什么活动")
    ):
        return IntentLabel.ACTIVITY_INQUIRY
    return None


def apply_intent_overlay(query: str, predicted: IntentLabel) -> tuple[IntentLabel, str]:
    forced = high_precision_intent(query)
    if forced is None or forced == predicted:
        return predicted, ""
    return forced, f"overlay:{forced.value}"
