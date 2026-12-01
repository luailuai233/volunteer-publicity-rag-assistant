"""Show which local knowledge chunks are retrieved for a question."""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.config.settings import Settings
from app.providers.fake import OfflineLLMProvider
from app.retrieval.query_rewrite import QueryRewriter
from app.retrieval.self_rag import SelfRAGLoop
from app.services.container import build_retrieval


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query", help="Question to inspect")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--multi", action="store_true", help="Run the multi-part retrieval path")
    args = parser.parse_args()
    settings = Settings(unstructured_enabled=False)
    retriever, reranker, _ = await build_retrieval(settings, None)
    print(f"embedding={type(retriever._vector.embedder).__name__}")
    print(f"reranker={reranker._provider.backend}")
    if args.multi:
        llm = OfflineLLMProvider()
        loop = SelfRAGLoop(retriever, reranker, QueryRewriter(llm), llm, settings)
        chunks = await loop.retrieve(args.query, top_k=args.top_k)
        print("\nmulti final:")
        for chunk in chunks:
            print(f"  {chunk.score:.4f} {chunk.title} / {chunk.section}: {chunk.content[:80]}")
        return
    hybrid = await retriever.retrieve(args.query, top_k=args.top_k)
    reranked = await reranker.rerank(args.query, hybrid, top_n=min(5, len(hybrid)))
    for label, chunks in (
        ("bm25", retriever._bm25.search(args.query, top_k=args.top_k)),
        ("hybrid", hybrid),
        ("reranked", reranked),
    ):
        print(f"\n{label}:")
        for chunk in chunks:
            print(f"  {chunk.score:.4f} {chunk.title} / {chunk.section}: {chunk.content[:80]}")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
