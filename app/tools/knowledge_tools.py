"""Static publicity guidance search and local handoff suggestion tools."""

from pydantic import BaseModel, Field

from app.core.enums import ToolRisk
from app.retrieval.hybrid import HybridRetriever
from app.schemas.agent import ToolResult
from app.tools.base import Tool, ToolContext


class KnowledgeSearchInput(BaseModel):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="宣传规范检索问句，如「活动报道发布前核查什么」",
    )


class SearchKnowledgeTool(Tool):
    name = "search_knowledge"
    description = (
        "检索宣传策划、素材采集、写作、审核、隐私安全等静态知识。"
        "不查询活动、稿件、审核任务、素材目录或发布记录的当前结构化状态。"
        "返回的通用原型资料不等于组织正式制度；待组织确认事项必须保留。"
    )
    risk = ToolRisk.READ
    input_model = KnowledgeSearchInput

    def __init__(self, retriever: HybridRetriever) -> None:
        self._retriever = retriever

    async def execute(self, parsed: KnowledgeSearchInput, context: ToolContext) -> ToolResult:
        chunks = await self._retriever.retrieve(parsed.query, top_k=4)
        return ToolResult(
            name=self.name,
            success=True,
            output={
                "chunks": [
                    {"chunk_id": c.chunk_id, "title": c.title, "content": c.content[:400]}
                    for c in chunks
                ]
            },
        )


class EscalateInput(BaseModel):
    reason: str = Field(
        min_length=1,
        max_length=200,
        description="转交组织负责人原因摘要；不要填写未成年人敏感信息",
    )


class EscalateToHumanTool(Tool):
    name = "escalate_to_human"
    description = (
        "创建本地演示升级记录；不连接真实组织工单或联系人。"
        "用于提醒联系组织指定负责人，不得声称已接通人工。"
    )
    risk = ToolRisk.EXTERNAL
    input_model = EscalateInput

    async def execute(self, parsed: EscalateInput, context: ToolContext) -> ToolResult:
        return ToolResult(
            name=self.name,
            success=True,
            output={
                "ticket_id": f"t_{context.session_id[:10]}",
                "queue": "human",
                "reason": parsed.reason,
            },
        )
