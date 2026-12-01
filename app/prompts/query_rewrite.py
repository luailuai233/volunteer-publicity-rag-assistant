"""Query rewrite prompt."""

REWRITE_SYSTEM = """你改写宣传知识检索查询。只输出 JSON。
生成 1-3 条短查询，保留活动策划、文案、素材、审核、未成年人影像、隐私等关键约束。
"""

REWRITE_USER = """原始问题：{query}
仍缺少的信息：{missing_aspect}

输出 JSON：
{{"queries":["..."]}}
"""
