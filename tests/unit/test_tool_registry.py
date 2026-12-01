from app.tools.factory import build_tool_registry


def test_registry_has_publicity_tools_only() -> None:
    class _Retriever:
        pass

    registry = build_tool_registry(_Retriever())  # type: ignore[arg-type]
    assert set(registry.names()) == {
        "search_activities",
        "get_activity_detail",
        "list_drafts",
        "get_draft_status",
        "list_review_tasks",
        "get_review_task_detail",
        "list_activity_assets",
        "get_publication_record",
        "create_review_request",
        "add_review_comment",
        "search_knowledge",
        "escalate_to_human",
    }
    assert "get_draft_status" in registry.names()
    assert "escalate_to_human" in registry.names()
