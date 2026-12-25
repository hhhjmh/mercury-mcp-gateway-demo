"""Controlled registration and transport faults against dedicated loopback fixtures."""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from cases import (
    BOTH,
    ON,
    ORDER,
    PAIR,
    POC,
    J,
    N,
    P,
    Q,
    call,
    definition,
    digest,
    full,
    local,
    members,
    session,
    start,
    state,
    synced,
    technical,
    timing,
    tools,
)
from host import elapsed, jar, text, until


@asynccontextmanager
async def member(lab, s, port, ip="127.0.0.1", **opts):
    import tempfile

    from mercury_mcp import ServerConfig, registry
    from v2.nacos import RegisterInstanceParam

    with tempfile.TemporaryDirectory(dir=lab.dir) as tmp:
        cfg = ServerConfig(name=s, port=port)
        client = registry._naming(cfg, tmp)
        param = dict(service_name=cfg.service, group_name=cfg.group, ip=ip, port=port, ephemeral=True)
        try:
            await registry._start_naming(client.grpc_client_proxy)
            assert await client.register_instance(RegisterInstanceParam(**param, **opts))
            active = True

            async def remove():
                nonlocal active
                if active:
                    await registry._deregister(client, param)
                    active = False

            async def discover():
                info = await client.grpc_client_proxy.query_instance_of_service(
                    cfg.service, cfg.group, "", False
                )
                return sorted(i.port for i in (info.hosts or []))

            remove.discover = discover
            try:
                yield remove
            finally:
                await remove()
        finally:
            await registry._shutdown(client)


@asynccontextmanager
async def gate(lab, port, target, ip="127.0.0.1"):
    from aiohttp import web

    seen = []
    hooks = {}

    async def handle(req):
        data = await req.read()
        method = json.loads(data).get("method") if data else req.method
        seen.append(method)
        if target is None:
            return web.Response(status=503)
        if req.method == "GET":
            return web.Response(status=405)
        headers = {
            k: v
            for k, v in req.headers.items()
            if k.lower() in ("accept", "content-type", "mcp-session-id", "mcp-protocol-version")
        }
        r = await lab.http.request(
            req.method, f"http://127.0.0.1:{target}/mcp", headers=headers, content=data
        )
        if method in hooks:
            await hooks[method](req)
        return web.Response(
            body=r.content,
            status=r.status_code,
            headers={
                k: v
                for k, v in r.headers.items()
                if k.lower() in ("content-type", "mcp-session-id", "mcp-protocol-version")
            },
        )

    app = web.Application()
    app.router.add_route("*", "/mcp", handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, ip, port).start()
        yield seen, hooks
    finally:
        await runner.cleanup()


async def routes(lab):
    local(lab, BOTH)
    await lab.platform("XINGYUN")
    await synced(lab)
    for s, p in PAIR.items():
        start(lab, s)
        await lab.ready(s)
        await state(lab, s, [p])
        await lab.stop(s)
        await state(lab, s, [])
        if s == J:
            args = [
                "-jar",
                jar("examples/order-mcp-server"),
                "--spring.ai.alibaba.mcp.nacos.register.enabled=false",
            ]
        else:
            args = ["-m", "order_server", "--no-nacos"]
        lab.spawn(s, p, args, ["MERCURY_GATEWAY_PUBLIC_KEY"], python=s == P)
        await lab.ready(s)
        await routing(lab, s, p)
        await lab.stop(s)


async def routing(lab, s, p):
    from contextlib import AsyncExitStack
    from copy import deepcopy

    original = (await definition(lab, s))["toolSpec"]

    async def inspect(expected, active, discover):
        items = await members(lab, s)
        if sorted(i["port"] for i in items) != sorted(expected):
            return
        # Admin lists disabled instances. Compare the Gateway to the consumer
        # Naming API independently, while retaining the entire admin view.
        ports = await discover() if discover else sorted(expected)
        if ports != sorted(
            i["port"] for i in items if i["enabled"] and i["weight"] > 0
        ) and ports != sorted(expected):
            return
        for tool in await lab.catalog():
            if (
                tool["gatewayToolName"] == full(s)
                and tool["gatewayRegistered"] == active
                and sorted(i["port"] for i in tool["instances"]) == ports
                and tool["routable"] == active
                and tool["callable"] == active
            ):
                lab.event(
                    "pool",
                    server=s,
                    instances=items,
                    naming=ports,
                    catalog=tool["instances"],
                    registered=active,
                    revision=tool["revision"],
                )
                return items

    async def pool(expected, active, discover=None):
        return await until(lambda: inspect(expected, active, discover), 35, "pool")

    await call(lab, s, "TOOL_OFFLINE")
    for reason, addr, opts in (
        ("disabled", "127.0.0.1", {"enabled": False}),
        ("zero", "127.0.0.1", {"weight": 0.0}),
        ("address", "127.0.0.2", {}),
    ):
        async with (
            gate(lab, 18103, None, addr) as (seen, _),
            member(lab, s, 18103, addr, **opts) as registration,
        ):
            items = await pool([18103], False, registration.discover)
            assert items[0]["ip"] == addr and all(items[0][k] == v for k, v in opts.items())
            await call(lab, s, "TOOL_OFFLINE")
            if reason == "address":
                async with member(lab, s, p):
                    await pool([18103, p], True)
                    for _ in range(3):
                        await call(lab, s)
            assert seen == []
            lab.event("trap", reason=reason, requests=seen, server=s)
        await state(lab, s, [])
    for fault in ("deregister", "replace", "schema", "lost-response"):
        async with AsyncExitStack() as stack:
            seen, hooks = await stack.enter_async_context(gate(lab, 18104, p))
            remove = await stack.enter_async_context(member(lab, s, 18104))
            await pool([18104], True)
            done = []

            async def change(req):
                if fault == "lost-response":
                    req.transport.abort()
                elif fault == "schema":
                    spec = deepcopy(original)
                    next(t for t in spec["tools"] if t["name"] == Q)["inputSchema"]["properties"][
                        "orderId"
                    ]["minLength"] = 1
                    await rewrite(lab, s, spec)
                else:
                    await remove()
                    if fault == "replace":
                        await stack.enter_async_context(member(lab, s, p))

                    async def current():
                        return [i["port"] for i in await members(lab, s)] == (
                            [p] if fault == "replace" else []
                        )

                    await until(current, 5)
                done.append(fault)
                lab.event("barrier", server=s, fault=fault, methods=list(seen))

            lost = fault == "lost-response"
            hooks["tools/call" if lost else "initialize"] = change
            await call(lab, s, "RESULT_UNKNOWN" if lost else "DOWNSTREAM_ERROR")
            assert done == [fault] and seen.count("tools/call") == int(lost)
            if fault == "schema":
                await rewrite(lab, s, original)
        await state(lab, s, [])
        async with member(lab, s, p):
            await state(lab, s, [p])
            await call(lab, s)
        await state(lab, s, [])


async def life(lab):
    local(lab, BOTH)
    await lab.platform("XINGYUN")
    await synced(lab)
    for s, p in PAIR.items():
        start(lab, s)
        if s == P:
            start(lab, s, p + 1, s + "2")
        await lab.ready(s)
        if s == J:
            start(lab, s, p + 1, s + "2")
        await lab.ready(s + "2")
        await state(lab, s, [p, p + 1])
        response = await lab.http.get(N + "/ai/mcp/list?namespaceId=public&pageNo=1&pageSize=20")
        definitions = [
            row["id"] for row in response.raise_for_status().json()["data"]["pageItems"] if row["name"] == s
        ]
        lab.event("first-deployment", server=s, definitions=definitions)
        assert len(definitions) == 1
        await call(lab, s)
    for s, p in PAIR.items():
        other = P if s == J else J
        await lab.stop(s + "2")
        await state(lab, s, [p])
        await call(lab, s)
        start(lab, s, p + 1, s + "2")
        await lab.ready(s + "2")
        await state(lab, s, [p, p + 1])
        await lab.stop(s + "2", "crash")
        await state(lab, s, [p])
        await call(lab, s)
        await lab.stop(s)
        await state(lab, s, [])
        await call(lab, s, "TOOL_OFFLINE")
        await call(lab, other)
        await timing(lab, s)
        await call(lab, other)
    await lab.stop("gateway")
    await lab.gateway("XINGYUN")
    await synced(lab)
    before = {}
    for s, p in PAIR.items():
        await state(lab, s, [p])
        await call(lab, s)
        before[s] = digest((await definition(lab, s))["toolSpec"])
    start(lab, P, 18089, "during")
    await lab.ready("during")
    await state(lab, P, [18088, 18089])
    await lab.stop("nacos")
    for s in PAIR:

        async def offline():
            async with session() as (sdk, _, _):
                return full(s) not in await tools(sdk)

        await until(offline, 35, "unreachable registry closes routes")
        await call(lab, s, "TOOL_OFFLINE")
    shutdown_error = None
    try:
        await lab.stop("during", "disconnected")
    except AssertionError as error:
        # Verify the surviving clients independently, then propagate the failed stop.
        shutdown_error = error
    t = time.monotonic()
    await lab.nacos()
    for s, p in PAIR.items():
        await state(lab, s, [p])
        assert digest((await definition(lab, s))["toolSpec"]) == before[s]
        await call(lab, s)
        lab.event("recovered", server=s, ms=elapsed(t))
    if shutdown_error:
        raise shutdown_error


async def rewrite(lab, name, spec, version="1.0.0"):
    # Operator-only deployment fixture. No business action uses this API.
    current = await definition(lab, name)
    ref = dict(namespaceId="public", groupName="DEFAULT_GROUP", serviceName=name + "::" + version)
    server = dict(
        id=current["id"],
        name=name,
        protocol="mcp-streamable",
        frontProtocol="mcp-streamable",
        description=name,
        versionDetail=dict(version=version, is_latest=True),
        remoteServerConfig=dict(exportPath="/mcp", serviceRef=ref),
    )
    response = await lab.http.put(
        N + "/ai/mcp",
        data=dict(
            namespaceId="public",
            mcpName=name,
            latest="true",
            serverSpecification=json.dumps(server),
            toolSpecification=json.dumps(spec),
            endpointSpecification=json.dumps(dict(type="REF", data=ref)),
        ),
    )
    assert response.status_code == 200 and response.json()["code"] == 0, (
        response.status_code,
        response.text[:100],
    )

    async def read():
        new = await definition(lab, name)
        from mercury_mcp.registry import _definitions

        return new["versionDetail"]["version"] == version and _definitions(new["toolSpec"]) == _definitions(
            spec
        )

    await until(read)
    lab.event(
        "technical-deployment",
        server=name,
        version=version,
        tools=[i["name"] for i in spec["tools"]],
        digest=digest(spec),
    )


async def reject(lab, name, port, label):
    p = start(lab, name, port, label)
    await asyncio.to_thread(p.wait, 65)
    msg = text(lab.jobs[label][3])
    why = next(
        (
            k
            for k in (
                "Conflicting tool definitions",
                "Incompatible Nacos service",
                "MCP registration failed",
                "Output schema mismatch",
            )
            if k in msg
        ),
        None,
    )
    assert why, label
    await lab.stop(label, "rejected")
    lab.event("rejected", label=label, why=why)


async def direct_tools(port):
    async with session(port=port) as (sdk, _, _):
        return list((await tools(sdk)).values())


async def legacy(lab):
    import server
    from mercury_mcp import registry

    await lab.nacos()
    root = os.environ["M7_OLD"]
    lab.spawn(
        "legacy",
        18084,
        [
            "-c",
            "import runpy,sys;sys.path.insert(0,"
            + repr(root)
            + ");runpy.run_module('server',run_name='__main__')",
        ],
        python=True,
    )
    await lab.ready("legacy")

    async def up():
        return await members(lab, POC)

    await until(up)
    old = (await definition(lab, POC))["toolSpec"]
    new = registry.specification(await server.create_server().list_tools())
    assert {t["name"] for t in old["tools"]} == {Q, "queryResult"}
    async with session(port=18084) as (sdk, _, _):
        for tool, arg in [(Q, ORDER), ("queryResult", {"taskId": "B"})]:
            result = await sdk.call_tool(tool, arg)
            assert not result.isError and result.structuredContent["source"] == POC
            lab.event("old-result", server=POC, tool=tool, value=result.structuredContent)
    same = registry._definitions(old) == registry._definitions(new)
    lab.event("compare", server=POC, equal=same, old=old, new=new)
    if same:
        start(lab, POC, 18085, "current")

        async def both():
            return len(await up()) == 2

        await until(both)
        await lab.stop("current")
    else:
        await reject(lab, POC, 18085, "current")
    assert (await definition(lab, POC))["toolSpec"] == old
    await lab.stop("legacy")
    await rewrite(lab, POC, new, "2.0.0")
    path = lab.dir / "v2.py"
    path.write_text(
        text(Path(server.__file__)).replace(
            "name=NAME, port=port", "name=NAME, version='2.0.0', port=port"
        ),
        "utf8",
    )
    lab.spawn("v2", 18085, [path, "--port", "18085"], ["MERCURY_GATEWAY_PUBLIC_KEY"], python=True)
    await lab.ready("v2")

    async def migrated():
        return await members(lab, POC, "2.0.0")

    await until(migrated)
    assert registry._definitions(
        registry.specification(await direct_tools(18085))
    ) == registry._definitions(new)
    async with session(port=18085) as (sdk, _, _):
        for tool, arg in [(Q, ORDER), ("queryResult", {"taskId": "B"})]:
            result = await sdk.call_tool(tool, arg)
            assert not result.isError and result.structuredContent["source"] == POC
            lab.event("new-result", server=POC, tool=tool, value=result.structuredContent)


async def updates(lab):
    from copy import deepcopy

    other_tool = "describeStatus"
    local(lab, {(s, k): ON for s in PAIR for k in (Q, other_tool)})
    await lab.platform("XINGYUN")
    for s in PAIR:
        start(lab, s)
    for s, p in PAIR.items():
        await lab.ready(s)
        await state(lab, s, [p])
    await synced(lab)
    for s, p in PAIR.items():
        other = P if s == J else J
        stable = await technical(lab, other)
        spec = (await definition(lab, s))["toolSpec"]
        output = "mercury.outputSchema"
        # Reconfigure technical exposure only with methods this server actually implements.
        reduced = deepcopy(spec)
        reduced["tools"] = [t for t in reduced["tools"] if t["name"] != other_tool]
        reduced["toolsMeta"].pop(other_tool, None)
        await rewrite(lab, s, reduced)

        async def gone():
            return not any(row["gatewayToolName"] == full(s, other_tool) for row in await lab.catalog())

        await until(gone)
        await call(lab, s, "TOOL_OFFLINE", other_tool, {"query": {"language": "en"}}, "admin")
        await call(lab, other)
        await call(lab, s)
        updated = deepcopy(spec)
        t = next(t for t in updated["tools"] if t["name"] == Q)
        t["inputSchema"]["properties"]["orderId"]["minLength"] = 1
        meta = updated["toolsMeta"][Q]["invokeContext"]
        schema = json.loads(meta[output])
        schema["properties"]["source"]["const"] = s
        meta[output] = json.dumps(schema)
        await rewrite(lab, s, updated)
        await state(lab, s, [p], tool=other_tool)
        info = await call(lab, s)
        assert info["inputSchema"]["properties"]["orderId"]["minLength"] == 1
        assert info["outputSchema"]["properties"]["source"]["const"] == s
        await call(lab, s, tool=other_tool, args={"query": {"language": "en"}}, who="admin")
        await call(lab, other)
        assert await technical(lab, other) == stable
        await reject(lab, s, p + 1, "conflict-" + s)
        await state(lab, s, [p])
        assert (await definition(lab, s))["toolSpec"] == updated
        await rewrite(lab, s, spec)

        async def restored():
            async with session() as (sdk, _, _):
                idx = await tools(sdk)
                return full(s) in idx and "const" not in idx[full(s)].outputSchema["properties"]["source"]

        await until(restored)
        await call(lab, s)
        await call(lab, other)


async def registry_checks(lab):
    import order_server
    from mercury_mcp import ServerConfig, registry

    cfg = ServerConfig(name="b-race", port=18101)
    tools = await order_server.create_server().list_tools()
    # Both writers see absence. Let the first commit and confirm before releasing the second.
    first = asyncio.Event()
    second = asyncio.Event()
    ready = asyncio.Event()
    snapshots = []
    attempts = []

    class Writer(httpx.AsyncClient):
        def __init__(self, leader):
            super().__init__(trust_env=False)
            self.leader = leader
            self.reads = 0

        async def get(self, *args, **kwargs):
            r = await super().get(*args, **kwargs)
            self.reads += 1
            if self.reads == 1:
                assert r.status_code == 404
                (first if self.leader else second).set()
                await (second if self.leader else ready).wait()
            return r

        async def post(self, *args, **kwargs):
            r = await super().post(*args, **kwargs)
            snapshots.append((r.status_code, r.json().get("code")))
            return r

    async def create(leader):
        async with Writer(leader) as client:
            await registry.publish(client, cfg, tools)
            assert 2 <= client.reads <= 7
            attempts.append(client.reads)
            if leader:
                ready.set()

    await asyncio.wait_for(asyncio.gather(create(True), create(False)), 20)
    lab.event("competing-create", responses=snapshots, reads=attempts)
    assert snapshots == [(200, 0), (409, 20005)]
    initial = set(asyncio.all_tasks())
    reg = registry.Registration(cfg)

    async def single():
        instances = await members(lab, cfg.name)
        assert len(instances) <= 1
        return instances and instances[0]["port"] == cfg.port and instances[0]["healthy"]

    try:
        await reg.start(tools)
        await reg.start(tools)
        await until(single, 12, "single SDK member")
        lab.event("sdk-member", instances=await members(lab, cfg.name))
    finally:
        await reg.close()
        await reg.close()

    async def drained():
        return not await members(lab, cfg.name) and not (asyncio.all_tasks() - initial)

    try:
        await until(drained, 8, "SDK drain")
    finally:
        lab.event("sdk-shutdown", tasks=[t.get_coro().__qualname__ for t in asyncio.all_tasks() - initial])


async def missing(lab):
    name = "b-missing"
    local(lab, {(name, Q): ON})
    await lab.platform("XINGYUN")

    def add(port, label):
        lab.spawn(
            label,
            port,
            ["-m", "order_server", "--port", str(port), "--name", name],
            ["MERCURY_GATEWAY_PUBLIC_KEY"],
            python=True,
        )

    add(18101, "first")
    await lab.ready("first")
    await state(lab, name, [18101])
    await synced(lab)
    doc = await definition(lab, name)
    r = await lab.http.delete(
        N + "/ai/mcp", params=dict(namespaceId="public", mcpId=doc["id"], mcpName=name)
    )
    assert r.status_code == 200 and r.json()["code"] == 0, r.status_code

    async def absent():
        return not await definition(lab, name) and not await lab.catalog()

    await until(absent)
    await lab.stop("nacos")
    await lab.nacos()

    async def back():
        return [i["port"] for i in await members(lab, name)] == [18101]

    await until(back)
    assert await absent()
    await call(lab, name, "TOOL_OFFLINE")
    add(18102, "redeploy")
    await lab.ready("redeploy")
    await state(lab, name, [18101, 18102])
    assert (await call(lab, name))["actualResult"]["source"] == name
