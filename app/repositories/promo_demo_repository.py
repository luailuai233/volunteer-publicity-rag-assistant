"""Single-source repository for the synthetic publicity demo dataset."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import InvalidRequestError
from app.core.request_scope import get_db_session
from app.core.time import utcnow
from app.repositories.models import PromoReviewCommentRow, PromoReviewTaskRow


class PromoDemoRepository:
    """Read immutable JSON fixtures; keep new reviews in the request transaction."""

    def __init__(self, data_dir: str | Path, state_dir: str | Path) -> None:
        self._data_dir = Path(data_dir)
        self._state_dir = Path(state_dir)

    def _load(self, name: str) -> dict:
        path = self._data_dir / name
        if not path.exists():
            raise InvalidRequestError(f"演示数据文件不存在：{name}")
        return json.loads(path.read_text(encoding="utf-8"))

    async def import_legacy_state(self, session: AsyncSession) -> None:
        """Copy appended rows from older JSON state files without modifying them."""
        for name, collection, key, model in (
            ("review_tasks.json", "review_tasks", "review_id", PromoReviewTaskRow),
            ("review_comments.json", "comments", "comment_id", PromoReviewCommentRow),
        ):
            path = self._state_dir / name
            if not path.exists():
                continue
            baseline_ids = {item[key] for item in self._load(name)[collection]}
            payload = json.loads(path.read_text(encoding="utf-8"))
            for item in payload.get(collection, []):
                item_id = item.get(key)
                if not item_id or item_id in baseline_ids:
                    continue
                if model is PromoReviewTaskRow:
                    if await session.get(PromoReviewTaskRow, item_id):
                        continue
                    session.add(
                        PromoReviewTaskRow(
                            review_id=item_id,
                            draft_id=item["draft_id"],
                            status=item["status"],
                            payload=item,
                        )
                    )
                else:
                    if await session.get(PromoReviewCommentRow, item_id):
                        continue
                    session.add(
                        PromoReviewCommentRow(
                            comment_id=item_id,
                            review_id=item["review_id"],
                            payload=item,
                        )
                    )

    async def _review_tasks(self) -> list[dict]:
        baseline = self._load("review_tasks.json")["review_tasks"]
        result = await get_db_session().execute(
            select(PromoReviewTaskRow).order_by(PromoReviewTaskRow.created_at, PromoReviewTaskRow.review_id)
        )
        return [*baseline, *(row.payload for row in result.scalars())]

    async def _review_comments(self) -> list[dict]:
        baseline = self._load("review_comments.json")["comments"]
        result = await get_db_session().execute(
            select(PromoReviewCommentRow).order_by(
                PromoReviewCommentRow.created_at, PromoReviewCommentRow.comment_id
            )
        )
        return [*baseline, *(row.payload for row in result.scalars())]

    @staticmethod
    def _demo(payload: dict) -> dict:
        return {"dataset_type": "synthetic_demo_only", "demo_notice": "以下为本地虚构演示数据，不代表真实支教团、学校、审批系统或公众号。", **payload}

    @staticmethod
    def _one(items: list[dict], key: str, value: str, label: str) -> dict:
        row = next((item for item in items if item.get(key) == value), None)
        if row is None:
            raise InvalidRequestError(f"未找到{label}：{value}")
        return deepcopy(row)

    async def search_activities(self, query: str, status: str | None = None) -> dict:
        needle = query.casefold()
        items = self._load("activities.json")["activities"]
        matches = [
            deepcopy(item)
            for item in items
            if needle in f"{item.get('name', '')}{item.get('summary', '')}".casefold()
            and (status is None or item.get("status") == status)
        ]
        return self._demo({"activities": matches})

    async def get_activity_detail(self, activity_id: str) -> dict:
        item = self._one(
            self._load("activities.json")["activities"], "activity_id", activity_id, "活动"
        )
        return self._demo({"activity": item})

    async def list_drafts(self, activity_id: str | None, status: str | None) -> dict:
        items = self._load("drafts.json")["drafts"]
        matches = [
            deepcopy(item)
            for item in items
            if (activity_id is None or item.get("activity_id") == activity_id)
            and (status is None or item.get("status") == status)
        ]
        return self._demo({"drafts": matches})

    async def get_draft_status(self, draft_id: str) -> dict:
        draft = self._one(self._load("drafts.json")["drafts"], "draft_id", draft_id, "稿件")
        tasks = [
            deepcopy(item)
            for item in await self._review_tasks()
            if item.get("draft_id") == draft_id
        ]
        return self._demo({"draft": draft, "review_tasks": tasks})

    async def list_review_tasks(self, status: str | None, draft_id: str | None) -> dict:
        items = await self._review_tasks()
        matches = [
            deepcopy(item)
            for item in items
            if (status is None or item.get("status") == status)
            and (draft_id is None or item.get("draft_id") == draft_id)
        ]
        return self._demo({"review_tasks": matches})

    async def get_review_task_detail(self, review_id: str) -> dict:
        task = self._one(
            await self._review_tasks(), "review_id", review_id, "审核任务"
        )
        comments = [
            deepcopy(item)
            for item in await self._review_comments()
            if item.get("review_id") == review_id
        ]
        return self._demo({"review_task": task, "comments": comments})

    async def list_activity_assets(self, activity_id: str) -> dict:
        await self.get_activity_detail(activity_id)
        items = [
            deepcopy(item)
            for item in self._load("asset_catalog.json")["assets"]
            if item.get("activity_id") == activity_id
        ]
        return self._demo({"assets": items, "media_files_included": False})

    async def get_publication_record(self, draft_id: str) -> dict:
        await self.get_draft_status(draft_id)
        records = [
            deepcopy(item)
            for item in self._load("publication_records.json")["records"]
            if item.get("draft_id") == draft_id
        ]
        return self._demo({"publication_records": records})

    async def create_review_request(
        self, draft_id: str, review_type: str, note: str, *, trace_id: str
    ) -> dict:
        await self.get_draft_status(draft_id)
        task = {
                "review_id": f"REVIEW-DEMO-{uuid4().hex[:12].upper()}",
                "draft_id": draft_id,
                "status": "pending",
                "review_type": review_type,
                "assigned_role": "宣传负责人（演示角色，真实岗位待组织确认）",
                "review_notes": [note] if note else [],
                "decision": None,
                "decided_at": None,
                "created_at": utcnow().isoformat(),
                "trace_id": trace_id,
        }
        get_db_session().add(
            PromoReviewTaskRow(
                review_id=task["review_id"],
                draft_id=draft_id,
                status="pending",
                payload=task,
            )
        )
        await get_db_session().flush()
        return self._demo({"review_task": task, "external_system_called": False})

    async def add_review_comment(
        self, review_id: str, comment: str, *, trace_id: str
    ) -> dict:
        await self.get_review_task_detail(review_id)
        row = {
                "comment_id": f"COMMENT-DEMO-{uuid4().hex[:12].upper()}",
                "review_id": review_id,
                "author_role": "当前操作者（演示）",
                "text": comment,
                "created_at": utcnow().isoformat(),
                "trace_id": trace_id,
        }
        get_db_session().add(
            PromoReviewCommentRow(
                comment_id=row["comment_id"],
                review_id=review_id,
                payload=row,
            )
        )
        await get_db_session().flush()
        return self._demo(
            {
                "comment": row,
                "review_status_changed": False,
                "publication_changed": False,
            }
        )
