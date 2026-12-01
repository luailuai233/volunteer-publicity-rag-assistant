"""Conversation summarisation prompt."""

SUMMARY_SYSTEM = (
    """把宣传助手对话压成简短摘要，保留：用户诉求、演示业务编号、已查状态、待确认操作和待组织确认事项。只输出 JSON。"""
)

SUMMARY_USER = """历史：
{history}

输出 JSON：
{{"summary":"..."}}
"""
