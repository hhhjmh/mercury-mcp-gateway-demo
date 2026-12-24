"""M1 regression through the installed Starter. NOT_RUN until M7."""

import asyncio
import json

from server import NAME, create_server


def test_sdk_contract():
    async def run():
        for port in (18084, 18085):
            mcp = create_server(port)
            assert mcp.config.port == port and mcp.config.endpoint == "/mcp"
            assert mcp.config.name == NAME == "mercury-python-demo"
            tools = await mcp.list_tools()
            assert {tool.name for tool in tools} == {"queryOrder", "queryResult"}
            for tool in tools:
                key = "taskId" if tool.name == "queryResult" else "orderId"
                assert tool.inputSchema["required"] == [key]
                assert tool.inputSchema["properties"][key]["type"] == "string"
                assert set(tool.outputSchema["required"]) == {key, "status", "source"}
                result = await mcp.call_tool(tool.name, {key: "fixture"})
                assert not result.isError and result.structuredContent == json.loads(
                    result.content[0].text
                )
                assert result.structuredContent == {
                    key: "fixture",
                    "source": NAME,
                    "status": "COMPLETED" if key == "taskId" else "SHIPPED",
                }

    asyncio.run(run())
