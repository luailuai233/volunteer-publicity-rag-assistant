import pytest

from app.agents.nodes.generate import _offline_answer, generate_node
from app.agents.nodes.intent import IntentClassifier, rule_based_intent
from app.core.enums import IntentLabel, RetrievalStrategy
from app.providers.fake import OfflineLLMProvider
from app.schemas.agent import ToolResult
from app.schemas.retrieval import RetrievedChunk


def test_greeting_prefix_does_not_hide_draft_intent() -> None:
    intent = rule_based_intent("你好，DRAFT-DEMO-001 审核到哪了")
    assert intent.label != IntentLabel.GREETING


@pytest.mark.asyncio
async def test_offline_classifier_uses_rules_not_fake_json() -> None:
    intent = await IntentClassifier(OfflineLLMProvider()).classify("活动报道发布前核查什么？")
    assert intent.label == IntentLabel.PROMOTION_GUIDANCE


@pytest.mark.asyncio
async def test_offline_answer_quotes_evidence_instead_of_test_json() -> None:
    chunk = RetrievedChunk(
        chunk_id="chunk-1",
        document_id="policy-1",
        title="宣传规则",
        content="活动报道不适用活动报道发布前核查；存在质量问题时可申请复核。",
        score=1.0,
    )
    result = await generate_node(
        {
            "user_query": "活动报道有质量问题还能退吗？",
            "strategy": RetrievalStrategy.MULTI,
            "retrieved_chunks": [chunk],
        },
        OfflineLLMProvider(),
    )
    assert "质量问题" in result["final_answer"]
    assert "label" not in result["final_answer"]
    assert result["citations"][0].chunk_id == "chunk-1"


def test_offline_agent_answer_formats_tool_data_instead_of_dumping_json() -> None:
    answer, _ = _offline_answer(
        {
            "user_query": "有哪些稿件？",
            "strategy": RetrievalStrategy.AGENT,
            "tool_results": [
                ToolResult(
                    name="list_drafts",
                    success=True,
                    output={
                        "dataset_type": "synthetic_demo_only",
                        "drafts": [
                            {
                                "draft_id": "DRAFT-DEMO-001",
                                "title": "阅读活动回顾",
                                "status": "pending_review",
                                "version": 3,
                            }
                        ],
                    },
                )
            ],
        }
    )
    assert "DRAFT-DEMO-001" in answer
    assert "找到 1 篇稿件" in answer
    assert '"drafts"' not in answer


def test_offline_direct_answer_handles_farewell() -> None:
    answer, citation_ids = _offline_answer(
        {"user_query": "再见", "strategy": RetrievalStrategy.DIRECT}
    )
    assert answer.startswith("再见")
    assert citation_ids == set()


def test_offline_multi_answer_includes_multiple_sources_without_false_model_notice() -> None:
    chunks = [
        RetrievedChunk(
            chunk_id=f"chunk-{index}",
            document_id=f"doc-{index}",
            title=f"资料 {index}",
            content=f"第 {index} 份资料的可核验内容。",
            score=1.0,
        )
        for index in range(1, 4)
    ]
    answer, citation_ids = _offline_answer(
        {
            "user_query": "整理活动策划与执行清单",
            "strategy": RetrievalStrategy.MULTI,
            "retrieved_chunks": chunks,
        }
    )
    assert "资料 1" in answer
    assert "资料 2" in answer
    assert "未配置生成模型" not in answer
    assert citation_ids == {"chunk-1", "chunk-2", "chunk-3"}
