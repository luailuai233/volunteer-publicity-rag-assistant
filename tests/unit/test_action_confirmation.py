import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.agents.nodes.planner import Planner, planner_node
from app.core.enums import ToolRisk
from app.core.exceptions import InvalidRequestError
from app.providers.fake import OfflineLLMProvider
from app.repositories.db import init_schema
from app.repositories.models import PendingActionRow
from app.repositories.pending_actions import PendingActionRepository
from app.repositories.promo_demo_repository import PromoDemoRepository
from app.schemas.chat import ActionProposal, ChatRequest
from app.services.chat_service import ChatService
from app.tools.promo_tools import CreateReviewRequestTool, GetDraftStatusTool
from app.tools.registry import ToolRegistry


def _action() -> ActionProposal:
    return ActionProposal(
        action_id="act_test",
        tool_name="create_review_request",
        arguments={
            "draft_id": "DRAFT-DEMO-001",
            "review_type": "pre_publish_review",
            "note": "",
        },
        risk=ToolRisk.WRITE,
        summary="确认后创建本地演示审核任务。",
    )


@pytest.mark.asyncio
async def test_review_submission_needs_explicit_request_and_confirmation(tmp_path) -> None:
    repository = PromoDemoRepository("demo_data", tmp_path / "state")
    registry = ToolRegistry()
    registry.register(GetDraftStatusTool(repository))
    registry.register(CreateReviewRequestTool(repository))
    planner = Planner(OfflineLLMProvider(), registry)

    proposal = await planner_node({"user_query": "把 DRAFT-DEMO-001 提交审核"}, planner)
    assert proposal["pending_action"].tool_name == "create_review_request"

    question = await planner_node({"user_query": "提交审核前有什么规则？"}, planner)
    assert question["pending_action"] is None
    specific_question = await planner_node(
        {"user_query": "活动稿件提交审核前要核查什么？"}, planner
    )
    assert specific_question["pending_action"] is None

    confirmed = await planner_node(
        {"user_query": "确认执行", "confirmed_action": _action()}, planner
    )
    assert len(confirmed["plan"].steps) == 1
    assert confirmed["plan"].steps[0].arguments["draft_id"] == "DRAFT-DEMO-001"


@pytest.mark.asyncio
async def test_confirmation_is_bound_to_session_and_user() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    await init_schema(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    service = ChatService.__new__(ChatService)
    try:
        async with factory() as db:
            await PendingActionRepository(db).save(
                _action(), user_id="u_demo", session_id="sess_demo"
            )
            await db.commit()
        confirmed = ChatRequest(
            message="确认执行",
            user_id="u_demo",
            session_id="sess_demo",
            confirm_action_id="act_test",
        )
        async with factory() as db:
            assert await service._resolve_confirmation(db, confirmed, "sess_demo") == _action()
            forged = confirmed.model_copy(update={"user_id": "someone_else"})
            with pytest.raises(InvalidRequestError):
                await service._resolve_confirmation(db, forged, "sess_demo")
            with pytest.raises(InvalidRequestError):
                await service._resolve_confirmation(db, confirmed, "another_session")
            await db.execute(
                update(PendingActionRow)
                .where(PendingActionRow.action_id == "act_test")
                .values(expires_at_unix=0)
            )
            with pytest.raises(InvalidRequestError):
                await service._resolve_confirmation(db, confirmed, "sess_demo")
            await PendingActionRepository(db).prune_expired()
            assert await db.get(PendingActionRow, "act_test") is None
    finally:
        await engine.dispose()
