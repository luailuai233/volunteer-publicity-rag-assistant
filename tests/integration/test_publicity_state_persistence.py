"""Durable confirmations and atomic demo writes across service instances."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.config.settings import Settings
from app.core.request_scope import request_session
from app.repositories.db import create_engine, create_session_factory, init_schema
from app.repositories.idempotency import IdempotencyRepository
from app.repositories.models import (
    IdempotencyRow,
    PendingActionRow,
    PromoReviewCommentRow,
    PromoReviewTaskRow,
)
from app.repositories.promo_demo_repository import PromoDemoRepository
from app.schemas.chat import ChatRequest
from app.services.container import build_container


def _settings(tmp_path: Path) -> Settings:
    database = (tmp_path / "publicity.db").as_posix()
    return Settings(
        app_env="testing",
        database_url=f"sqlite+aiosqlite:///{database}",
        knowledge_dir="knowledge",
        promo_demo_data_dir="demo_data",
        promo_demo_state_dir=str(tmp_path / "old_json_state"),
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        mcp_enabled=False,
    )


@pytest.mark.asyncio
async def test_confirm_after_restart_and_repeat_writes_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    first_service = await build_container(settings)
    try:
        proposed = await first_service.chat_service.chat(
            ChatRequest(
                message="把 DRAFT-DEMO-001 提交审核。",
                user_id="u_demo",
                session_id="sess_restart",
            ),
            trace_id="trace_proposed",
        )
        assert proposed.pending_action is not None
        action_id = proposed.pending_action.action_id
    finally:
        await first_service.aclose()

    restarted = await build_container(settings)
    try:
        confirmation = ChatRequest(
            message="确认执行",
            user_id="u_demo",
            session_id="sess_restart",
            confirm_action_id=action_id,
        )
        first = await restarted.chat_service.chat(confirmation, trace_id="trace_confirm_1")
        repeat = await restarted.chat_service.chat(confirmation, trace_id="trace_confirm_2")
        assert first.answer == repeat.answer
        async with restarted.session_factory() as db:
            assert await db.scalar(select(func.count()).select_from(PendingActionRow)) == 1
            assert await db.scalar(select(func.count()).select_from(PromoReviewTaskRow)) == 1
            assert await db.scalar(select(func.count()).select_from(IdempotencyRow)) == 1
        assert not (tmp_path / "old_json_state" / "review_tasks.json").exists()
    finally:
        await restarted.aclose()


@pytest.mark.asyncio
async def test_demo_write_and_idempotency_roll_back_together(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    await init_schema(engine)
    factory = create_session_factory(engine)
    repository = PromoDemoRepository("demo_data", tmp_path / "old_json_state")
    try:
        async with request_session(factory) as db:
            result = await repository.add_review_comment(
                "REVIEW-DEMO-001", "事务回滚验证", trace_id="trace_rollback"
            )
            await IdempotencyRepository(db).put("act_rollback", "fingerprint", result)
            await db.flush()
            await db.rollback()
        async with factory() as db:
            assert await db.scalar(select(func.count()).select_from(PromoReviewCommentRow)) == 0
            assert await db.scalar(select(func.count()).select_from(IdempotencyRow)) == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_legacy_json_rows_are_imported_once(tmp_path: Path) -> None:
    state_dir = tmp_path / "old_json_state"
    state_dir.mkdir()
    fixture = json.loads(Path("demo_data/review_comments.json").read_text(encoding="utf-8"))
    fixture["comments"].append(
        {
            "comment_id": "COMMENT-DEMO-LEGACY",
            "review_id": "REVIEW-DEMO-001",
            "text": "旧版演示备注",
        }
    )
    old_file = state_dir / "review_comments.json"
    old_file.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
    settings = _settings(tmp_path)
    engine = create_engine(settings)
    await init_schema(engine)
    factory = create_session_factory(engine)
    repository = PromoDemoRepository("demo_data", state_dir)
    try:
        for _ in range(2):
            async with factory() as db:
                await repository.import_legacy_state(db)
                await db.commit()
        async with request_session(factory):
            result = await repository.get_review_task_detail("REVIEW-DEMO-001")
            assert len(result["comments"]) == 2
        assert "COMMENT-DEMO-LEGACY" in old_file.read_text(encoding="utf-8")
    finally:
        await engine.dispose()
