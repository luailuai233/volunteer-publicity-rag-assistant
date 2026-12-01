"""Planner that maps publicity intents and skills to registered tools."""

from __future__ import annotations

import re

from app.agents.state import AgentState
from app.core.exceptions import LLMOutputError, LLMProviderError
from app.core.ids import new_id
from app.core.review_boundary import is_review_guidance_query
from app.prompts.planner import PLANNER_SYSTEM, PLANNER_USER
from app.providers.base import LLMProvider
from app.providers.fake import OfflineLLMProvider
from app.providers.json_parser import parse_model
from app.schemas.agent import AgentPlan, PlanStep
from app.schemas.chat import ActionProposal
from app.skills.loader import match_skill
from app.tools.permissions import WRITE_RISKS
from app.tools.registry import ToolRegistry

_DRAFT_RE = re.compile(r"\bDRAFT-DEMO-[A-Z0-9-]+\b", re.I)
_REVIEW_RE = re.compile(r"\bREVIEW-DEMO-[A-Z0-9-]+\b", re.I)
_ACTIVITY_RE = re.compile(r"\bACT-DEMO-[A-Z0-9-]+\b", re.I)
_COMMENT_RE = re.compile(r"追加备注\s*[：:]?\s*[“\"]?(.+?)[”\"]?[。.]?$", re.S)
_ALWAYS_AVAILABLE = ("search_knowledge", "escalate_to_human")


class Planner:
    def __init__(self, llm: LLMProvider, registry: ToolRegistry) -> None:
        self._llm = llm
        self._registry = registry

    def _tool_catalog(self, allowed: set[str] | None = None) -> str:
        return (
            "\n".join(
                f"- {tool.name}: {tool.description} [{tool.risk.value}]"
                for tool in self._registry.all()
                if allowed is None or tool.name in allowed
            )
            or "- (no tools)"
        )

    async def create_plan(self, query: str, intent_label: str, summary: str) -> AgentPlan:
        skill = match_skill(query, intent_label)
        allowed = _allowed_tools(skill, self._registry)
        if isinstance(self._llm, OfflineLLMProvider):
            if skill:
                return skill_to_plan(skill, query, self._registry)
            return _knowledge_fallback(query, self._registry)
        try:
            response = await self._llm.generate(
                [
                    {
                        "role": "system",
                        "content": PLANNER_SYSTEM.format(
                            tools=self._tool_catalog(allowed),
                            skill_context=_format_skill(skill),
                        ),
                    },
                    {
                        "role": "user",
                        "content": PLANNER_USER.format(
                            query=query, intent=intent_label, summary=summary or "无"
                        ),
                    },
                ],
                temperature=0.0,
                max_tokens=512,
                response_format={"type": "json_object"},
            )
            plan = _sanitize_plan(
                parse_model(response.content, AgentPlan), self._registry, allowed, query
            )
            plan = _remove_unrequested_writes(plan, query, self._registry)
            if plan.steps:
                if skill:
                    plan.rationale = f"skill:{skill['name']};{plan.rationale}"
                return plan
        except (LLMOutputError, LLMProviderError):
            pass
        return (
            skill_to_plan(skill, query, self._registry)
            if skill
            else _knowledge_fallback(query, self._registry)
        )


def _allowed_tools(skill: dict | None, registry: ToolRegistry) -> set[str] | None:
    if skill is None:
        return None
    names = set(registry.names())
    allowed = {name for name in skill.get("tools", []) if name in names}
    allowed.update(name for name in _ALWAYS_AVAILABLE if name in names)
    return allowed or None


def _format_skill(skill: dict | None) -> str:
    if skill is None:
        return "无（通用工具集）"
    steps = "、".join(skill.get("steps") or [])
    tools = ", ".join(skill.get("tools") or [])
    return f"{skill['name']}：{skill.get('description', '')}。步骤：{steps}。工具：{tools}"


def _sanitize_plan(
    plan: AgentPlan, registry: ToolRegistry, allowed: set[str] | None, query: str
) -> AgentPlan:
    names = set(registry.names())
    if allowed is not None:
        names &= allowed
    steps = []
    for step in plan.steps:
        if step.tool_name and step.tool_name not in names:
            continue
        arguments = dict(step.arguments)
        if step.tool_name == "search_activities":
            if _is_activity_list_query(query):
                arguments["query"] = ""
            else:
                arguments.setdefault("query", _tool_arguments("search_activities", query)["query"])
        id_target = {
            "get_activity_detail": ("activity_id", _ACTIVITY_RE),
            "list_activity_assets": ("activity_id", _ACTIVITY_RE),
            "list_drafts": ("activity_id", _ACTIVITY_RE),
            "get_draft_status": ("draft_id", _DRAFT_RE),
            "get_publication_record": ("draft_id", _DRAFT_RE),
            "list_review_tasks": ("draft_id", _DRAFT_RE),
            "get_review_task_detail": ("review_id", _REVIEW_RE),
            "create_review_request": ("draft_id", _DRAFT_RE),
            "add_review_comment": ("review_id", _REVIEW_RE),
        }.get(step.tool_name or "")
        if id_target:
            field, pattern = id_target
            explicit_ids = {match.upper() for match in pattern.findall(query)}
            if len(explicit_ids) == 1:
                # An ID written by the user takes precedence over an absent or
                # hallucinated model argument; the tool still validates it.
                arguments[field] = explicit_ids.pop()
        if step.tool_name == "create_review_request" and arguments.get("draft_id"):
            arguments.setdefault("review_type", "pre_publish_review")
            arguments.setdefault("note", "")
        if step.tool_name == "add_review_comment":
            comment_match = _COMMENT_RE.search(query)
            if comment_match:
                arguments["comment"] = comment_match.group(1).strip()
        if step.tool_name == "list_review_tasks":
            status = arguments.get("status")
            if isinstance(status, str):
                arguments["status"] = {
                    "待处理": "pending",
                    "待审核": "pending",
                    "审核中": "pending",
                    "已通过": "approved",
                    "通过": "approved",
                    "已驳回": "rejected",
                    "驳回": "rejected",
                }.get(status, status)
            if "待处理" in query or "待审核" in query:
                arguments["status"] = "pending"
        steps.append(step.model_copy(update={"arguments": arguments}))
    return AgentPlan(steps=steps[:6], rationale=plan.rationale)


def _is_activity_list_query(query: str) -> bool:
    return any(
        cue in query
        for cue in ("有哪些活动", "有什么活动", "活动列表", "所有活动", "全部活动", "办过什么活动")
    )


def _remove_unrequested_writes(plan: AgentPlan, query: str, registry: ToolRegistry) -> AgentPlan:
    steps = [
        step
        for step in plan.steps
        if not step.tool_name
        or registry.get(step.tool_name).risk not in WRITE_RISKS
        or _explicit_write_request(query, step.tool_name)
    ]
    return plan.model_copy(update={"steps": steps})


def skill_to_plan(skill: dict, query: str, registry: ToolRegistry) -> AgentPlan:
    """Safe deterministic fallback: select one minimal tool, never all Skill tools."""
    name = str(skill.get("name") or "")
    tool_name: str | None = None
    if name == "draft_tracking":
        tool_name = (
            "get_publication_record"
            if "发布" in query
            else ("get_draft_status" if _DRAFT_RE.search(query) else "list_drafts")
        )
    elif name == "review_handling":
        if _explicit_write_request(query, "create_review_request"):
            tool_name = "create_review_request"
        elif _explicit_write_request(query, "add_review_comment"):
            tool_name = "add_review_comment"
        elif _REVIEW_RE.search(query):
            tool_name = "get_review_task_detail"
        elif _DRAFT_RE.search(query):
            tool_name = "list_review_tasks"
        else:
            tool_name = "list_review_tasks"
    elif name == "asset_lookup":
        tool_name = "list_activity_assets" if _ACTIVITY_RE.search(query) else "search_activities"
    elif name == "activity_lookup":
        tool_name = "get_activity_detail" if _ACTIVITY_RE.search(query) else "search_activities"

    if tool_name and tool_name in registry.names():
        return AgentPlan(
            steps=[
                PlanStep(
                    step_id=1,
                    goal=name,
                    tool_name=tool_name,
                    arguments=_tool_arguments(tool_name, query),
                )
            ],
            rationale=f"skill:{name};safe_fallback",
        )
    return _knowledge_fallback(query, registry)


def _match(pattern: re.Pattern[str], query: str) -> str | None:
    found = pattern.search(query)
    return found.group(0).upper() if found else None


def _tool_arguments(tool_name: str, query: str) -> dict:
    if tool_name == "search_knowledge":
        return {"query": query[:200]}
    if tool_name == "search_activities":
        if _is_activity_list_query(query):
            return {"query": ""}
        cleaned = re.sub(r"(查一下|查询|查活动|活动详情)", "", query).strip(" ，。?")
        return {"query": cleaned[:100] or query[:100]}
    if tool_name in {"get_activity_detail", "list_activity_assets"}:
        activity_id = _match(_ACTIVITY_RE, query)
        return {"activity_id": activity_id} if activity_id else {}
    if tool_name == "list_drafts":
        activity_id = _match(_ACTIVITY_RE, query)
        return {"activity_id": activity_id} if activity_id else {}
    if tool_name in {"get_draft_status", "get_publication_record"}:
        draft_id = _match(_DRAFT_RE, query)
        return {"draft_id": draft_id} if draft_id else {}
    if tool_name == "list_review_tasks":
        draft_id = _match(_DRAFT_RE, query)
        arguments = {"draft_id": draft_id} if draft_id else {}
        if any(cue in query for cue in ("待处理", "待审核")):
            arguments["status"] = "pending"
        return arguments
    if tool_name == "get_review_task_detail":
        review_id = _match(_REVIEW_RE, query)
        return {"review_id": review_id} if review_id else {}
    if tool_name == "create_review_request":
        draft_id = _match(_DRAFT_RE, query)
        return (
            {
                "draft_id": draft_id,
                "review_type": "pre_publish_review",
                "note": "",
            }
            if draft_id
            else {}
        )
    if tool_name == "add_review_comment":
        review_id = _match(_REVIEW_RE, query)
        comment_match = _COMMENT_RE.search(query)
        comment = comment_match.group(1).strip() if comment_match else ""
        return {"review_id": review_id, "comment": comment} if review_id else {}
    return {}


def _knowledge_fallback(query: str, registry: ToolRegistry) -> AgentPlan:
    if "search_knowledge" not in registry.names():
        return AgentPlan(steps=[], rationale="empty")
    return AgentPlan(
        steps=[
            PlanStep(
                step_id=1,
                goal="publicity guidance lookup",
                tool_name="search_knowledge",
                arguments={"query": query},
                needs_retrieval=True,
            )
        ],
        rationale="fallback_knowledge",
    )


async def planner_node(state: AgentState, planner: Planner) -> dict:
    confirmed = state.get("confirmed_action")
    if confirmed is not None:
        return {
            "plan": AgentPlan(
                steps=[
                    PlanStep(
                        step_id=1,
                        goal="confirmed action",
                        tool_name=confirmed.tool_name,
                        arguments=confirmed.arguments,
                    )
                ],
                rationale="confirmed_action",
            ),
            "pending_action": None,
        }
    intent = state.get("intent")
    plan = await planner.create_plan(
        state["user_query"],
        intent.label.value if intent else "promotion_guidance",
        state.get("summary") or "",
    )
    plan = _remove_unrequested_writes(plan, state["user_query"], planner._registry)
    missing_required = any(
        step.tool_name in {"create_review_request", "add_review_comment"} and not step.arguments
        for step in plan.steps
    )
    if missing_required:
        return {
            "plan": plan.model_copy(update={"steps": []}),
            "extra": {"missing_business_id": True},
        }

    pending = None
    for step in plan.steps:
        if not step.tool_name:
            continue
        tool = planner._registry.get(step.tool_name)
        if tool.risk in WRITE_RISKS and not state.get("confirm_action_id"):
            pending = ActionProposal(
                action_id=new_id("act_"),
                tool_name=tool.name,
                arguments=step.arguments,
                risk=tool.risk,
                summary=_action_summary(tool.name, step.arguments),
            )
            break
    return {"plan": plan, "pending_action": pending}


def _explicit_write_request(query: str, tool_name: str) -> bool:
    if is_review_guidance_query(query):
        return False
    if any(cue in query for cue in ("规则", "条件", "怎么", "需要什么", "前有什么", "可以吗")):
        return False
    if tool_name == "create_review_request":
        return any(cue in query for cue in ("提交审核", "发起审核", "创建审核任务"))
    if tool_name == "add_review_comment":
        return any(cue in query for cue in ("追加备注", "添加备注", "补充备注"))
    return False


def _action_summary(tool_name: str, arguments: dict) -> str:
    if tool_name == "create_review_request":
        return (
            f"确认后将为演示稿件 {arguments.get('draft_id', '')} 创建"
            f" {arguments.get('review_type', '')} 审核任务；不会联系真实负责人。"
        )
    if tool_name == "add_review_comment":
        return (
            f"确认后将向演示审核任务 {arguments.get('review_id', '')} 追加备注："
            f"{arguments.get('comment', '')}。该操作不会批准稿件或发布内容。"
        )
    return "确认后将执行本地演示写操作。"
