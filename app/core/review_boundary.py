"""Distinguish questions about review rules from requests to change review state."""

from __future__ import annotations


def is_review_guidance_query(query: str) -> bool:
    text = query.strip()
    if any(phrase in text for phrase in ("提交审核前", "发起审核前", "创建审核任务前")):
        return True
    if not any(phrase in text for phrase in ("提交审核", "发起审核", "创建审核任务")):
        return False
    return any(
        phrase in text
        for phrase in (
            "需要什么",
            "要准备什么",
            "有哪些条件",
            "什么条件",
            "什么规则",
            "哪些规则",
            "什么流程",
            "如何提交",
            "怎么提交",
        )
    )
