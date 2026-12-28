"""M7 only. M5-02, M5-ID-01..13. Both modes run against the same live SDK clients."""

import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager
from importlib.metadata import version
from uuid import uuid4

import httpx
import jwt
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

OBS = []
MODE = "fixture"


def ref(value):
    return hashlib.sha256(value.encode()).hexdigest()[:16]


SERVICES = {"mercury-orders": 18086, "mercury-orders-python": 18088}
CANARY = "M5-SYNTHETIC-PRIVATE-7F3A"
TOOLS = {name + "_tools_queryOrder" for name in SERVICES}
ORDER = {"orderId": "DEMO-1"}


def headers(token):
    return {
        "Authorization": "Bearer " + token,
        "X-Mercury-Identity": "admin",
        "X-Mercury-Application": "order-demo",
        "X-Mercury-Key": CANARY,
        "X-Mercury-Trace-Id": CANARY,
    }


@asynccontextmanager
async def session(token=None, port=8080):
    traces, wire = [], []

    async def capture(response):
        method = response.request.method
        wire.append(
            (
                json.loads(response.request.content)["method"]
                if method == "POST"
                else method,
                response.status_code,
            )
        )
        if wire[-1][0] == "tools/call":
            if port == 8080:
                assert response.request.headers.get("mcp-session-id") == session_id()
            traces.append(response.headers.get("X-Mercury-Trace-Id"))

    async with httpx.AsyncClient(
        headers=headers(token) if token else {},
        trust_env=False,
        timeout=30,
        event_hooks={"response": [capture]},
    ) as http:
        async with streamable_http_client(
            f"http://127.0.0.1:{port}/mcp", http_client=http
        ) as (
            rx,
            tx,
            session_id,
        ):
            async with ClientSession(rx, tx) as sdk:
                init = await sdk.initialize()
                sid = session_id()
                assert sid or port == 18088
                yield sdk, sid, traces
                assert sid == session_id()
    assert ("initialize", 200) in wire and any(
        k == "notifications/initialized" and 200 <= s < 300 for k, s in wire
    )
    close = [s for k, s in wire if k == "DELETE"]
    if port == 8080:
        assert len(close) == 1 and 200 <= close[0] < 300, close
        async with httpx.AsyncClient(trust_env=False) as client:
            await probe(client, sid, token, 404, call=True)
    OBS.append(
        dict(
            event="session",
            mode=MODE,
            port=port,
            sdk=version("mcp"),
            protocol=init.protocolVersion,
            sessionRef=ref(sid) if sid else "NOT_APPLICABLE",
            clientExit="normal",
            deleteStatus=close or "UNKNOWN",
            oldCall=404 if port == 8080 else "NOT_APPLICABLE",
            wire=wire,
            traces=[v for v in traces if v],
        )
    )


async def listed(sdk):
    names, cursors = set(), set()
    page = await sdk.list_tools()
    while True:
        for tool in page.tools:
            assert tool.name not in names
            names.add(tool.name)
            if tool.name in TOOLS:
                assert tool.inputSchema["required"] == ["orderId"]
                assert tool.outputSchema["type"] == "object"
                assert set(tool.outputSchema["required"]) == {
                    "orderId",
                    "status",
                    "source",
                }
        if not page.nextCursor:
            return names
        assert page.nextCursor not in cursors
        cursors.add(page.nextCursor)
        page = await sdk.list_tools(cursor=page.nextCursor)


async def wait_list(sdk, expected):
    for _ in range(120):
        if await listed(sdk) == expected:
            return
        await asyncio.sleep(0.25)
    raise AssertionError("Directory did not converge")


def only_trace(traces, offset):
    (trace,) = traces[offset:]
    assert trace
    return trace


async def denied(sdk, name, traces, code, evidence):
    try:
        offset = len(traces)
        await sdk.call_tool(
            name,
            ORDER,
            meta={"applicationId": "order-demo", "mercury/identity": CANARY},
        )
    except McpError as error:
        assert error.error.code == code and error.error.data["traceId"] == only_trace(
            traces, offset
        )
        assert set(error.error.data) == {"traceId", "requestId"}
        assert (
            error.error.message
            == {-32001: "Tool access denied", -32002: "Tool is offline"}[code]
        )
        reason = {-32001: "NOT_AUTHORIZED", -32002: "TOOL_OFFLINE"}[code]
        evidence.append((only_trace(traces, offset), name, reason, False))
        return
    raise AssertionError("Gateway granted a forbidden call")


PUBLIC = {"traceId", "requestId", "parentRequestId"}
INTERNAL = PUBLIC | {"mercury/executed"}


def check_internal(result, executed, trace, parent):
    assert set(result.meta) == INTERNAL
    assert result.meta["mercury/executed"] is executed
    assert result.meta["traceId"] == trace and result.meta["parentRequestId"] == parent
    assert result.meta["requestId"] not in (trace, parent, CANARY)
    assert len({result.meta[field] for field in PUBLIC}) == 3


def check_public(result, trace):
    assert set(result.meta) == PUBLIC and result.meta["traceId"] == trace != CANARY
    assert "mercury/executed" not in str(result.content)


def check_error(result, code):
    assert result.isError is True and result.structuredContent is None
    error = json.loads(result.content[0].text)
    assert error["code"] == code
    assert "mercury/executed" not in error
    if MODE == "fixture":
        OBS.append(
            dict(
                event="direct",
                requestId=result.meta["requestId"],
                code=code,
                meta=sorted(result.meta),
            )
        )
    if code == "UNAUTHENTICATED":
        assert set(result.meta) == {"requestId", "traceId"}
        assert result.meta["requestId"] == result.meta["traceId"] != CANARY
        assert "parentRequestId" not in error
    assert error["traceId"] == result.meta["traceId"]
    assert error["requestId"] == result.meta["requestId"]


def signed(key, name, **changes):
    now = int(time.time())
    claims = dict(
        iss="mercury-gateway",
        aud=name,
        environment="local",
        namespace="public",
        serverId=name,
        toolName="queryOrder",
        kind="APPLICATION",
        applicationId="order-demo",
        iat=now,
        exp=now + 30,
        policyVersion=1,
        traceId=str(uuid4()),
        requestId=str(uuid4()),
    )
    claims.update(changes)
    return jwt.encode(
        claims, key, algorithm="RS256", headers={"typ": "mercury-call+jwt"}
    )


async def direct(name, port, key):
    async with session(port=port) as (sdk, _, _):
        # ID-05,06,07. No identity, forgery, expiry and correctly signed wrong scopes.
        now = int(time.time())
        for meta in (
            None,
            {"serviceId": "mercury-gateway", "applicationId": "order-demo"},
            {"mercury/identity": CANARY},
        ):
            check_error(
                await sdk.call_tool("queryOrder", ORDER, meta=meta), "UNAUTHENTICATED"
            )
        for changes in (
            dict(iat=now - 60, exp=now - 30),
            dict(iat=now + 60, exp=now + 90),
            dict(iss="other"),
            dict(aud="other"),
            dict(serverId="other"),
            dict(namespace="other"),
            dict(environment="other"),
            dict(toolName="other"),
            dict(kind="USER"),
            dict(userId="incomplete"),
            dict(policyVersion=0),
        ):
            trace, parent = str(uuid4()), str(uuid4())
            result = await sdk.call_tool(
                "queryOrder",
                ORDER,
                meta={
                    "mercury/identity": signed(
                        key, name, traceId=trace, requestId=parent, **changes
                    )
                },
            )
            check_error(result, "UNAUTHENTICATED")
            assert result.meta["traceId"] not in (trace, parent)
        valid = signed(key, name)
        head, payload, signature = valid.split(".")
        signature = ("A" if signature[0] != "A" else "B") + signature[1:]
        tampered = ".".join((head, payload, signature))
        check_error(
            await sdk.call_tool(
                "queryOrder", ORDER, meta={"mercury/identity": tampered}
            ),
            "UNAUTHENTICATED",
        )
        trace, parent = str(uuid4()), str(uuid4())
        good = signed(
            key,
            name,
            traceId=trace,
            requestId=parent,
            kind="USER",
            userId="buyer",
            departmentId="orders",
            roles=["reader"],
        )
        raw = await sdk.call_tool("queryOrder", ORDER, meta={"mercury/identity": good})
        assert not raw.isError and raw.meta["parentRequestId"]
        check_internal(raw, True, trace, parent)
        OBS.append(
            dict(
                event="direct",
                requestId=raw.meta["requestId"],
                code="SUCCESS",
                meta=sorted(raw.meta),
            )
        )
        assert json.loads(raw.content[0].text) == raw.structuredContent
        failures = []
        for args, code in (
            ({"orderId": "DEMO-2"}, "ACCESS_DENIED"),
            ({"orderId": 42}, "INVALID_ARGUMENT"),
            ({**ORDER, "applicationId": "order-demo"}, "INVALID_ARGUMENT"),
        ):
            trace, parent = str(uuid4()), str(uuid4())
            error = await sdk.call_tool(
                "queryOrder",
                args,
                meta={
                    "mercury/identity": signed(
                        key,
                        name,
                        traceId=trace,
                        requestId=parent,
                        kind="USER",
                        userId="buyer",
                        departmentId="orders",
                        roles=["reader"],
                    )
                },
            )
            check_error(error, code)
            check_internal(error, False, trace, parent)
            failures.append(error)
            # Keep the original pure-application negative cases alongside the matched user baseline.
            trace, parent = str(uuid4()), str(uuid4())
            app_error = await sdk.call_tool(
                "queryOrder",
                args,
                meta={
                    "mercury/identity": signed(
                        key, name, traceId=trace, requestId=parent
                    )
                },
            )
            check_error(app_error, code)
            check_internal(app_error, False, trace, parent)
        return raw.structuredContent, failures


async def probe(http, sid, token, expected, call=False):
    # Replay a tools/list HTTP request on an existing, closed or foreign session.
    response = await http.post(
        "http://127.0.0.1:8080/mcp",
        headers={
            **headers(token),
            "Mcp-Session-Id": sid,
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 50,
            "method": "tools/call" if call else "tools/list",
            "params": {"name": sorted(TOOLS)[0], "arguments": ORDER} if call else {},
        },
    )
    assert response.status_code == expected


async def matrix(baselines, update):
    evidence, seen, results = [], set(), []
    async with httpx.AsyncClient(trust_env=False) as http:
        async with session("order-user-token") as (sdk, sid, traces):
            assert sid
            await wait_list(sdk, TOOLS)
            await probe(http, sid, CANARY, 401)
            for token in (
                "order-peer-token",
                "order-other-token",
                "order-app-token",
            ):  # ID-11,12
                await probe(http, sid, token, 404)
            for name, port in SERVICES.items():
                tool = name + "_tools_queryOrder"
                raw, errors = baselines[name]
                failures = iter(errors)
                # ID-01,02,07,13. Caller-supplied meta cannot override the authenticated identity.
                for args, code in (
                    (ORDER, "SUCCESS"),
                    ({"orderId": "DEMO-2"}, "ACCESS_DENIED"),
                    ({"orderId": 42}, "INVALID_ARGUMENT"),
                    ({**ORDER, "applicationId": "order-demo"}, "INVALID_ARGUMENT"),
                ):
                    offset = len(traces)
                    result = await sdk.call_tool(
                        tool, args, meta={"mercury/identity": CANARY}
                    )
                    if code == "SUCCESS":
                        assert not result.isError and result.structuredContent == raw
                        assert raw == {**ORDER, "source": name, "status": "SHIPPED"}
                        assert json.loads(result.content[0].text) == raw
                        results.append(raw)
                    else:
                        check_error(result, code)
                        baseline = next(failures)
                        assert baseline.isError == result.isError
                        assert (
                            json.loads(baseline.content[0].text)["code"]
                            == json.loads(result.content[0].text)["code"]
                        )
                        assert set(baseline.meta) == INTERNAL
                        assert (
                            baseline.structuredContent
                            == result.structuredContent
                            is None
                        )
                    check_public(result, only_trace(traces, offset))
                    meta = result.meta
                    assert set(meta) == {"traceId", "requestId", "parentRequestId"}
                    assert meta["traceId"] == only_trace(traces, offset) != CANARY
                    assert len(set(meta.values())) == 3 and seen.isdisjoint(
                        meta.values()
                    )
                    seen.update(meta.values())
                    evidence.append((only_trace(traces, offset), tool, code, True))
            # ID-10, then grant again and unpublish on the SAME session.
            for state, code in (("revoked", -32001), ("offline", -32002)):
                await update(state)
                await wait_list(sdk, set())
                for tool in TOOLS:
                    await denied(sdk, tool, traces, code, evidence)
                await update("active")
                await wait_list(sdk, TOOLS)
        await probe(http, sid, "order-user-token", 404)
        await probe(http, str(uuid4()), "order-user-token", 404)

    for token, expected in (
        ("admin-token", "ACCESS_DENIED"),
        ("order-app-token", "SUCCESS"),
        ("order-peer-token", "SUCCESS"),
        ("order-other-token", "DENIED"),
        ("order-ungranted-token", "DENIED"),
        ("application-token", "DENIED"),
    ):
        # ID-03,04,08,09. Same user in another app, or a pure app without an explicit grant.
        async with session(token) as (sdk, _, traces):
            assert await listed(sdk) == (set() if expected == "DENIED" else TOOLS)
            for tool in sorted(TOOLS):
                if expected == "DENIED":
                    await denied(sdk, tool, traces, -32001, evidence)
                    continue
                offset = len(traces)
                result = await sdk.call_tool(
                    tool, ORDER, meta={"applicationId": "order-demo"}
                )
                if expected == "SUCCESS":
                    assert (
                        not result.isError
                        and result.structuredContent["source"]
                        == tool.split("_tools_")[0]
                    )
                else:
                    check_error(result, expected)
                check_public(result, only_trace(traces, offset))
                evidence.append((only_trace(traces, offset), tool, expected, True))
    return results, evidence
