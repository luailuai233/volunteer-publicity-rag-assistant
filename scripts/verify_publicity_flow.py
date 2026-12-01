"""Run the publicity read + HITL + idempotency demo without external services."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app.config.settings import Settings
from app.schemas.chat import ChatRequest
from app.services.container import build_container


async def main() -> None:
    state_dir = Path("data/local/promo_demo_verify")
    settings = Settings(
        app_env="testing",
        database_url="sqlite+aiosqlite:///./data/local/publicity_verify.db",
        knowledge_dir="knowledge",
        promo_demo_data_dir="demo_data",
        promo_demo_state_dir=str(state_dir),
        local_embedding_enabled=False,
        cross_encoder_enabled=False,
        unstructured_enabled=False,
        mcp_enabled=False,
    )
    print("building container", flush=True)
    container = await build_container(settings)
    try:
        session_id = "sess_publicity_verify"
        print("running read", flush=True)
        read = await container.chat_service.chat(
            ChatRequest(
                message="DRAFT-DEMO-001 的稿件审核到哪一步了？",
                user_id="u_demo",
                session_id=session_id,
            ),
            trace_id="verify_read",
        )
        print(json.dumps(read.model_dump(mode="json"), ensure_ascii=False), flush=True)

        print("proposing write", flush=True)
        proposed = await container.chat_service.chat(
            ChatRequest(
                message="给 REVIEW-DEMO-001 追加备注：已补充人数来源。",
                user_id="u_demo",
                session_id=session_id,
            ),
            trace_id="verify_propose",
        )
        print(json.dumps(proposed.model_dump(mode="json"), ensure_ascii=False), flush=True)
        if proposed.pending_action is None:
            raise RuntimeError("write did not produce pending_action")

        request = ChatRequest(
            message="确认执行",
            user_id="u_demo",
            session_id=session_id,
            confirm_action_id=proposed.pending_action.action_id,
        )
        print("confirming once", flush=True)
        first = await container.chat_service.chat(request, trace_id="verify_confirm_1")
        print(json.dumps(first.model_dump(mode="json"), ensure_ascii=False), flush=True)
        print("confirming twice", flush=True)
        second = await container.chat_service.chat(request, trace_id="verify_confirm_2")
        print(json.dumps(second.model_dump(mode="json"), ensure_ascii=False), flush=True)
        if first.answer != second.answer:
            raise RuntimeError("idempotent replay returned a different result")
        print("verification passed", flush=True)
    finally:
        await container.aclose()


if __name__ == "__main__":
    asyncio.run(main())
