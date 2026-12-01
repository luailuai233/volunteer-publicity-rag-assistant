import pytest
from pydantic import BaseModel, Field

from app.agents.nodes.executor import execute_with_fallback
from app.core.enums import ToolRisk
from app.core.exceptions import ToolExecutionError
from app.schemas.agent import PlanStep, ToolResult
from app.tools.base import Tool, ToolContext
from app.tools.registry import ToolRegistry


class _Query(BaseModel):
    query: str = Field(default="")


class _FailingBusinessLookup(Tool):
    name = "get_draft_status"
    description = "fail"
    risk = ToolRisk.READ
    input_model = _Query

    async def execute(self, parsed: BaseModel, context: ToolContext) -> ToolResult:
        raise ToolExecutionError("draft not found")


class _Knowledge(Tool):
    name = "search_knowledge"
    description = "kb"
    risk = ToolRisk.READ
    input_model = _Query

    async def execute(self, parsed: BaseModel, context: ToolContext) -> ToolResult:
        return ToolResult(name=self.name, success=True, output={"chunks": []})


@pytest.mark.asyncio
async def test_business_state_failure_does_not_fall_back_to_static_knowledge() -> None:
    registry = ToolRegistry()
    registry.register(_FailingBusinessLookup())
    registry.register(_Knowledge())
    with pytest.raises(ToolExecutionError):
        await execute_with_fallback(
            registry.get("get_draft_status"),
            PlanStep(
                step_id=1,
                goal="draft",
                tool_name="get_draft_status",
                arguments={"query": "x"},
            ),
            ToolContext(user_id="u", session_id="s", trace_id="t"),
            registry,
            "DRAFT-DEMO-NOT-FOUND",
        )
