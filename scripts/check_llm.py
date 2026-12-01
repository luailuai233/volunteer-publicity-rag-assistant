"""Verify that the configured chat model answers, without printing secrets."""

from __future__ import annotations

import asyncio
import sys

from app.config.settings import Settings
from app.core.exceptions import LLMProviderError
from app.providers.deepseek import DeepSeekProvider


async def main() -> int:
    settings = Settings()
    if not settings.llm_configured:
        print("model_request_failed: DEEPSEEK_API_KEY is empty")
        return 1
    provider = DeepSeekProvider(settings)
    try:
        response = await provider.generate(
            [
                {"role": "system", "content": "Return only JSON."},
                {"role": "user", "content": 'Return JSON: {"ok": true}'},
            ],
            max_tokens=40,
            response_format={"type": "json_object"},
        )
        print(
            f"model={response.model} nonempty={bool(response.content.strip())} "
            f"tokens={response.usage.total_tokens}"
        )
        return 0 if response.content.strip() else 1
    except LLMProviderError as exc:
        print(f"model_request_failed: {exc}")
        return 1
    finally:
        await provider.aclose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(asyncio.run(main()))
