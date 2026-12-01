from app.skills.loader import match_skill


def test_match_skill_by_trigger() -> None:
    skill = match_skill("DRAFT-DEMO-001 审核到哪了", "draft_inquiry")
    assert skill is not None
    assert skill["name"] == "draft_tracking"
    assert "get_draft_status" in skill["tools"]


def test_match_skill_by_intent_when_no_trigger() -> None:
    skill = match_skill("查看当前稿件", "review_inquiry")
    assert skill is not None
    assert skill["name"] == "review_handling"


def test_no_skill_for_chitchat() -> None:
    assert match_skill("今天天气真好", "chitchat") is None
