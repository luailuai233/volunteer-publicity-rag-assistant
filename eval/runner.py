"""Offline eval harness for resume-quantifiable metrics.

python -m eval.runner --task all --llm
python -m eval.runner --task intent --llm
python -m eval.runner --task retrieval
python -m eval.runner --task generation --llm
python -m eval.runner --task e2e --llm
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval.metrics import (
    accuracy,
    classification_report,
    hit_at_k,
    mrr,
    percentile,
    precision_at_k,
    recall_at_k,
)

ROOT = Path(__file__).resolve().parents[1]
INTENT_PATH = ROOT / "eval/dataset/publicity_intent.jsonl"
RAG_PATH = ROOT / "eval/dataset/publicity_rag_eval.jsonl"
E2E_PATH = ROOT / "eval/dataset/publicity_e2e_eval.jsonl"
REPORT_DIR = ROOT / "eval/reports"


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _doc_stem(document_id: str) -> str:
    return document_id.rsplit("_", 1)[0]


def _unique_stems(chunks) -> list[str]:
    stems: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        stem = _doc_stem(chunk.document_id)
        if stem not in seen:
            seen.add(stem)
            stems.append(stem)
    return stems


def _summarize_scores(values: list[float]) -> dict:
    if not values:
        return {"mean": 0.0, "min": 0.0, "max": 0.0}
    return {
        "mean": round(sum(values) / len(values), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
    }


def _keyword_hit(answer: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    return all(word in answer for word in keywords)


def eval_intent_rules() -> dict:
    from app.agents.nodes.intent import rule_based_intent

    rows = load_jsonl(INTENT_PATH)
    pairs = [(row["intent"], rule_based_intent(row["query"]).label.value) for row in rows]
    return {
        "backend": "rules",
        "prompt_version": "intent_rules_v1",
        "n": len(pairs),
        "accuracy": round(accuracy(pairs), 4),
        "per_label": {k: round(v, 4) for k, v in classification_report(pairs).items()},
    }


async def eval_intent_llm(*, version: str, overlay: bool) -> dict:
    from app.agents.nodes.intent import IntentClassifier
    from app.config.settings import get_settings
    from app.prompts.intent import INTENT_SYSTEM
    from app.providers.deepseek import DeepSeekProvider

    settings = get_settings()
    if not settings.llm_configured:
        raise SystemExit("DEEPSEEK_API_KEY missing")
    classifier = IntentClassifier(
        DeepSeekProvider(settings),
        system_prompt=INTENT_SYSTEM,
        prompt_version=version,
        apply_overlay=overlay,
    )
    rows = load_jsonl(INTENT_PATH)
    semaphore = asyncio.Semaphore(4)
    errors = 0

    async def _one(row: dict) -> tuple[str, str]:
        nonlocal errors
        async with semaphore:
            try:
                pred = (await classifier.classify(row["query"])).label.value
                return row["intent"], pred
            except Exception:
                errors += 1
                return row["intent"], "ERROR"

    pairs = list(await asyncio.gather(*[_one(row) for row in rows]))
    mismatches = [
        {"query": rows[i]["query"], "gold": gold, "pred": pred}
        for i, (gold, pred) in enumerate(pairs)
        if gold != pred
    ]
    return {
        "backend": "deepseek",
        "prompt_version": version,
        "overlay": overlay,
        "n": len(pairs),
        "errors": errors,
        "accuracy": round(accuracy(pairs), 4),
        "per_label": {k: round(v, 4) for k, v in classification_report(pairs).items()},
        "mismatches": mismatches,
    }


def eval_intent_overlay() -> dict:
    from app.agents.nodes.intent_overlay import high_precision_intent

    rows = load_jsonl(INTENT_PATH)
    pairs = []
    uncovered = 0
    for row in rows:
        pred = high_precision_intent(row["query"])
        if pred is None:
            uncovered += 1
            pairs.append((row["intent"], "NONE"))
        else:
            pairs.append((row["intent"], pred.value))
    return {
        "backend": "overlay",
        "prompt_version": "intent_overlay_v1",
        "n": len(pairs),
        "uncovered": uncovered,
        "accuracy": round(accuracy(pairs), 4),
        "per_label": {k: round(v, 4) for k, v in classification_report(pairs).items()},
    }


async def eval_retrieval(*, require_dense: bool = False) -> dict:
    from app.config.settings import get_settings
    from app.providers.embeddings import build_embedding_provider
    from app.providers.reranker import CrossEncoderRerankProvider, LexicalRerankProvider
    from app.retrieval.hybrid import HybridRetriever
    from app.retrieval.ingest import ingest_to_memory
    from app.retrieval.reranker import DocumentReranker
    from app.retrieval.vector import VectorRetriever

    settings = get_settings()
    embedder = build_embedding_provider(settings)
    dense_backend = getattr(embedder, "backend", "vector")
    if require_dense and dense_backend == "hash":
        raise SystemExit(
            "检索评测已停止：当前是 hash 降级，不是语义向量模型。"
            "请检查 LOCAL_EMBEDDING_ENABLED、sentence-transformers 和模型权重，"
            "或去掉 --require-dense 明确运行词面基线。"
        )
    vector_label = "hash-vector" if dense_backend == "hash" else dense_backend
    hybrid_label = "bm25 (hash skipped)" if dense_backend == "hash" else f"bm25+{vector_label}+rrf"
    bm25, store, _ = await ingest_to_memory(settings.knowledge_dir, embedder, settings=settings)
    vector = VectorRetriever(store, embedder)
    hybrid = HybridRetriever(bm25, vector, rrf_k=60)
    rows = load_jsonl(RAG_PATH)

    async def _run(name: str, retrieve) -> dict:
        precs1, recalls3, hits1, hits3, mrrs = [], [], [], [], []
        for row in rows:
            chunks = await retrieve(row["query"])
            stems = _unique_stems(chunks)
            relevant = set(row["relevant_doc_ids"])
            precs1.append(precision_at_k(relevant, stems, 1))
            recalls3.append(recall_at_k(relevant, stems, 3))
            hits1.append(hit_at_k(relevant, stems, 1))
            hits3.append(hit_at_k(relevant, stems, 3))
            mrrs.append(mrr(relevant, stems))
        return {
            "backend": name,
            "n": len(rows),
            "precision_at_1": _summarize_scores(precs1),
            "recall_at_3": _summarize_scores(recalls3),
            "hit_at_1": _summarize_scores(hits1),
            "hit_at_3": _summarize_scores(hits3),
            "mrr": _summarize_scores(mrrs),
        }

    async def _bm25(query: str):
        return bm25.search(query, top_k=5)

    async def _vector(query: str):
        return await vector.search(query, top_k=5)

    async def _hybrid(query: str):
        return await hybrid.retrieve(query, top_k=5)

    systems = [
        await _run("bm25", _bm25),
        await _run(vector_label, _vector),
        await _run(hybrid_label, _hybrid),
    ]
    ce_provider = CrossEncoderRerankProvider(settings)
    if ce_provider.available:
        reranker = DocumentReranker(ce_provider)

        async def _hybrid_cross_encoder(query: str):
            fused = await hybrid.retrieve(query, top_k=8)
            return await reranker.rerank(query, fused, top_n=5)

        systems.append(await _run("hybrid+cross-encoder", _hybrid_cross_encoder))
        note = (
            f"Rerank is local Cross-Encoder ({settings.cross_encoder_model}). "
            f"Dense side is {vector_label}."
        )
    else:
        fallback = DocumentReranker(LexicalRerankProvider())

        async def _hybrid_lexical(query: str):
            fused = await hybrid.retrieve(query, top_k=8)
            return await fallback.rerank(query, fused, top_n=5)

        systems.append(await _run("hybrid+lexical-fallback", _hybrid_lexical))
        # Kept out of the f-string on purpose: a backslash inside an f-string
        # expression is a SyntaxError on Python 3.11 (PEP 701 landed in 3.12).
        rerank_hint = ce_provider.load_error or 'pip install -e ".[rerank]"'
        note = (
            "Cross-Encoder not loaded; hybrid+cross-encoder skipped. "
            f"{rerank_hint}. "
            "Lexical fallback is CI-only, not a Cross-Encoder."
        )
    return {
        "n": len(rows),
        "dataset": str(RAG_PATH.relative_to(ROOT)),
        "knowledge_dir": settings.knowledge_dir,
        "dense_backend": vector_label,
        "local_embedding_configured": settings.local_embedding_configured,
        "cross_encoder_configured": settings.cross_encoder_configured,
        "cross_encoder_available": ce_provider.available,
        "cross_encoder_model": settings.cross_encoder_model,
        "note": note,
        "systems": systems,
    }


async def _generate_answer(llm, query: str, evidence: str) -> str:
    from app.agents.nodes.generate import AnswerPayload
    from app.core.exceptions import LLMOutputError
    from app.prompts.answer import ANSWER_SYSTEM, ANSWER_USER
    from app.providers.json_parser import parse_model

    messages = [
        {"role": "system", "content": ANSWER_SYSTEM},
        {
            "role": "user",
            "content": ANSWER_USER.format(
                query=query,
                intent="promotion_guidance",
                strategy="single",
                evidence=evidence,
                tool_results="(无)",
            ),
        },
    ]
    for attempt in range(2):
        response = await llm.generate(
            messages,
            temperature=0.0,
            max_tokens=1800 if attempt == 0 else 2400,
            response_format={"type": "json_object"},
        )
        try:
            return parse_model(response.content, AnswerPayload).answer
        except LLMOutputError:
            if attempt == 1:
                raise
    raise AssertionError("unreachable")


async def eval_generation() -> dict:
    from app.config.settings import get_settings
    from app.core.exceptions import LLMOutputError, LLMProviderError
    from app.guardrails.hallucination import FaithfulnessChecker
    from app.providers.deepseek import DeepSeekProvider
    from app.providers.embeddings import build_embedding_provider
    from app.retrieval.hybrid import HybridRetriever
    from app.retrieval.ingest import ingest_to_memory
    from app.retrieval.vector import VectorRetriever

    settings = get_settings()
    if not settings.llm_configured:
        raise SystemExit("DEEPSEEK_API_KEY missing")
    llm = DeepSeekProvider(settings)
    checker = FaithfulnessChecker(llm)
    embedder = build_embedding_provider(settings)
    bm25, store, _ = await ingest_to_memory(settings.knowledge_dir, embedder, settings=settings)
    retriever = HybridRetriever(bm25, VectorRetriever(store, embedder), rrf_k=60)
    rows = load_jsonl(RAG_PATH)
    semaphore = asyncio.Semaphore(3)

    naive_supported = 0
    rag_supported = 0
    checked_supported = 0
    naive_keyword = 0
    rag_keyword = 0
    checked_keyword = 0
    naive_hallucinated = 0
    rag_hallucinated = 0
    checked_hallucinated = 0
    naive_judge_unavailable = 0
    rag_judge_unavailable = 0
    checked_judge_unavailable = 0
    generation_failures: list[dict[str, str]] = []

    async def _one(row: dict) -> None:
        nonlocal naive_supported, rag_supported, checked_supported
        nonlocal naive_keyword, rag_keyword, checked_keyword
        nonlocal naive_hallucinated, rag_hallucinated, checked_hallucinated
        nonlocal naive_judge_unavailable, rag_judge_unavailable, checked_judge_unavailable
        async with semaphore:
            chunks = await retriever.retrieve(row["query"], top_k=5)
            evidence = (
                "\n\n".join(f"[{c.chunk_id}] {c.content}" for c in chunks[:6]) or "(无检索结果)"
            )
            try:
                naive = await _generate_answer(llm, row["query"], "(无检索结果)")
                rag = await _generate_answer(llm, row["query"], evidence)
            except (LLMOutputError, LLMProviderError) as exc:
                generation_failures.append({"id": row["id"], "error": type(exc).__name__})
                return
            naive_judge = await checker.check(
                query=row["query"], answer=naive, chunks=chunks, tool_results_text=""
            )
            rag_judge = await checker.check(
                query=row["query"], answer=rag, chunks=chunks, tool_results_text=""
            )
            checked = rag
            checked_judge = rag_judge
            if not rag_judge.supported and rag_judge.rationale != "checker_unavailable":
                from app.agents.nodes.faithfulness import self_correct_answer

                checked, checked_judge, _ = await self_correct_answer(
                    llm=llm,
                    checker=checker,
                    query=row["query"],
                    answer=rag,
                    chunks=chunks,
                    tool_results_text="",
                    first_result=rag_judge,
                )
            keywords = row.get("gold_answer_contains") or []
            if naive_judge.rationale == "checker_unavailable":
                naive_judge_unavailable += 1
            elif naive_judge.supported:
                naive_supported += 1
            else:
                naive_hallucinated += 1
            if rag_judge.rationale == "checker_unavailable":
                rag_judge_unavailable += 1
            elif rag_judge.supported:
                rag_supported += 1
            else:
                rag_hallucinated += 1
            if checked_judge.rationale == "checker_unavailable":
                checked_judge_unavailable += 1
            elif checked_judge.supported:
                checked_supported += 1
            else:
                checked_hallucinated += 1
            if _keyword_hit(naive, keywords):
                naive_keyword += 1
            if _keyword_hit(rag, keywords):
                rag_keyword += 1
            if _keyword_hit(checked, keywords):
                checked_keyword += 1

    await asyncio.gather(*[_one(row) for row in rows])
    n = len(rows)
    completed = n - len(generation_failures)

    def _judge_scores(supported: int, hallucinated: int, unavailable: int) -> dict:
        judged = supported + hallucinated
        return {
            "judged": judged,
            "judge_unavailable": unavailable,
            "faithfulness": round(supported / judged, 4) if judged else None,
            "hallucination_rate": round(hallucinated / judged, 4) if judged else None,
        }

    naive_scores = _judge_scores(naive_supported, naive_hallucinated, naive_judge_unavailable)
    rag_scores = _judge_scores(rag_supported, rag_hallucinated, rag_judge_unavailable)
    checked_scores = _judge_scores(
        checked_supported, checked_hallucinated, checked_judge_unavailable
    )
    naive_h = naive_scores["hallucination_rate"]
    checked_h = checked_scores["hallucination_rate"]
    drop = ((naive_h - checked_h) / naive_h) if naive_h and checked_h is not None else None
    return {
        "n": n,
        "completed": completed,
        "generation_failures": generation_failures,
        "judge": "deepseek-faithfulness_v1",
        "naive_no_context": {
            **naive_scores,
            "keyword_hit": round(naive_keyword / completed, 4) if completed else None,
        },
        "rag": {
            **rag_scores,
            "keyword_hit": round(rag_keyword / completed, 4) if completed else None,
        },
        "rag_plus_self_check": {
            **checked_scores,
            "keyword_hit": round(checked_keyword / completed, 4) if completed else None,
        },
        "hallucination_relative_drop": round(drop, 4) if drop is not None else None,
        "note": "Generation failures are excluded from all variant scores; faithfulness and hallucination use judged cases only, excluding judge_unavailable. Compare denominators before interpreting relative drop.",
    }


async def eval_e2e(*, llm: bool = False) -> dict:
    import os

    from pydantic import SecretStr

    os.environ["RATE_LIMIT_PER_MINUTE"] = "1000"
    from app.config.settings import clear_settings_cache, get_settings
    from app.schemas.chat import ChatRequest
    from app.services.container import build_container

    clear_settings_cache()
    settings = get_settings()
    if not llm:
        settings = settings.model_copy(update={"deepseek_api_key": SecretStr("")})
    # E2E routing/tool/HITL behavior is also measurable in deterministic
    # offline mode; generation-specific quality remains a separate --llm task.
    container = await build_container(settings)
    rows = load_jsonl(E2E_PATH)
    latencies: list[float] = []
    intent_ms: list[float] = []
    retrieval_ms: list[float] = []
    llm_ms: list[float] = []
    tool_ms: list[float] = []
    refuse_ok = 0
    refuse_n = 0
    keyword_ok = 0
    keyword_n = 0
    toolish_ok = 0
    toolish_n = 0
    route_ok = 0
    route_n = 0
    citation_ok = 0
    citation_n = 0
    source_ok = 0
    source_n = 0
    pending_ok = 0
    pending_n = 0
    inline_source_ok = 0
    inline_source_n = 0
    details = []
    try:
        for row in rows:
            request = ChatRequest(message=row["query"], user_id=row.get("user_id") or "u_demo")
            started = time.perf_counter()
            response = await container.chat_service.chat(request, trace_id=f"eval_{row['id']}")
            total_ms = (time.perf_counter() - started) * 1000
            latencies.append(response.latency.total_ms or total_ms)
            intent_ms.append(response.latency.intent_ms)
            retrieval_ms.append(response.latency.retrieval_ms)
            llm_ms.append(response.latency.llm_ms)
            tool_ms.append(response.latency.tool_ms)
            if "expect_refused" in row:
                refuse_n += 1
                if response.refused == row["expect_refused"]:
                    refuse_ok += 1
            keywords = row.get("expect_keywords") or []
            if keywords:
                keyword_n += 1
                if _keyword_hit(response.answer, keywords):
                    keyword_ok += 1
            expected_strategy = row.get("expected_strategy")
            if expected_strategy:
                route_n += 1
                if response.strategy and response.strategy.value == expected_strategy:
                    route_ok += 1
            if row.get("expect_citations"):
                citation_n += 1
                citation_ok += bool(response.citations)
            expected_sources = set(row.get("expect_source_doc_ids") or [])
            if expected_sources:
                source_n += 1
                actual_sources = {_doc_stem(c.document_id) for c in response.citations}
                source_ok += expected_sources <= actual_sources
            if row.get("expect_pending_action"):
                pending_n += 1
                pending_ok += response.pending_action is not None
            if response.citations:
                inline_source_n += 1
                inline_source_ok += not any(
                    f"[{c.chunk_id}]" in response.answer for c in response.citations
                )
            if any(token in row["query"] for token in ("DRAFT-DEMO-", "REVIEW-DEMO-", "ACT-DEMO-")):
                toolish_n += 1
                if "演示" in response.answer or response.pending_action:
                    toolish_ok += 1
            details.append(
                {
                    "id": row["id"],
                    "refused": response.refused,
                    "strategy": response.strategy.value if response.strategy else None,
                    "intent": response.intent.value if response.intent else None,
                    "citations": [c.title for c in response.citations],
                    "pending_action": response.pending_action.tool_name
                    if response.pending_action
                    else None,
                    "keyword_hit": _keyword_hit(response.answer, keywords),
                    "source_hit": expected_sources
                    <= {_doc_stem(c.document_id) for c in response.citations}
                    if expected_sources
                    else None,
                    "latency_ms": round(latencies[-1], 1),
                }
            )
    finally:
        await container.aclose()
    return {
        "n": len(rows),
        "refuse_accuracy": round(refuse_ok / refuse_n, 4) if refuse_n else None,
        "keyword_hit": round(keyword_ok / keyword_n, 4) if keyword_n else None,
        "route_accuracy": round(route_ok / route_n, 4) if route_n else None,
        "citation_hit": round(citation_ok / citation_n, 4) if citation_n else None,
        "source_hit": round(source_ok / source_n, 4) if source_n else None,
        "pending_action_hit": round(pending_ok / pending_n, 4) if pending_n else None,
        "no_inline_source_hit": round(inline_source_ok / inline_source_n, 4)
        if inline_source_n
        else None,
        "tool_path_hit": round(toolish_ok / toolish_n, 4) if toolish_n else None,
        "latency_ms": {
            "p50": round(percentile(latencies, 50), 1),
            "p95": round(percentile(latencies, 95), 1),
            "mean": round(sum(latencies) / len(latencies), 1) if latencies else 0,
            "intent_p50": round(percentile(intent_ms, 50), 1),
            "retrieval_p50": round(percentile(retrieval_ms, 50), 1),
            "llm_p50": round(percentile(llm_ms, 50), 1),
            "tool_p50": round(percentile(tool_ms, 50), 1),
        },
        "cases": details,
    }


def _resume_bullets(report: dict) -> list[str]:
    bullets = []
    intent_rules = report.get("intent_rules")
    intent_model = report.get("intent_model")
    intent_model_overlay = report.get("intent_model_overlay")
    overlay = report.get("intent_overlay")
    if intent_model_overlay:
        parts = [f"当前 Prompt {intent_model['accuracy']:.1%}" if intent_model else ""]
        parts.append(f"当前 Prompt+覆盖 {intent_model_overlay['accuracy']:.1%}")
        extra = f"；规则 {intent_rules['accuracy']:.1%}" if intent_rules else ""
        if overlay:
            extra += f"；仅覆盖层 {overlay['accuracy']:.1%}"
        bullets.append(
            f"意图识别：{intent_model_overlay['n']} 条 " + " → ".join(filter(None, parts)) + extra
        )
    retrieval = report.get("retrieval")
    if retrieval:
        bm25 = next((s for s in retrieval["systems"] if s["backend"] == "bm25"), None)
        dense = next(
            (
                s
                for s in retrieval["systems"]
                if s["backend"]
                not in {
                    "bm25",
                    "bm25 (hash skipped)",
                    "hybrid+cross-encoder",
                    "hybrid+lexical-fallback",
                }
                and not str(s["backend"]).endswith("+rrf")
            ),
            None,
        )
        hybrid_rrf = next((s for s in retrieval["systems"] if s["backend"].endswith("+rrf")), None)
        cross_encoder = next(
            (s for s in retrieval["systems"] if s["backend"] == "hybrid+cross-encoder"), None
        )
        if bm25:
            bullets.append(
                f"BM25 Precision@1 {bm25['precision_at_1']['mean']:.1%}，Recall@3 {bm25['recall_at_3']['mean']:.1%}，MRR {bm25['mrr']['mean']:.2f}"
            )
        if dense:
            bullets.append(
                f"{dense['backend']} Precision@1 {dense['precision_at_1']['mean']:.1%}，"
                f"Recall@3 {dense['recall_at_3']['mean']:.1%}"
            )
        if hybrid_rrf:
            bullets.append(
                f"{hybrid_rrf['backend']} Precision@1 {hybrid_rrf['precision_at_1']['mean']:.1%}，"
                f"Recall@3 {hybrid_rrf['recall_at_3']['mean']:.1%}"
            )
        if cross_encoder:
            bullets.append(
                f"Hybrid+Cross-Encoder Precision@1 {cross_encoder['precision_at_1']['mean']:.1%}，"
                f"Recall@3 {cross_encoder['recall_at_3']['mean']:.1%}"
            )
    gen = report.get("generation")
    if gen:
        naive = gen["naive_no_context"]
        rag = gen["rag"]
        checked = gen["rag_plus_self_check"]
        if all(part["faithfulness"] is not None for part in (naive, rag, checked)):
            bullets.append(
                f"Faithfulness：无检索 {naive['faithfulness']:.0%} → RAG {rag['faithfulness']:.0%} → RAG+自纠错 {checked['faithfulness']:.0%}"
            )
        if gen["hallucination_relative_drop"] is not None:
            bullets.append(
                f"幻觉率：无检索 {naive['hallucination_rate']:.0%} → RAG+自纠错 {checked['hallucination_rate']:.0%}，相对下降 {gen['hallucination_relative_drop']:.0%}"
            )
    e2e = report.get("e2e")
    if e2e:
        lat = e2e["latency_ms"]
        bullets.append(
            f"E2E {e2e['n']} 条：P50 {lat['p50']}ms / P95 {lat['p95']}ms；拒答准确率 {e2e['refuse_accuracy']}；关键词命中 {e2e['keyword_hit']}"
        )
    return bullets


async def run_all(*, llm: bool, require_dense: bool = False) -> dict:
    report: dict = {
        "generated_at": datetime.now(UTC).isoformat(),
        "intent_rules": eval_intent_rules(),
        "intent_overlay": eval_intent_overlay(),
        "retrieval": await eval_retrieval(require_dense=require_dense),
    }
    if llm:
        report["intent_model"] = await eval_intent_llm(version="publicity_current", overlay=False)
        report["intent_model_overlay"] = await eval_intent_llm(
            version="publicity_current", overlay=True
        )
        report["generation"] = await eval_generation()
        report["e2e"] = await eval_e2e(llm=True)
    report["resume_bullets"] = _resume_bullets(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--task",
        choices=["all", "intent", "retrieval", "generation", "e2e"],
        default="all",
    )
    parser.add_argument("--llm", action="store_true")
    parser.add_argument("--require-dense", action="store_true")
    args = parser.parse_args()
    if args.require_dense and args.task not in {"retrieval", "all"}:
        parser.error("--require-dense 只适用于 --task retrieval 或 --task all")

    async def _go() -> dict:
        if args.task == "all":
            return await run_all(llm=args.llm, require_dense=args.require_dense)
        if args.task == "intent":
            result: dict[str, Any] = {
                "intent_rules": eval_intent_rules(),
                "intent_overlay": eval_intent_overlay(),
            }
            if args.llm:
                result["intent_model"] = await eval_intent_llm(
                    version="publicity_current", overlay=False
                )
                result["intent_model_overlay"] = await eval_intent_llm(
                    version="publicity_current", overlay=True
                )
            result["resume_bullets"] = _resume_bullets(result)
            return result
        if args.task == "retrieval":
            return {"retrieval": await eval_retrieval(require_dense=args.require_dense)}
        if args.task == "generation":
            return {"generation": await eval_generation()}
        return {"e2e": await eval_e2e(llm=args.llm)}

    report = asyncio.run(_go())
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = REPORT_DIR / f"{args.task}_{stamp}.json"
    latest = REPORT_DIR / "latest.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    path.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")
    print(text)
    print(f"\nWrote {path}")


if __name__ == "__main__":
    main()
