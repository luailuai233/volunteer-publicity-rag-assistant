"""Knowledge tools: policy search, coupons, warranty and escalation."""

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


class CouponInput(BaseModel):
    user_id: str | None = Field(
        default=None,
        max_length=64,
        description="当前用户 ID，如 u_demo；不要填邮箱或手机号。省略则返回通用券规则",
    )


class WarrantyInput(BaseModel):
    sku: str = Field(
        min_length=2,
        max_length=32,
        description="商品 SKU，如 SKU-A1；不要填商品中文名",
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


class GetCouponTool(Tool):
    name = "get_coupon"
    description = (
        "查询当前可领/可叠优惠券的结构化规则（券码与叠加说明）。只读，不会自动领券。"
        "何时用：有什么券、能不能叠、满减、包邮券。"
        "何时不用：查订单实付金额用 get_order；一般促销文案可用 search_knowledge，但券码与叠用规则优先本工具。"
        "优先使用 get_coupon 当问券/叠用；search_knowledge 仅作补充政策。"
        "参数 user_id 可选：当前登录用户 ID，例 u_demo；不要填邮箱（user@example.com）或手机号。不填则返回通用规则。"
        "返回 coupons[{code, desc}]，如 NEW10/SHIP0；不要承诺用户账户里已经领到这些券。"
    )
    risk = ToolRisk.READ
    input_model = CouponInput

    async def execute(self, parsed: CouponInput, context: ToolContext) -> ToolResult:
        return ToolResult(
            name=self.name,
            success=True,
            output={
                "coupons": [
                    {"code": "NEW10", "desc": "新客满 99 减 10，不与品类券叠用"},
                    {"code": "SHIP0", "desc": "满 59 包邮，偏远地区除外"},
                ]
            },
        )


class GetWarrantyTool(Tool):
    name = "get_warranty"
    description = (
        "按 SKU 返回保修月数与免责摘要（结构化，非全文政策）。"
        "何时用：已知 sku，问这件保修多久、人为损坏管不管。"
        "何时不用：不知 sku 时用 search_knowledge 查通用保修政策；价格规格用 get_product_detail。"
        "优先：有 sku → 本工具；无 sku 问保修政策 → search_knowledge。"
        "参数 sku：例 SKU-A1，不是商品中文名或 order_id。"
        "返回 {sku, warranty_months, note}；后续回答不要承诺超出 note 的范围（如人为损坏在保）。"
    )
    risk = ToolRisk.READ
    input_model = WarrantyInput

    async def execute(self, parsed: WarrantyInput, context: ToolContext) -> ToolResult:
        return ToolResult(
            name=self.name,
            success=True,
            output={
                "sku": parsed.sku,
                "warranty_months": 12,
                "note": "人为损坏不在保，电子凭证见订单详情",
            },
        )


class EscalateInput(BaseModel):
    reason: str = Field(
        min_length=1,
        max_length=200,
        description="转人工原因摘要，如「用户要求值班经理介入」；不要填 order_id 代替原因",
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
