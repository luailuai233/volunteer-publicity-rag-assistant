"""Publicity-assistant tool registry construction."""

from app.config.settings import Settings, get_settings
from app.repositories.promo_demo_repository import PromoDemoRepository
from app.retrieval.hybrid import HybridRetriever
from app.tools.base import Tool
from app.tools.knowledge_tools import (
    EscalateToHumanTool,
    SearchKnowledgeTool,
)
from app.tools.promo_tools import (
    AddReviewCommentTool,
    CreateReviewRequestTool,
    GetActivityDetailTool,
    GetDraftStatusTool,
    GetPublicationRecordTool,
    GetReviewTaskDetailTool,
    ListActivityAssetsTool,
    ListDraftsTool,
    ListReviewTasksTool,
    SearchActivitiesTool,
)
from app.tools.registry import ToolRegistry


def build_tool_registry(
    retriever: HybridRetriever,
    settings: Settings | None = None,
    *,
    repository: PromoDemoRepository | None = None,
) -> ToolRegistry:
    """Process-scoped registry. DB-backed tools resolve the request session lazily."""
    resolved = settings or get_settings()
    repository = repository or PromoDemoRepository(
        resolved.promo_demo_data_dir, resolved.promo_demo_state_dir
    )
    registry = ToolRegistry()
    # Explicit annotation: the concrete classes mix RepositoryBackedTool with Tool,
    # so an unannotated list literal widens to `object` and fails type checking.
    tools: list[Tool] = [
        SearchActivitiesTool(repository),
        GetActivityDetailTool(repository),
        ListDraftsTool(repository),
        GetDraftStatusTool(repository),
        ListReviewTasksTool(repository),
        GetReviewTaskDetailTool(repository),
        ListActivityAssetsTool(repository),
        GetPublicationRecordTool(repository),
        CreateReviewRequestTool(repository),
        AddReviewCommentTool(repository),
        SearchKnowledgeTool(retriever),
        EscalateToHumanTool(),
    ]
    for tool in tools:
        registry.register(tool)
    return registry
