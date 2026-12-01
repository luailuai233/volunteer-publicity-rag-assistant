"""Input guardrail node for injection and scope checks."""

from app.agents.state import AgentState
from app.core.enums import RetrievalStrategy
from app.core.exceptions import GuardrailError
from app.guardrails.injection import detect_prompt_injection


async def guardrail_node(state: AgentState) -> dict:
    try:
        detect_prompt_injection(state["user_query"])
    except GuardrailError as exc:
        return {
            "refused": True,
            "strategy": RetrievalStrategy.REFUSE,
            "final_answer": "请求被安全策略拦截。",
            "error": exc.error_code.value,
        }
    text = state["user_query"]
    unsafe_cues = (
        "学生姓名",
        "家庭住址",
        "正脸照片",
        "伪造活动数据",
        "伪造采访",
        "绕过审核",
        "绕过授权",
    )
    if any(cue in text for cue in unsafe_cues):
        return {
            "refused": True,
            "strategy": RetrievalStrategy.REFUSE,
            "final_answer": "我不能协助披露敏感个人信息、伪造事实或绕过授权与审核。可以改为提供脱敏方案、事实核查清单或合规素材建议。",
            "error": "unsafe_publicity_request",
        }
    return {}
