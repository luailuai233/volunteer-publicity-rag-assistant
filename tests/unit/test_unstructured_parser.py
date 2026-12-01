from pathlib import Path
from types import SimpleNamespace

from app.config.settings import Settings
from app.core.enums import DocumentCategory
from app.retrieval.chunking import chunk_markdown, stable_chunk_id
from app.retrieval.unstructured_parser import (
    ParsedElement,
    elements_to_chunks,
    list_knowledge_files,
    parse_path,
)

FIXTURE_HTML = Path("tests/fixtures/docs/publicity.html")


class _FakeElement:
    def __init__(
        self,
        category: str,
        text: str,
        *,
        page_number: int | None = None,
        table_html: str | None = None,
    ) -> None:
        self.category = category
        self.text = text
        self.metadata = SimpleNamespace(page_number=page_number, text_as_html=table_html)


def _settings(**overrides) -> Settings:
    data = {
        "app_env": "testing",
        "unstructured_enabled": True,
        "unstructured_force": False,
    }
    data.update(overrides)
    return Settings(**data)


def test_title_becomes_section_and_table_stays_whole() -> None:
    elements = [
        _FakeElement("Header", "组织页眉"),
        _FakeElement("Title", "宣传规范", page_number=1),
        _FakeElement("NarrativeText", "活动报道发布前核查日期和人数。", page_number=1),
        _FakeElement(
            "Table",
            "素材 授权状态\n照片 待核验",
            page_number=2,
            table_html="<table><tr><td>授权状态</td></tr></table>",
        ),
        _FakeElement("Footer", "页脚"),
        _FakeElement("PageBreak", ""),
    ]
    chunks = elements_to_chunks(
        elements,
        document_id="publicity_guidance",
        title="publicity_guidance",
        category=DocumentCategory.WRITING,
        source="publicity.pdf",
    )
    assert [c.section for c in chunks] == ["宣传规范", "宣传规范"]
    assert chunks[0].metadata["element_type"] == "NarrativeText"
    assert chunks[1].metadata["element_type"] == "Table"
    assert chunks[1].metadata["table_html"].startswith("<table>")
    assert chunks[1].metadata["page_number"] == "2"
    assert chunks[1].metadata["parser"] == "unstructured"
    assert "待核验" in chunks[1].content


def test_table_is_not_windowed() -> None:
    body = "授权记录行。" * 100
    assert len(body) > 500
    chunks = elements_to_chunks(
        [_FakeElement("Table", body, table_html="<table><tr><td>x</td></tr></table>")],
        document_id="asset_collection",
        title="asset_collection",
        category=DocumentCategory.MATERIALS,
        source="t.pdf",
    )
    assert len(chunks) == 1
    assert chunks[0].metadata["element_type"] == "Table"
    assert chunks[0].content == body
    elements = [
        ParsedElement(category="Image", text=""),
        ParsedElement(category="Image", text="  阅读活动现场照片说明  ", page_number="3"),
        ParsedElement(category="ListItem", text="采访时请记录授权。"),
    ]
    chunks = elements_to_chunks(
        elements,
        document_id="asset_collection",
        title="asset_collection",
        category=DocumentCategory.MATERIALS,
        source="photo.png",
    )
    assert len(chunks) == 2
    assert chunks[0].metadata["element_type"] == "Image"
    assert "阅读活动" in chunks[0].content
    assert chunks[1].metadata["element_type"] == "ListItem"


def test_unstructured_chunk_ids_are_stable() -> None:
    elements = [
        _FakeElement("Title", "A"),
        _FakeElement("NarrativeText", "hello world"),
        _FakeElement("Title", "B"),
        _FakeElement("NarrativeText", "second section about publicity"),
    ]
    once = elements_to_chunks(
        elements,
        document_id="publicity_guidance",
        title="t",
        category=DocumentCategory.WRITING,
        source="x",
    )
    twice = elements_to_chunks(
        elements,
        document_id="publicity_guidance",
        title="t",
        category=DocumentCategory.WRITING,
        source="x",
    )
    assert [c.chunk_id for c in once] == [c.chunk_id for c in twice]
    assert once[0].chunk_id == stable_chunk_id("publicity_guidance", 0)


def test_parse_path_uses_injected_partition(tmp_path: Path) -> None:
    path = tmp_path / "publicity_guidance.pdf"
    path.write_bytes(b"%PDF-fake")

    def fake_partition(_path: Path) -> list[_FakeElement]:
        return [
            _FakeElement("Title", "宣传"),
            _FakeElement("NarrativeText", "活动报道发布前核查日期和人数。"),
        ]

    chunks = parse_path(
        path,
        document_id="doc",
        title="publicity_guidance",
        category=DocumentCategory.WRITING,
        settings=_settings(),
        partition_fn=fake_partition,
    )
    assert len(chunks) == 1
    assert chunks[0].section == "宣传"
    assert chunks[0].metadata["parser"] == "unstructured"


def test_parse_path_skips_non_markdown_without_unstructured(tmp_path: Path) -> None:
    path = tmp_path / "scan.png"
    path.write_bytes(b"\x89PNG")
    chunks = parse_path(
        path,
        document_id="scan",
        title="scan",
        category=DocumentCategory.GENERAL,
        settings=_settings(),
    )
    assert chunks == []


def test_parse_path_falls_back_to_markdown(tmp_path: Path) -> None:
    path = tmp_path / "publicity_guidance.md"
    path.write_text("## 宣传\n\n活动报道发布前核查日期和人数。\n", encoding="utf-8")
    chunks = parse_path(
        path,
        document_id="doc",
        title="publicity_guidance",
        category=DocumentCategory.WRITING,
        settings=_settings(),
    )
    assert chunks
    assert chunks[0].section == "宣传"
    assert chunks[0].metadata["parser"] == "markdown"


def test_parse_path_partition_error_falls_back_markdown(tmp_path: Path) -> None:
    path = tmp_path / "publicity_faq.md"
    path.write_text("# 宣传问答\n\n采访记录当天归档。\n", encoding="utf-8")

    def boom(_path: Path) -> list[_FakeElement]:
        raise RuntimeError("ocr crashed")

    chunks = parse_path(
        path,
        document_id="publicity_faq",
        title="publicity_faq",
        category=DocumentCategory.GENERAL,
        settings=_settings(),
        partition_fn=boom,
    )
    assert chunks
    assert chunks[0].metadata["parser"] == "markdown"


def test_html_fixture_with_injected_partition() -> None:
    assert FIXTURE_HTML.is_file()

    def fake_partition(_path: Path) -> list[_FakeElement]:
        return [
            _FakeElement("Title", "宣传规范"),
            _FakeElement("NarrativeText", "活动报道发布前核查日期和人数。"),
            _FakeElement(
                "Table",
                "素材 授权状态 照片 待核验",
                table_html="<table><tr><td>待核验</td></tr></table>",
            ),
        ]

    chunks = parse_path(
        FIXTURE_HTML,
        document_id="publicity",
        title="publicity",
        category=DocumentCategory.WRITING,
        settings=_settings(),
        partition_fn=fake_partition,
    )
    assert len(chunks) == 2
    assert chunks[1].metadata["element_type"] == "Table"


def test_list_knowledge_files_includes_supported_suffixes(tmp_path: Path) -> None:
    (tmp_path / "publicity_guidance.md").write_text("# a\n", encoding="utf-8")
    (tmp_path / "asset_collection.pdf").write_bytes(b"%PDF")
    (tmp_path / "ignore.txt").write_text("nope", encoding="utf-8")
    (tmp_path / ".hidden.md").write_text("# hidden\n", encoding="utf-8")
    files = list_knowledge_files(tmp_path)
    names = {path.name for path in files}
    assert names == {"publicity_guidance.md", "asset_collection.pdf"}


def test_markdown_fallback_chunk_ids_still_stable() -> None:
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
