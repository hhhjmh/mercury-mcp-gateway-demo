"""NOT_RUN. M7 only, fresh local Nacos, two Java fixtures and dedicated Gateway policy."""

import asyncio
from contextlib import asynccontextmanager
import json
import os
import subprocess
import sys
from uuid import uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest

from mercury_mcp import ServerConfig, registry

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("MERCURY_M4_LIVE") != "isolated", reason="requires dedicated M7 environment"
    ),
]
PY = "mercury-orders-python"
JAVA = "mercury-orders"
TOOLS = ("queryOrder", "describeStatus")
NACOS = "http://127.0.0.1:8848/nacos/v3/admin/ai/mcp"
GATEWAY = "http://127.0.0.1:8080"
HEADERS = {"Authorization": "Bearer admin-token"}


def catalog_headers():
    return {"X-Mercury-Catalog-Key": os.environ["MERCURY_CATALOG_KEY"]}


@asynccontextmanager
async def client(port):
    headers = HEADERS if port == 8080 else {}
    async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=20) as http:
        async with streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as (
            rx,
            tx,
            _,
        ):
            async with ClientSession(rx, tx) as session:
                await session.initialize()
                yield session


async def eventually(condition, timeout=90):
    end = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < end:
        if await condition():
            return
        await asyncio.sleep(0.5)
    raise AssertionError("M4 fixture did not converge")


@asynccontextmanager
async def child(directory, port=18088, *args, fails=False):
    stop = directory / f"{uuid4()}.stop"
    output = stop.with_suffix(".log")
    with output.open("wb") as log:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-X",
            "utf8",
            "-u",
            "-m",
            "order_server",
            "--port",
            str(port),
            "--stop-file",
            str(stop),
            *args,
            cwd=directory,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            if fails:
                assert await asyncio.wait_for(proc.wait(), 50) != 0
                assert "registration failed" in output.read_text(encoding="utf8")
            else:

                async def ready():
                    assert proc.returncode is None, f"child exited, see {output}"
                    prefix = "listening" if "--no-nacos" in args else "registered"
                    return f"{prefix} {PY} port={port}" in output.read_text(encoding="utf8")

                await eventually(ready, 55)
            yield proc, output
        finally:
            if proc.returncode is None:
                stop.touch()
                try:
                    assert await asyncio.wait_for(proc.wait(), 20) == 0
                finally:
                    if proc.returncode is None:
                        proc.kill()
                        await proc.wait()
            elif not fails and "--simulate" not in args and proc.returncode != 0:
                assert getattr(proc, "_m4_crash", False), "unexpected child exit"
            text = output.read_text(encoding="utf8")
            for marker in (
                "Task was destroyed",
                "was never awaited",
                "Unclosed client",
                "DEMO-1",
                "DEMO-2",
                "sensitive-test-token",
                "SHIPPED",
            ):
                assert marker not in text


async def catalog(http, ports):
    response = await http.get("http://127.0.0.1:19000/admin/mcp/tools", headers=catalog_headers())
    rows = [row for row in response.raise_for_status().json() if row["mcpServer"] == PY]
    if sorted(row["toolName"] for row in rows) != sorted(TOOLS):
        return False
    for row in rows:
        if (
            sorted(i["port"] for i in row["instances"]) != sorted(ports)
            or row["callable"] != bool(ports)
            or row["gatewayRegistered"] != bool(ports)
            or not row["outputSchema"]["properties"]
        ):
            return False
    return True


async def verify_state(http, naming, ports):
    async def matches():
        info = await naming.grpc_client_proxy.query_instance_of_service(
            PY + "::1.0.0", "DEFAULT_GROUP", "", False
        )
        hosts = info.hosts if info and info.hosts else []
        return (
            sorted(i.port for i in hosts) == sorted(ports)
            and all(i.healthy and i.enabled and i.weight > 0 for i in hosts)
            and await catalog(http, ports)
        )

    await eventually(matches)
    response = await http.get(NACOS, params={"namespaceId": "public", "mcpName": PY})
    spec = response.raise_for_status().json()["data"]["toolSpec"]
    assert sorted(item["name"] for item in spec["tools"]) == sorted(TOOLS)
    for name in TOOLS:
        assert json.loads(spec["toolsMeta"][name]["invokeContext"][registry.OUTPUT])["type"] == "object"


def test_install_register_restart_and_instances(tmp_path):
    async def run():
        cfg = ServerConfig(name=PY, port=18088)
        naming = registry._naming(cfg, str(tmp_path))
        try:
            await naming.grpc_client_proxy.start()
            async with httpx.AsyncClient(trust_env=False) as http:
                async with child(tmp_path):
                    await verify_state(http, naming, [18088])
                    async with child(tmp_path, 18089):
                        await verify_state(http, naming, [18088, 18089])
                    await verify_state(http, naming, [18088])
                    async with child(tmp_path, 18089) as (process, _):
                        await verify_state(http, naming, [18088, 18089])
                        process._m4_crash = True
                        process.kill()
                        assert await process.wait() != 0
                    await verify_state(http, naming, [18088])
                await verify_state(http, naming, [])
                async with child(tmp_path):
                    await verify_state(http, naming, [18088])
                await verify_state(http, naming, [])
                async with child(tmp_path, 18088, "--server-addr", "127.0.0.1:1", fails=True):
                    await verify_state(http, naming, [])
        finally:
            await registry._shutdown(naming)

    asyncio.run(run())


def text_json(result):
    value = json.loads(result.content[0].text)
    return json.loads(value) if isinstance(value, str) else value


def test_direct_contract_and_simulation(tmp_path):
    async def run():
        async with child(tmp_path, 18088, "--no-nacos", "--simulate") as (_, output):
            for name, port in ((JAVA, 18090), (PY, 18088)):
                async with client(port) as session:
                    tools = {item.name: item for item in (await session.list_tools()).tools}
                    assert set(tools) == set(TOOLS)
                    order = tools["queryOrder"]
                    assert order.inputSchema["required"] == ["orderId"]
                    assert order.inputSchema["properties"]["orderId"]["type"] == "string"
                    assert set(order.outputSchema["required"]) == {"orderId", "status", "source"}
                    assert all(v["type"] == "string" for v in order.outputSchema["properties"].values())
                    result = await session.call_tool("queryOrder", {"orderId": "DEMO-1"})
                    assert not result.isError and result.structuredContent == text_json(result)
                    assert result.structuredContent == {
                        "orderId": "DEMO-1",
                        "status": "SHIPPED",
                        "source": name,
                    }
                    assert result.meta["requestId"] and result.meta["traceId"]
                    for args, code in (
                        ({}, "INVALID_ARGUMENT"),
                        ({"orderId": 1}, "INVALID_ARGUMENT"),
                        ({"orderId": "DEMO-1", "extra": 0}, "INVALID_ARGUMENT"),
                        ({"orderId": "DEMO-2"}, "ACCESS_DENIED"),
                    ):
                        denied = await session.call_tool("queryOrder", args)
                        assert denied.isError is True and text_json(denied)["code"] == code
                        assert text_json(denied)["requestId"] == denied.meta["requestId"]
            lines = output.read_text(encoding="utf8").splitlines()
            assert sum("tool=queryOrder" in line and "dispatched=True" in line for line in lines) == 1

    asyncio.run(run())


async def ready_catalog(http):
    await eventually(lambda: catalog(http, [18088]))


def test_same_gateway_and_same_named_tools(tmp_path):
    async def run():
        async with child(tmp_path), httpx.AsyncClient(trust_env=False) as http:
            await ready_catalog(http)
            async with client(8080) as gateway:
                tools = (await gateway.list_tools()).tools
                for service in (JAVA, PY):
                    for tool in TOOLS:
                        assert sum(item.name == service + "_tools_" + tool for item in tools) == 1
                    result = await gateway.call_tool(
                        service + "_tools_describeStatus", {"query": {"language": "zh"}}
                    )
                    assert not result.isError and text_json(result) == {
                        "code": "SHIPPED",
                        "label": "已发货",
                    }

    asyncio.run(run())


@pytest.mark.parametrize("name,port", [(JAVA, 18086), (PY, 18088)])
def test_m3_p1_01_gateway_preserves_failure(tmp_path, name, port):
    async def run():
        async with child(tmp_path), httpx.AsyncClient(trust_env=False) as http:
            await ready_catalog(http)
            async with client(port) as direct, client(8080) as gateway:
                # A valid input must reach the downstream data guard even after M5.
                args = {"orderId": "DEMO-2"}
                denied = await direct.call_tool(
                    "queryOrder",
                    args,
                    meta={
                        "token": "sensitive-test-token",
                        "applicationId": "order-demo",
                        "serviceId": "mercury-gateway",
                    },
                )
                assert denied.isError is True and text_json(denied)["code"] == "UNAUTHENTICATED"
                forwarded = await gateway.call_tool(name + "_tools_queryOrder", args)
                assert forwarded.isError is True, (
                    "M3-P1-01: Gateway converted a real failure to success"
                )
                assert text_json(forwarded)["code"] == "ACCESS_DENIED"
                assert forwarded.meta["requestId"] and forwarded.meta["traceId"]

    asyncio.run(run())


@pytest.mark.skipif(
    os.getenv("MERCURY_M4_OUTAGE") != "isolated", reason="separate controlled M7 outage"
)
def test_outage_and_recovery(tmp_path):
    async def run():
        async with child(tmp_path) as (proc, _), httpx.AsyncClient(trust_env=False, timeout=3) as http:
            await ready_catalog(http)
            print("M7: stop only the isolated Nacos fixture now", flush=True)

            async def offline():
                try:
                    await http.get(NACOS, params={"namespaceId": "public", "mcpName": PY})
                    return False
                except httpx.TransportError:
                    rows = (
                        (
                            await http.get(
                                "http://127.0.0.1:19000/admin/mcp/tools", headers=catalog_headers()
                            )
                        )
                        .raise_for_status()
                        .json()
                    )
                    return not any(row["mcpServer"] == PY and row["callable"] for row in rows)

            await eventually(offline, 180)
            print("M7: restart the same Nacos fixture with its definitions now", flush=True)
            await eventually(lambda: catalog(http, [18088]), 180)
            assert proc.returncode is None
            async with client(8080) as gateway:
                result = await gateway.call_tool(
                    PY + "_tools_describeStatus", {"query": {"language": "en"}}
                )
                assert not result.isError and text_json(result)["label"] == "Shipped"

    asyncio.run(run())
