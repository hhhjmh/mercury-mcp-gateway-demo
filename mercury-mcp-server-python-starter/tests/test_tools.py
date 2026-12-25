"""M4-01/02 installation and simulated callers. NOT_RUN until M7."""

import asyncio
import json
import logging
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

import pytest
import mercury_mcp
import order_server
import server as poc
from mercury_mcp.identity import FIELD, gateway_verifier
from mercury_mcp import ErrorCode, InvocationContext, MercuryMCP, ToolFailure, TrustedCaller
from pydantic import BaseModel


def error(result, code):
    assert result.isError is True and result.structuredContent is None
    assert result.meta["requestId"] and result.meta["traceId"]
    assert json.loads(result.content[0].text) == {"code": code, **result.meta}


def test_installed_outside_checkout():
    for module in (mercury_mcp, order_server, poc):
        assert Path(module.__file__).is_relative_to(sys.prefix)
    assert all(hasattr(mercury_mcp, name) for name in mercury_mcp.__all__)


def test_configuration_and_names():
    for settings in (
        {"name": "bad_tools"},
        {"port": 0},
        {"server_addr": "nacos:0"},
        {"host": "0.0.0.0"},
        {"simulate_application": "demo"},
        {"simulate_application": "demo", "nacos_enabled": False, "host": "0.0.0.0"},
        {"simulate_application": "demo", "nacos_enabled": False, "environment": "prod"},
    ):
        with pytest.raises(ValueError):
            MercuryMCP(**({"name": "fixture", "port": 8888} | settings))
    app = MercuryMCP("fixture", 8888, host="0.0.0.0", register_host="127.0.0.1")
    assert app.config.ip == "127.0.0.1"
    with pytest.raises(ValueError, match="loopback"):
        app._app()

    @app.tool()
    def hello() -> str:
        return "hello"

    for name in ("hello", "", "bad name", "other_tools_hello", "tools_bad"):
        with pytest.raises(ValueError):
            app.tool(name=name)(hello)


def test_order_contract():
    async def run():
        server = order_server.create_server(simulate=True, nacos_enabled=False)
        tools = {tool.name: tool for tool in await server.list_tools()}
        assert set(tools) == {"queryOrder", "describeStatus"}
        tool = tools["queryOrder"]
        assert tool.inputSchema["required"] == ["orderId"]
        assert tool.inputSchema["additionalProperties"] is False
        assert set(tool.outputSchema["required"]) == {"orderId", "status", "source"}
        result = await server.call_tool("queryOrder", {"orderId": "DEMO-1"})
        assert not result.isError and result.structuredContent == json.loads(result.content[0].text)
        assert result.structuredContent == {
            "orderId": "DEMO-1",
            "status": "SHIPPED",
            "source": server.config.name,
        }
        error(await server.call_tool("queryOrder", {"orderId": "DEMO-2"}), "ACCESS_DENIED")
        for value in ({}, {"orderId": 2}, {"orderId": None}, {"orderId": "DEMO-1", "admin": True}):
            error(await server.call_tool("queryOrder", value), "INVALID_ARGUMENT")
        for nested in ({}, {"language": 1}, '{"language":"zh"}', {"language": "en", "extra": 1}):
            error(await server.call_tool("describeStatus", {"query": nested}), "INVALID_ARGUMENT")
        direct = order_server.create_server(nacos_enabled=False)
        error(await direct.call_tool("queryOrder", {"orderId": "DEMO-1"}), "UNAUTHENTICATED")
        status = await direct.call_tool("describeStatus", {"query": {"language": "zh"}})
        assert status.structuredContent == {"code": "SHIPPED", "label": "已发货"}

    asyncio.run(run())


class Output(BaseModel):
    value: str


def test_stage_errors_and_no_replay(caplog):
    secret = "fixture-TOKEN-never-log"
    calls = []
    caller = None
    caplog.set_level(logging.INFO)

    async def verify(request, name):
        return caller

    server = MercuryMCP(
        "fixture", 8888, verifier=verify, data_access=lambda ctx, args: args["kind"] != "denied"
    )

    @server.tool()
    def probe(kind: str, ctx: InvocationContext, optional: int = 1) -> Output:
        calls.append((ctx.request_id, kind, optional))
        if kind == "business":
            raise ToolFailure()
        if kind == "downstream":
            raise ToolFailure(ErrorCode.DOWNSTREAM_ERROR)
        if kind == "timeout":
            raise TimeoutError(secret)
        if kind == "unexpected":
            raise ValueError(secret)
        if kind == "invalid-output":
            return {"value": 10}
        return Output(value=secret)

    async def run():
        nonlocal caller
        args = {"kind": secret}
        error(await server.call_tool("probe", args | {"userId": "admin"}), "UNAUTHENTICATED")
        caller = TrustedCaller(service_id="other", application_id="app")
        error(await server.call_tool("probe", args), "UNAUTHENTICATED")
        caller = TrustedCaller(
            service_id="mercury-gateway",
            application_id="app",
            user_id="alice",
            department_id="sales",
            roles={"agent"},
            trace_id="trusted-1",
        )
        for invalid in ({}, args | {"ctx": {}}, args | {"optional": "1"}, args | {"optional": True}):
            error(await server.call_tool("probe", invalid), "INVALID_ARGUMENT")
        error(await server.call_tool("probe", {"kind": "denied"}), "ACCESS_DENIED")
        assert calls == []
        for kind, code in (
            ("business", "BUSINESS_ERROR"),
            ("downstream", "DOWNSTREAM_ERROR"),
            ("timeout", "TIMEOUT"),
            ("unexpected", "INTERNAL_ERROR"),
            ("invalid-output", "INTERNAL_ERROR"),
        ):
            failed = await server.call_tool("probe", {"kind": kind})
            error(failed, code)
            assert failed.meta["requestId"] == calls[-1][0] and secret not in str(failed)
        ok = await server.call_tool("probe", args)
        assert ok.meta["traceId"] == "trusted-1" and ok.structuredContent["value"] == secret
        assert len(calls) == 6 and calls[-1] == (ok.meta["requestId"], secret, 1)
        assert len({call[0] for call in calls}) == len(calls)
        assert all(caplog.text.count(call[0]) == 1 for call in calls)
        assert "phase=output dispatched=True result=INTERNAL_ERROR" in caplog.text
        assert secret not in caplog.text
        no_policy = MercuryMCP("fixture", 8889, verifier=verify)
        no_policy.tool()(probe)
        error(await no_policy.call_tool("probe", args), "ACCESS_DENIED")
        assert len(calls) == 6

    asyncio.run(run())


def test_concurrent_context_and_cancellation():
    async def run():
        started = asyncio.Event()
        seen = []
        identities = iter(["a", "b", "cancel", "fail", None])

        async def verify(request, name):
            app = next(identities)
            if app:
                return TrustedCaller(
                    service_id="mercury-gateway", application_id=app, trace_id="bad\ntrace"
                )

        server = MercuryMCP("fixture", 8888, verifier=verify, data_access=lambda context, data: True)

        @server.tool()
        async def read(context: InvocationContext) -> str:
            try:
                await asyncio.sleep(0)
                if context.application_id == "cancel":
                    started.set()
                    await asyncio.Event().wait()
                if context.application_id == "fail":
                    raise ToolFailure()
                return context.application_id
            finally:
                seen.append(context.request_id)

        first, second = await asyncio.gather(server.call_tool("read", {}), server.call_tool("read", {}))
        assert [first.content[0].text, second.content[0].text] == ["a", "b"]
        assert first.meta["requestId"] == first.meta["traceId"]
        task = asyncio.create_task(server.call_tool("read", {}))
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        error(await server.call_tool("read", {}), "BUSINESS_ERROR")
        error(await server.call_tool("read", {}), "UNAUTHENTICATED")
        assert len(set(seen)) == len(seen) == 4

    asyncio.run(run())


def test_signed_order_metadata(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = tmp_path / "public.pem"
    public.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    # Supply only the SDK metadata envelope. Use the installed verifier and order policy.
    meta = SimpleNamespace(model_extra={})
    request = SimpleNamespace(meta=meta)
    orders = order_server.create_server(
        nacos_enabled=False, gateway_public_key=None, verifier=lambda _, name: verify(request, name)
    )
    verify = gateway_verifier(orders.config, public)

    async def run():
        now = int(time.time())
        claims = dict(
            iss=orders.config.gateway_service_id,
            aud=orders.config.name,
            serverId=orders.config.name,
            namespace=orders.config.namespace,
            environment=orders.config.environment,
            applicationId="order-demo",
            kind="USER",
            userId="buyer",
            departmentId="orders",
            roles=["reader"],
            toolName="queryOrder",
            traceId="trace",
            requestId="parent",
            iat=now,
            exp=now + 30,
            policyVersion=7,
        )

        def sign(body):
            meta.model_extra[FIELD] = jwt.encode(
                body, key, algorithm="RS256", headers={"typ": "mercury-call+jwt"}
            )

        sign(claims)
        assert verify(request, "queryOrder") == TrustedCaller(
            service_id=orders.config.gateway_service_id,
            application_id="order-demo",
            user_id="buyer",
            department_id="orders",
            roles={"reader"},
            trace_id="trace",
            parent_request_id="parent",
            policy_version=7,
        )
        for args, code in (
            ({}, "INVALID_ARGUMENT"),
            ({"orderId": "DEMO-2"}, "ACCESS_DENIED"),
            ({"orderId": "DEMO-1"}, None),
        ):
            result = await orders.call_tool("queryOrder", args)
            rid = result.meta["requestId"]
            assert rid and rid not in ("trace", "parent")
            fields = dict(requestId=rid, traceId="trace", parentRequestId="parent")
            assert result.meta == {**fields, "mercury/executed": code is None}
            assert result.meta["mercury/executed"] is (code is None)
            assert result.isError is (code is not None)
            if code:
                assert result.structuredContent is None
                assert json.loads(result.content[0].text) == {"code": code, **fields}
            else:
                assert result.structuredContent == {
                    **args,
                    "source": orders.config.name,
                    "status": "SHIPPED",
                }
        sign({**claims, "aud": "other"})
        denied = await orders.call_tool("queryOrder", {"orderId": "DEMO-1"})
        error(denied, "UNAUTHENTICATED")
        assert set(denied.meta) == {"traceId", "requestId"}
        assert denied.meta["traceId"] == denied.meta["requestId"] != "trace"

    asyncio.run(run())


def test_cli_late_root_handler(monkeypatch, capsys):
    app = order_server.create_server()
    logger = logging.getLogger("mercury_mcp")
    root = logging.getLogger()
    previous = (logger.level, logger.propagate)
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "propagate", True)

    async def serve(**kwargs):
        # A registration dependency configures the root logger after startup.
        root.addHandler(logging.StreamHandler())
        logger.info("one execution")

    monkeypatch.setattr(app, "serve", serve)
    app.run()
    assert capsys.readouterr().err.count("one execution") == 1
    assert logger.level == previous[0] and logger.propagate and not logger.handlers
