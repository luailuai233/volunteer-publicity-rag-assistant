from pathlib import Path

from app.core.enums import DocumentCategory
from app.retrieval.chunking import document_id_from_path
from app.retrieval.ingest import category_for_stem
from app.retrieval.unstructured_parser import list_knowledge_files


def test_knowledge_dir_has_provided_publicity_corpus() -> None:
    files = list_knowledge_files(Path("knowledge"))
    assert len(files) == 13
    assert {path.suffix.lower() for path in files} <= {
        ".md",
        ".pdf",
        ".docx",
        ".pptx",
        ".html",
        ".htm",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".tiff",
        ".tif",
    }


def test_publicity_category_prefixes() -> None:
    assert category_for_stem("03_活动宣传策划流程") == DocumentCategory.PLANNING
    assert category_for_stem("05_新闻稿与新媒体文案写作") == DocumentCategory.WRITING
    assert category_for_stem("07_未成年人影像隐私与安全") == DocumentCategory.PRIVACY
    assert category_for_stem("unknown_topic") == DocumentCategory.GENERAL


def test_document_id_is_independent_of_checkout_location(tmp_path: Path) -> None:
    first = tmp_path / "checkout-a" / "knowledge"
    second = tmp_path / "checkout-b" / "knowledge"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    assert document_id_from_path(
        first / "publicity_guidance.md", root=first
    ) == document_id_from_path(second / "publicity_guidance.md", root=second)
