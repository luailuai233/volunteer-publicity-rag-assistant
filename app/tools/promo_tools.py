"""Publicity and activity-operation tools backed by synthetic local JSON."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.core.enums import ToolRisk
from app.repositories.promo_demo_repository import PromoDemoRepository
from app.schemas.agent import ToolResult
from app.tools.base import Tool, ToolContext

DemoId = str


class PromoTool(Tool):
    def __init__(self, repository: PromoDemoRepository) -> None:
        self.repository = repository

    def result(self, output: dict) -> ToolResult:
        return ToolResult(name=self.name, success=True, output=output, risk=self.risk)


class ActivitySearchInput(BaseModel):
    # Empty search lists all activities in the small synthetic dataset.
    query: str = Field(default="", max_length=100)
    status: Literal["planned", "in_progress", "completed", "cancelled"] | None = None


class ActivityIdInput(BaseModel):
    activity_id: str = Field(pattern=r"^ACT-DEMO-[A-Za-z0-9-]+$", max_length=64)


class DraftListInput(BaseModel):
    activity_id: str | None = Field(default=None, max_length=64)
    status: Literal["draft", "pending_review", "approved", "published", "rejected"] | None = None


class DraftIdInput(BaseModel):
    draft_id: str = Field(pattern=r"^DRAFT-DEMO-[A-Za-z0-9-]+$", max_length=64)


class ReviewListInput(BaseModel):
    status: Literal["pending", "approved", "rejected"] | None = None
    draft_id: str | None = Field(default=None, max_length=64)


class ReviewIdInput(BaseModel):
    review_id: str = Field(pattern=r"^REVIEW-DEMO-[A-Za-z0-9-]+$", max_length=64)


class CreateReviewInput(BaseModel):
    draft_id: str = Field(pattern=r"^DRAFT-DEMO-[A-Za-z0-9-]+$", max_length=64)
    review_type: Literal["fact_check", "privacy_check", "pre_publish_review"]
    note: str = Field(default="", max_length=500)


class AddCommentInput(BaseModel):
    review_id: str = Field(pattern=r"^REVIEW-DEMO-[A-Za-z0-9-]+$", max_length=64)
    comment: str = Field(min_length=1, max_length=500)


class SearchActivitiesTool(PromoTool):
    name = "search_activities"
    description = "按名称或主题搜索本地虚构活动；只读，不查询真实学校系统。"
    risk = ToolRisk.READ
    input_model = ActivitySearchInput

    async def execute(self, parsed: ActivitySearchInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.search_activities(parsed.query, parsed.status))


class GetActivityDetailTool(PromoTool):
    name = "get_activity_detail"
    description = "按 ACT-DEMO 编号读取活动事实与统计口径；返回值均为演示数据。"
    risk = ToolRisk.READ
    input_model = ActivityIdInput

    async def execute(self, parsed: ActivityIdInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.get_activity_detail(parsed.activity_id))


class ListDraftsTool(PromoTool):
    name = "list_drafts"
    description = "按活动或状态列出演示稿件。"
    risk = ToolRisk.READ
    input_model = DraftListInput

    async def execute(self, parsed: DraftListInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.list_drafts(parsed.activity_id, parsed.status))


class GetDraftStatusTool(PromoTool):
    name = "get_draft_status"
    description = "按 DRAFT-DEMO 编号查询稿件状态、待核验项和关联审核任务。"
    risk = ToolRisk.READ
    input_model = DraftIdInput

    async def execute(self, parsed: DraftIdInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.get_draft_status(parsed.draft_id))


class ListReviewTasksTool(PromoTool):
    name = "list_review_tasks"
    description = "按稿件或状态列出演示审核任务；不改变审核结论。"
    risk = ToolRisk.READ
    input_model = ReviewListInput

    async def execute(self, parsed: ReviewListInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.list_review_tasks(parsed.status, parsed.draft_id))


class GetReviewTaskDetailTool(PromoTool):
    name = "get_review_task_detail"
    description = "读取审核任务和已追加备注；只读。"
    risk = ToolRisk.READ
    input_model = ReviewIdInput

    async def execute(self, parsed: ReviewIdInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.get_review_task_detail(parsed.review_id))


class ListActivityAssetsTool(PromoTool):
    name = "list_activity_assets"
    description = "列出活动素材元数据与演示授权状态，不返回媒体文件或真实授权凭证。"
    risk = ToolRisk.READ
    input_model = ActivityIdInput

    async def execute(self, parsed: ActivityIdInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.list_activity_assets(parsed.activity_id))


class GetPublicationRecordTool(PromoTool):
    name = "get_publication_record"
    description = "按稿件编号查询本地虚构发布记录和演示指标。"
    risk = ToolRisk.READ
    input_model = DraftIdInput

    async def execute(self, parsed: DraftIdInput, context: ToolContext) -> ToolResult:
        return self.result(await self.repository.get_publication_record(parsed.draft_id))


class CreateReviewRequestTool(PromoTool):
    name = "create_review_request"
    description = "为演示稿件创建本地审核任务；仅在人工确认后执行，不连接真实审批系统。"
    risk = ToolRisk.WRITE
    input_model = CreateReviewInput

    async def execute(self, parsed: CreateReviewInput, context: ToolContext) -> ToolResult:
        return self.result(
            await self.repository.create_review_request(
                parsed.draft_id, parsed.review_type, parsed.note, trace_id=context.trace_id
            )
        )


class AddReviewCommentTool(PromoTool):
    name = "add_review_comment"
    description = "向演示审核任务追加备注；不能批准稿件、修改结论或发布内容。"
    risk = ToolRisk.WRITE
    input_model = AddCommentInput

    async def execute(self, parsed: AddCommentInput, context: ToolContext) -> ToolResult:
        return self.result(
            await self.repository.add_review_comment(
                parsed.review_id, parsed.comment, trace_id=context.trace_id
            )
        )
