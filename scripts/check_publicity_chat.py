"""Run one real chat request and print route, citations and answer."""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.config.settings import Settings
from app.schemas.chat import ChatRequest
from app.services.container import build_container


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    args = parser.parse_args()
    container = await build_container(Settings())
    try:
        response = await container.chat_service.chat(
            ChatRequest(
                message=args.question,
                user_id="local-retrieval-check",
                session_id="local-retrieval-check",
            ),
            trace_id="local-retrieval-check",
        )
        print(f"strategy={response.strategy.value if response.strategy else 'unknown'}")
        print(
            f"answer_chars={len(response.answer)} "
            f"extractive_fallback={'暂时无法生成完整答复' in response.answer} "
            f"false_offline_notice={'未配置生成模型' in response.answer}"
        )
        for citation in response.citations:
            print(f"source={citation.title} / {citation.section or ''}")
        print(f"answer={response.answer}")
    finally:
        await container.aclose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
