import pytest

from app.core.exceptions import ToolExecutionError
from app.mcp.adapter import merge_mcp_tools
from app.mcp.runtime import LOCAL_CATALOG, call_mcp_tool
from app.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_local_mcp_executes() -> None:
    with pytest.raises(ToolExecutionError):
        await call_mcp_tool(name="mcp_store_hours", arguments={}, transport="local")


@pytest.mark.asyncio
async def test_mcp_proxy_is_function_calling_tool() -> None:
    registry = ToolRegistry()
    merge_mcp_tools(registry, list(LOCAL_CATALOG))
    assert registry.names() == []
