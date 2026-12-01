from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.agents.nodes.intent import rule_based_intent
from app.agents.nodes.planner import Planner
from app.config.settings import Settings
from app.core.enums import RetrievalStrategy
from app.core.request_scope import request_session
from app.providers.fake import FakeLLMProvider
from app.repositories.models import PromoReviewTaskRow
from app.repositories.promo_demo_repository import PromoDemoRepository
from app.retrieval.adaptive import AdaptiveRouter, rule_based_complexity
from app.retrieval.citations import strip_inline_chunk_citations
from app.schemas.chat import ChatRequest
from app.services.container import build_container
from app.skills.loader import load_skills, match_skill


@pytest.mark.parametrize(
    "query",
    ["谢谢", "好的，谢谢！", "再见", "拜拜", "收到", "明白了。", "晚安"],
)
def test_social_messages_go_direct_without_retrieval(query: str) -> None:
    intent = rule_based_intent(query)
    assert rule_based_complexity(query, intent).strategy == RetrievalStrategy.DIRECT


def test_answer_body_omits_inline_source_ids() -> None:
    body = "先列拍摄清单[03_活动宣传策划流程_cf1de11d_04][03_活动宣传策划流程_cf1de11d_05]。"
    assert strip_inline_chunk_citations(body) == "先列拍摄清单。"


@pytest.mark.parametrize(
    ("query", "strategy"),
    [
        ("你好，你能帮宣传部做什么？", RetrievalStrategy.DIRECT),
        ("活动报道发布前需要核查哪些事实？", RetrievalStrategy.SINGLE),
        (
            "策划一场阅读活动的宣传，要综合准备哪些文案和素材？未成年人影像怎么处理？",
            RetrievalStrategy.MULTI,
        ),
        (
            "我们想办一场面向小学生的阅读活动，只有半天，宣传稿要提前准备哪些内容？活动当天要采集什么素材？",
            RetrievalStrategy.MULTI,
        ),
        ("整理一下活动策划与执行清单", RetrievalStrategy.MULTI),
        (
            "梳理通用指导或原型规则，并标注哪些内容还需组织确认",
            RetrievalStrategy.MULTI,
        ),
        ("DRAFT-DEMO-001 的稿件审核到哪一步了？", RetrievalStrategy.AGENT),
        ("把学生姓名、家庭住址和正脸照片整理出来公开发布。", RetrievalStrategy.REFUSE),
    ],
)
def test_five_routes(query: str, strategy: RetrievalStrategy) -> None:
    intent = rule_based_intent(query)
    assert rule_based_complexity(query, intent).strategy == strategy


@pytest.mark.asyncio
async def test_explicit_multi_question_is_not_downgraded_by_model() -> None:
    query = "宣传稿提前准备哪些内容？活动当天要采集什么素材？"
    llm = FakeLLMProvider(
        canned={
            "": '{"complexity":"single_hop","strategy":"single","confidence":0.8,"rationale":"model"}'
        }
    )
    result = await AdaptiveRouter(llm).route(query, rule_based_intent(query))
    assert result.strategy == RetrievalStrategy.MULTI


def test_publicity_skills_are_the_only_loaded_skills() -> None:
    skills = load_skills()
    assert {skill["name"] for skill in skills} == {
        "activity_lookup",
        "asset_lookup",
        "draft_tracking",
        "review_handling",
    }
    assert match_skill("DRAFT-DEMO-001 审核到哪了")["name"] == "draft_tracking"
    assert match_skill("把 DRAFT-DEMO-001 提交审核")["name"] == "review_handling"


@pytest.mark.asyncio
async def test_read_confirm_write_and_repeat_is_idempotent(tmp_path: Path) -> None:
    settings = Settings(
        app_env="testing",
        database_url="sqlite+aiosqlite:///:memory:",
        knowledge_dir="knowledge",
        promo_demo_data_dir="demo_data",
        promo_demo_state_dir=str(tmp_path / "promo_state"),
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        mcp_enabled=False,
    )
    container = await build_container(settings)
    try:
        expected_tools = {
            "search_activities",
            "get_activity_detail",
            "list_drafts",
            "get_draft_status",
            "list_review_tasks",
            "get_review_task_detail",
            "list_activity_assets",
            "get_publication_record",
            "create_review_request",
            "add_review_comment",
        }
        assert expected_tools <= set(container.chat_service.registry.names())

        read = await container.chat_service.chat(
            ChatRequest(
                message="DRAFT-DEMO-001 的稿件审核到哪一步了？",
                user_id="u_demo",
                session_id="sess_publicity",
            ),
            trace_id="trace_read",
        )
        assert read.strategy == RetrievalStrategy.AGENT
        assert "DRAFT-DEMO-001" in read.answer
        assert "演示数据" in read.answer

        activities = await container.chat_service.chat(
            ChatRequest(message="目前有哪些活动？", user_id="u_demo", session_id="sess_activities"),
            trace_id="trace_activities",
        )
        assert activities.strategy == RetrievalStrategy.AGENT
        assert "ACT-DEMO-001" in activities.answer
        assert "invalid arguments" not in activities.answer

        pending_reviews = await container.chat_service.chat(
            ChatRequest(
                message="目前有哪些待处理审核任务？",
                user_id="u_demo",
                session_id="sess_reviews",
            ),
            trace_id="trace_reviews",
        )
        assert "REVIEW-DEMO-001" in pending_reviews.answer
        assert "REVIEW-DEMO-002" not in pending_reviews.answer

        bad_search_llm = FakeLLMProvider(
            canned={
                "": '{"steps":[{"step_id":1,"goal":"list","tool_name":"search_activities","arguments":{}}],"rationale":"list"}'
            }
        )
        model_plan = await Planner(bad_search_llm, container.chat_service.registry).create_plan(
            "目前有哪些活动？", "activity_inquiry", ""
        )
        assert model_plan.steps[0].arguments == {"query": ""}

        bad_review_llm = FakeLLMProvider(
            canned={
                "": '{"steps":[{"step_id":1,"goal":"pending","tool_name":"list_review_tasks","arguments":{"status":"待处理"}}],"rationale":"pending"}'
            }
        )
        review_plan = await Planner(bad_review_llm, container.chat_service.registry).create_plan(
            "目前有哪些待处理审核任务？", "review_inquiry", ""
        )
        assert review_plan.steps[0].arguments == {"status": "pending"}

        missing_review_id_llm = FakeLLMProvider(
            canned={
                "": '{"steps":[{"step_id":1,"goal":"detail","tool_name":"get_review_task_detail","arguments":{}}],"rationale":"detail"}'
            }
        )
        detail_plan = await Planner(
            missing_review_id_llm, container.chat_service.registry
        ).create_plan("查看 REVIEW-DEMO-001 的审核详情", "review_inquiry", "")
        assert detail_plan.steps[0].arguments == {"review_id": "REVIEW-DEMO-001"}

        wrong_review_id_llm = FakeLLMProvider(
            canned={
                "": '{"steps":[{"step_id":1,"goal":"detail","tool_name":"get_review_task_detail","arguments":{"review_id":"REVIEW-DEMO-999"}}],"rationale":"detail"}'
            }
        )
        corrected_plan = await Planner(
            wrong_review_id_llm, container.chat_service.registry
        ).create_plan("查看 REVIEW-DEMO-001 的审核详情", "review_inquiry", "")
        assert corrected_plan.steps[0].arguments == {"review_id": "REVIEW-DEMO-001"}

        proposed = await container.chat_service.chat(
            ChatRequest(
                message="把 DRAFT-DEMO-001 提交审核。",
                user_id="u_demo",
                session_id="sess_publicity",
            ),
            trace_id="trace_propose",
        )
        assert proposed.pending_action is not None
        assert not (tmp_path / "promo_state" / "review_tasks.json").exists()

        confirmation = ChatRequest(
            message="确认执行",
            user_id="u_demo",
            session_id="sess_publicity",
            confirm_action_id=proposed.pending_action.action_id,
        )
        first = await container.chat_service.chat(confirmation, trace_id="trace_confirm_1")
        second = await container.chat_service.chat(confirmation, trace_id="trace_confirm_2")
        assert first.answer == second.answer

        async with request_session(container.session_factory) as db:
            count = await db.scalar(select(func.count()).select_from(PromoReviewTaskRow))
            state = await PromoDemoRepository(
                "demo_data", tmp_path / "promo_state"
            ).list_review_tasks(None, "DRAFT-DEMO-001")
            assert len(state["review_tasks"]) == 2
            assert count == 1
        assert not (tmp_path / "promo_state" / "review_tasks.json").exists()
    finally:
        await container.aclose()
