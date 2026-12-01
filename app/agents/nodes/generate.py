"""Answer generation and refusal nodes."""

from __future__ import annotations

import json
import time

from pydantic import BaseModel, Field

from app.agents.state import AgentState
from app.core.enums import RetrievalStrategy
from app.core.exceptions import LLMOutputError, LLMProviderError
from app.prompts.answer import ANSWER_SYSTEM, ANSWER_USER
from app.providers.base import LLMProvider
from app.providers.fake import OfflineLLMProvider
from app.providers.json_parser import parse_model
from app.schemas.common import LatencyBreakdown, TokenUsage
from app.schemas.retrieval import Citation


class AnswerPayload(BaseModel):
    answer: str
    citation_chunk_ids: list[str] = Field(default_factory=list)
    refused: bool = False


async def generate_node(state: AgentState, llm: LLMProvider) -> dict:
    started = time.perf_counter()
    chunks = state.get("retrieved_chunks") or []
    tools = state.get("tool_results") or []
    if tools and all(not tool.success for tool in tools):
        errors = "；".join(tool.error or "查询失败" for tool in tools)
        return {
            "final_answer": f"未能查到对应的演示业务记录：{errors}",
            "citations": [],
        }
    pending = state.get("pending_action")
    if (state.get("extra") or {}).get("missing_business_id"):
        return {"final_answer": "请提供要处理的 DRAFT-DEMO 或 REVIEW-DEMO 编号。", "citations": []}
    if pending:
        answer = pending.summary
        latency = state.get("latency") or LatencyBreakdown()
        latency.llm_ms = (time.perf_counter() - started) * 1000
        return {
            "final_answer": answer,
            "citations": [],
            "refused": False,
            "latency": latency,
        }
    strategy = state.get("strategy") or RetrievalStrategy.DIRECT
    if strategy == RetrievalStrategy.DIRECT:
        latency = state.get("latency") or LatencyBreakdown()
        latency.llm_ms = (time.perf_counter() - started) * 1000
        return {
            "final_answer": _offline_direct_answer(state.get("user_query") or ""),
            "citations": [],
            "refused": False,
            "latency": latency,
        }
    evidence = (
        "\n\n".join(f"[{c.chunk_id}] {c.title}\n{c.content}" for c in chunks[:6]) or "(无检索结果)"
    )
    tool_text = json.dumps([t.model_dump() for t in tools], ensure_ascii=False) if tools else "(无)"
    intent = state.get("intent")
    if isinstance(llm, OfflineLLMProvider):
        answer, citation_ids = _offline_answer(state)
        citations = [
            Citation(
                document_id=chunk.document_id,
                title=chunk.title,
                chunk_id=chunk.chunk_id,
                section=chunk.section,
            )
            for chunk in chunks
            if chunk.chunk_id in citation_ids
        ]
        return {"final_answer": answer, "citations": citations, "refused": False}
    messages = [
        {"role": "system", "content": ANSWER_SYSTEM},
        {
            "role": "user",
            "content": ANSWER_USER.format(
                query=state["user_query"],
                intent=intent.label.value if intent else "unknown",
                strategy=strategy.value,
                evidence=evidence,
                tool_results=tool_text,
            ),
        },
    ]
    try:
        response = await llm.generate(
            messages,
            temperature=0.2,
            max_tokens=1800,
            response_format={"type": "json_object"},
        )
        payload = parse_model(response.content, AnswerPayload)
        usage = response.usage
    except (LLMProviderError, LLMOutputError):
        payload = AnswerPayload(
            answer=_extractive_fallback(state["user_query"], evidence, tool_text),
            citation_chunk_ids=[chunks[0].chunk_id] if chunks else [],
        )
        usage = TokenUsage()
    citations = [
        Citation(
            document_id=chunk.document_id,
            title=chunk.title,
            chunk_id=chunk.chunk_id,
            section=chunk.section,
        )
        for chunk in chunks
        if chunk.chunk_id in set(payload.citation_chunk_ids)
    ]
    latency = state.get("latency") or LatencyBreakdown()
    latency.llm_ms = (time.perf_counter() - started) * 1000
    prev_usage = state.get("token_usage") or TokenUsage()
    merged = TokenUsage(
        prompt_tokens=prev_usage.prompt_tokens + usage.prompt_tokens,
        completion_tokens=prev_usage.completion_tokens + usage.completion_tokens,
        total_tokens=prev_usage.total_tokens + usage.total_tokens,
    )
    return {
        "final_answer": payload.answer,
        "citations": citations,
        "refused": payload.refused,
        "latency": latency,
        "token_usage": merged,
    }


async def refuse_node(state: AgentState) -> dict:
    return {
        "final_answer": state.get("final_answer")
        or "我不能协助披露敏感个人信息、伪造事实或绕过授权与审核。可以改为提供脱敏方案、核查清单或合规文案框架。",
        "refused": True,
        "citations": [],
    }


def _extractive_fallback(query: str, evidence: str, tool_text: str) -> str:
    if evidence and evidence != "(无检索结果)":
        snippet = evidence.split("\n", 1)[-1][:240].strip()
        return f"暂时无法生成完整答复。相关资料节选：\n\n> {snippet}\n\n请以原文为准。"
    if tool_text and tool_text != "(无)":
        return "已查询到系统数据，但暂时无法可靠地整理答复。请稍后重试或转人工。"
    return "暂时无法基于现有信息给出可靠答复，请补充相关信息或转人工。"


def _offline_answer(state: AgentState) -> tuple[str, set[str]]:
    """Use only retrieved text or whitelisted tool fields when no LLM is configured."""
    strategy = state.get("strategy")
    if strategy == RetrievalStrategy.DIRECT:
        return _offline_direct_answer(state.get("user_query") or ""), set()

    for result in reversed(state.get("tool_results") or []):
        if not result.success:
            continue
        data = result.output
        if result.name == "get_draft_status":
            draft = data.get("draft") or {}
            tasks = data.get("review_tasks") or []
            latest = tasks[-1] if tasks else {}
            checks = "、".join(draft.get("pending_checks") or []) or "无"
            review = (
                f"；审核任务 {latest.get('review_id')} 状态 {latest.get('status')}"
                if latest
                else "；暂无审核任务"
            )
            return (
                f"演示数据：稿件 {draft.get('draft_id')} 当前状态为 {draft.get('status')}，版本 {draft.get('version')}；待核验项：{checks}{review}。",
                set(),
            )
        if result.name == "get_publication_record":
            records = data.get("publication_records") or []
            if not records:
                return "演示数据：未找到该稿件的发布记录，不能据此声称已发布。", set()
            record = records[-1]
            return (
                f"演示数据：稿件 {record.get('draft_id')} 的发布状态为 {record.get('status')}，发布时间 {record.get('published_at')}；平台指标也是虚构演示值。",
                set(),
            )
        if result.name == "create_review_request":
            task = data.get("review_task") or {}
            return (
                f"已在本地演示数据中创建审核任务 {task.get('review_id')}，状态 {task.get('status')}。未联系真实负责人或外部审批系统。",
                set(),
            )
        if result.name == "add_review_comment":
            comment = data.get("comment") or {}
            return (
                f"已向演示审核任务 {comment.get('review_id')} 追加备注“{comment.get('text')}”。审核结论和发布状态均未改变。",
                set(),
            )
        if result.name in {
            "search_activities",
            "get_activity_detail",
            "list_drafts",
            "list_review_tasks",
            "get_review_task_detail",
            "list_activity_assets",
        }:
            return _format_demo_tool_result(result.name, data), set()
        if result.name == "search_knowledge":
            found = data.get("chunks") or []
            if found and isinstance(found[0], dict):
                item = found[0]
                title = str(item.get("title") or "相关宣传资料")
                excerpt = str(item.get("content") or "").strip()[:260]
                return (
                    f"根据演示知识库检索到《{title}》中的相关原文：\n\n> {excerpt}",
                    set(),
                )

    chunks = state.get("retrieved_chunks") or []
    if chunks:
        selected = chunks[:5] if strategy == RetrievalStrategy.MULTI else chunks[:1]
        blocks = [f"### {chunk.title}\n\n> {chunk.content.strip()[:260]}" for chunk in selected]
        return (
            "根据演示知识库检索到以下相关原文要点；未对资料中没有明确说明的事项作推断：\n\n"
            + "\n\n".join(blocks),
            {chunk.chunk_id for chunk in selected},
        )
    return (
        "当前无法可靠回答。请补充可核验事实，或联系组织指定负责人确认。",
        set(),
    )


def _offline_direct_answer(query: str) -> str:
    text = query.strip().lower()
    if any(cue in text for cue in ("再见", "拜拜", "bye", "goodbye", "回头见", "下次见", "晚安")):
        return "再见，需要继续处理宣传规范、活动素材或演示业务状态时，随时来找我。"
    if any(cue in text for cue in ("谢谢", "多谢", "感谢", "辛苦了", "麻烦你了")):
        return "不客气。后续如果需要核查宣传事实、整理素材清单或查询演示业务状态，我可以继续协助。"
    if text in {"好", "好的", "知道了", "明白了", "收到", "可以", "行", "没问题", "嗯嗯"}:
        return "好的，收到。"
    return (
        "你好！我是支教团宣传与活动运营助手。我可以检索宣传规范、综合多份资料，"
        "也能查询本地虚构的活动、稿件、审核、素材和发布状态。\n\n"
        "你可以直接试试：\n\n"
        "- 活动报道发布前需要核查哪些事实？\n"
        "- 策划一场阅读活动的宣传，要综合准备哪些文案和素材？未成年人影像怎么处理？\n"
        "- DRAFT-DEMO-001 的稿件审核到哪一步了？\n"
        "- 把 DRAFT-DEMO-001 提交审核。（执行前会要求确认）"
    )


def _format_demo_tool_result(tool_name: str, data: dict) -> str:
    """Turn deterministic read-tool output into a compact Chinese summary."""
    prefix = "以下是本地虚构演示数据，不代表真实支教团、学校或审批系统。"
    if tool_name == "search_activities":
        activities = data.get("activities") or []
        if not activities:
            return f"{prefix}\n\n没有找到匹配的活动。"
        lines = [
            f"- {row.get('activity_id')}｜{row.get('name')}｜{row.get('date')}｜状态：{row.get('status')}"
            for row in activities[:8]
        ]
        return f"{prefix}\n\n找到 {len(activities)} 个活动：\n" + "\n".join(lines)
    if tool_name == "get_activity_detail":
        row = data.get("activity") or {}
        return (
            f"{prefix}\n\n活动 {row.get('activity_id')}：{row.get('name')}\n"
            f"- 日期：{row.get('date')}\n- 状态：{row.get('status')}\n"
            f"- 合作方：{row.get('partner_name')}\n- 活动简介：{row.get('summary')}\n"
            f"- 参与人数：{row.get('participant_count')}（{row.get('participant_count_definition')}）"
        )
    if tool_name == "list_drafts":
        drafts = data.get("drafts") or []
        if not drafts:
            return f"{prefix}\n\n没有找到符合条件的稿件。"
        lines = [
            f"- {row.get('draft_id')}｜{row.get('title')}｜状态：{row.get('status')}｜版本：{row.get('version')}"
            for row in drafts[:8]
        ]
        return f"{prefix}\n\n找到 {len(drafts)} 篇稿件：\n" + "\n".join(lines)
    if tool_name == "list_review_tasks":
        tasks = data.get("review_tasks") or []
        if not tasks:
            return f"{prefix}\n\n没有找到符合条件的审核任务。"
        lines = [
            f"- {row.get('review_id')}｜稿件：{row.get('draft_id')}｜状态：{row.get('status')}｜类型：{row.get('review_type')}"
            for row in tasks[:8]
        ]
        return f"{prefix}\n\n找到 {len(tasks)} 个审核任务：\n" + "\n".join(lines)
    if tool_name == "get_review_task_detail":
        task = data.get("review_task") or {}
        notes = "；".join(task.get("review_notes") or []) or "无"
        comments = data.get("comments") or []
        comment_lines = [f"- {row.get('text')}" for row in comments[:8]] or ["- 暂无追加备注"]
        return (
            f"{prefix}\n\n审核任务 {task.get('review_id')}\n"
            f"- 稿件：{task.get('draft_id')}\n- 状态：{task.get('status')}\n"
            f"- 审核角色：{task.get('assigned_role')}\n- 审核关注项：{notes}\n"
            "- 追加备注：\n" + "\n".join(comment_lines)
        )
    if tool_name == "list_activity_assets":
        assets = data.get("assets") or []
        if not assets:
            return f"{prefix}\n\n没有找到该活动的素材元数据。"
        lines = [
            f"- {row.get('asset_id')}｜{row.get('description')}｜授权状态：{row.get('authorization_status')}｜可识别人像：{'是' if row.get('identifiable_people') else '否'}"
            for row in assets[:8]
        ]
        return f"{prefix}\n\n找到 {len(assets)} 条素材元数据（不包含实际媒体文件）：\n" + "\n".join(
            lines
        )
    return f"{prefix}\n\n已完成查询。"
