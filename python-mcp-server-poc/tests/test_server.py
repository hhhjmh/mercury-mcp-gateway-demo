import asyncio
import json

import httpx
import pytest

from registry import NAME, publish, specification
from server import mcp


def test_sdk_contract():
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == {"queryOrder", "queryResult"}
    for tool in tools:
        key = "taskId" if tool.name == "queryResult" else "orderId"
        assert tool.inputSchema["required"] == [key]
        assert tool.inputSchema["properties"][key]["type"] == "string"
        assert set(tool.outputSchema["required"]) == {key, "status", "source"}
        content, structured = asyncio.run(mcp.call_tool(tool.name, {key: "fixture"}))
        assert structured == json.loads(content[0].text)
        assert structured["source"] == NAME and structured[key] == "fixture"


def test_preserve_disabled():
    tools = asyncio.run(mcp.list_tools())
    old = {"toolsMeta": {"queryOrder": {"enabled": False, "invokeContext": {"stamp": "v1"}}}}
    spec = specification(tools, old)
    order = spec["toolsMeta"]["queryOrder"]
    assert not order["enabled"] and order["invokeContext"]["stamp"] == "v1"
    assert "orderId" in json.loads(order["invokeContext"]["mercury.outputSchema"])["required"]
    assert specification(tools, spec) == spec


def test_reject_foreign_reference():
    async def run():
        def foreign(request):
            assert request.method == "GET"
            ref = {"namespaceId": "foreign"}
            return httpx.Response(200, json={"data": {"remoteServerConfig": {"serviceRef": ref}}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(foreign)) as client:
            with pytest.raises(ValueError, match="reference"):
                await publish(client, await mcp.list_tools(), "public")

    asyncio.run(run())
