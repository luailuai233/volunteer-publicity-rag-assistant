from app.core.enums import DocumentCategory
from app.retrieval.bm25 import BM25Retriever
from app.retrieval.chunking import chunk_markdown, stable_chunk_id


def test_chunk_ids_are_stable() -> None:
    text = "## A\n\nhello world\n\n## B\n\nsecond section about publicity"
    once = chunk_markdown(
        text,
        document_id="publicity_guidance",
        title="t",
        category=DocumentCategory.WRITING,
        source="x",
    )
    twice = chunk_markdown(
        text,
        document_id="publicity_guidance",
        title="t",
        category=DocumentCategory.WRITING,
        source="x",
    )
    assert [c.chunk_id for c in once] == [c.chunk_id for c in twice]
    assert once[0].chunk_id == stable_chunk_id("publicity_guidance", 0)


def test_bm25_ranks_lexical_match() -> None:
    chunks = chunk_markdown(
        "## 发布核查\n\n活动报道发布前要核对日期和人数。\n\n## 素材授权\n\n拍摄前确认授权范围。",
        document_id="doc",
        title="policy",
        category=DocumentCategory.WRITING,
        source="x",
    )
    retriever = BM25Retriever(chunks)
    hits = retriever.search("活动报道 日期 人数", top_k=2)
    assert hits
    assert "日期" in hits[0].content or "人数" in hits[0].content
