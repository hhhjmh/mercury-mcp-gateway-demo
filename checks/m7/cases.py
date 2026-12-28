"""Only the test harness knows the synthetic service names."""

import asyncio
import hashlib
import json
import re
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from host import JAVA, POC, ROOT, C, G, J, N, P, R, command, elapsed, jar, text, until
from launch import ON, local, policy, script
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

PAIR = {J: 18086, P: 18088}
PORT = {**PAIR, R: 8081, C: 8082, POC: 18084}
Q = "queryOrder"
ORDER = {"orderId": "DEMO-1"}
BOTH = {(s, Q): ON for s in PAIR}


def full(name, tool=Q):
    return name + "_tools_" + tool


def digest(v):
    return hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest()[:16]


@asynccontextmanager
async def session(who="order-user", port=8080):
    traces = []

    async def capture(r):
        if (
            r.request.method == "POST"
            and json.loads(r.request.content)["method"] == "tools/call"
        ):
            if port == 8080:
                assert r.request.headers.get("mcp-session-id") == session_id()
            traces.append(r.headers.get("X-Mercury-Trace-Id"))

    headers = {"Authorization": "Bearer " + who + "-token"} if port == 8080 else {}
    async with httpx.AsyncClient(
        trust_env=False,
        headers=headers,
        event_hooks={"response": [capture]},
        timeout=35,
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
                yield sdk, traces, init.protocolVersion


async def tools(sdk):
    result = {}
    page = await sdk.list_tools()
    while True:
        for item in page.tools:
            assert item.name not in result
            result[item.name] = item
        if not page.nextCursor:
            return result
        page = await sdk.list_tools(cursor=page.nextCursor)


async def definition(lab, name):
    r = await lab.http.get(
        N + "/ai/mcp", params=dict(namespaceId="public", mcpName=name)
    )
    if r.status_code == 404:
        return None
    return r.raise_for_status().json()["data"]


async def members(lab, name, version="1.0.0"):
    r = await lab.http.get(
        N + "/ns/instance/list",
        params=dict(
            namespaceId="public",
            groupName="DEFAULT_GROUP",
            serviceName=name + "::" + version,
            healthyOnly="false",
        ),
    )
    if r.status_code == 404:
        return []
    data = r.raise_for_status().json()["data"]
    return sorted(
        [
            dict(
                ip=i["ip"],
                port=i["port"],
                enabled=i["enabled"],
                healthy=i["healthy"],
                weight=i["weight"],
            )
            for i in data
        ],
        key=lambda i: (i["port"], i["ip"]),
    )


async def state(lab, name, ports, version="1.0.0", tool=Q):
    t = time.monotonic()

    async def check():
        rows = await members(lab, name, version)
        if sorted(i["port"] for i in rows) != sorted(ports) or not all(
            i["enabled"] and i["healthy"] and i["weight"] > 0 for i in rows
        ):
            return
        catalog = [
            i for i in await lab.catalog() if i["gatewayToolName"] == full(name, tool)
        ]
        if (
            len(catalog) == 1
            and catalog[0]["gatewayRegistered"] == bool(ports)
            and sorted(i["port"] for i in catalog[0]["instances"]) == sorted(ports)
        ):
            return catalog[0]

    row = await until(check, 85, f"{name} {ports}")
    lab.event(
        "converged",
        server=name,
        ports=ports,
        revision=row["revision"],
        callable=row["callable"],
        ms=elapsed(t),
    )
    return row


async def synced(lab):
    async def ready():
        info = (
            (await lab.http.get(G + "/permission-status", headers=lab.gheaders))
            .raise_for_status()
            .json()
        )
        return info["loadedVersion"] == lab.version and info["effective"]

    await until(ready, 30, "policy " + str(lab.version))


async def approve(lab):
    await lab.admin("/sync", "POST")
    servers = await lab.admin("/servers")
    for row in servers:
        if not row.get("department"):
            await lab.admin(
                "/servers/" + row["name"] + "/owner",
                "PUT",
                dict(department="research", owner="fixture"),
            )
    rows = await lab.admin("/tools")
    for row in rows:
        if row["review"] != "APPROVED":
            await lab.admin(
                "/tools/" + row["asset"]["serverId"] + "/" + row["name"] + "/review",
                "POST",
                dict(approved=True),
            )
    lab.event("admin", assets=[r["asset"]["serverId"] + "/" + r["name"] for r in rows])
    return rows


async def publish(lab, items):
    rev = (await lab.admin("/policy/draft"))["revision"]
    doc = policy(lab.version + 1, items)
    saved = await lab.admin(f"/policy/draft?expectedRevision={rev}", "PUT", doc)
    q = "?draftRevision=" + str(saved["revision"])
    await lab.admin("/policy/submit" + q, "POST")
    await lab.admin("/policy/review" + q, "POST", dict(approved=True, note="M7B"))
    online = await lab.admin("/policy/publish" + q, "POST")
    assert online["assets"] == doc["assets"] and online["grants"] == doc["grants"]
    lab.version = online["version"]
    await synced(lab)
    lab.event("publish", version=lab.version, revision=saved["revision"])


def logs(lab, trace):
    def events(file, needle):
        return [
            dict(re.findall(r"(\w+)=([^\s]+)", line))
            for line in text(file).splitlines()
            if needle in line and "traceId=" + trace + " " in line
        ]

    audit = []
    business = []
    for label, f in lab.logs:
        if label == "gateway":
            audit += events(f, "mcp audit ")
        elif label not in ("admin", "entrance", "nacos"):
            business.extend(events(f, "mcp requestId="))
    return audit, business


async def record(lab, name, tool, trace, expected, info, lang="Python", version=None):
    async def finished():
        a, b = logs(lab, trace)
        if a and a[-1]["stage"] in ("DENIED", "COMPLETED"):
            return a, b

    a, b = await until(finished, 8, "audit")
    last = a[-1]
    count = sum(r["dispatched"].lower() == "true" for r in b)
    assert last["outcome"] == expected, (expected, last["outcome"])
    assert int(last["policyVersion"]) == (lab.version if version is None else version)
    assert last["server"] == name and last["tool"] == tool
    denied = expected in ("NOT_AUTHORIZED", "TOOL_OFFLINE")
    sent = expected not in ("NOT_AUTHORIZED", "TOOL_OFFLINE", "DOWNSTREAM_ERROR")
    assert [r["stage"] for r in a] == (
        ["DENIED"]
        if denied
        else ["ADMITTED"] + (["DISPATCHED"] if sent else []) + ["COMPLETED"]
    )
    assert all(r["requestId"] == last["requestId"] for r in a)
    assert len(b) == int(sent), (len(b), expected)
    if sent:
        assert (
            b[0]["server"] == name
            and b[0]["tool"] == tool
            and b[0]["parentRequestId"] == last["requestId"]
        )
        if expected != "RESULT_UNKNOWN":
            assert (
                b[0]["requestId"]
                == info["meta"]["requestId"]
                == last["downstreamRequestId"]
            )
            assert info["meta"]["parentRequestId"] == last["requestId"]
    assert any(
        "traceId=" + trace + " " in line
        and "requestId=" + last["parentRequestId"] + " " in line
        for line in text(lab.jobs["entrance"][3]).splitlines()
    )
    assert count == int(
        expected in ("SUCCESS", "BUSINESS_ERROR", "INTERNAL_ERROR", "RESULT_UNKNOWN")
    )
    lab.event(
        "call",
        sdk=next(
            (
                p.stem.removeprefix("mcp-core-")
                for p in (lab.dir / "lib").glob("mcp-core-*.jar")
            ),
            "UNKNOWN",
        )
        if lang == "Java"
        else __import__("importlib.metadata", fromlist=["version"]).version("mcp"),
        sessionClosed="UNKNOWN",
        dispatched=last["dispatched"] == "true",
        executed={"true": True, "false": False}.get(last["executed"], "UNKNOWN"),
        caseId=lab.name + "-" + trace[:8],
        clientLanguage=lang,
        serverLanguage="Java"
        if name in (J, R, C,"parcel-java") or name.startswith("b-java")
        else "Python",
        gatewayToolName=full(name, tool),
        expectedServer=name,
        actualServer=b[0]["server"] if b else None,
        traceId=trace,
        requestId=last["requestId"],
        parentRequestId=last["parentRequestId"],
        policyVersion=int(last["policyVersion"]),
        expectedResult=expected,
        downstreamExecutionCount=count,
        auditOutcome=last["outcome"],
        **info,
    )


async def call(lab, name, expected="SUCCESS", tool=Q, args=None, who="order-user"):
    fail = {"NOT_AUTHORIZED": -32001, "TOOL_OFFLINE": -32002}
    async with session(who) as (sdk, traces, protocol):
        index = await tools(sdk)
        key = full(name, tool)
        visible = key in index
        assert visible == (expected not in fail), (key, expected, list(index))
        info = dict(visible=visible, protocol=protocol)
        if visible:
            item = index[key]
            info.update(inputSchema=item.inputSchema, outputSchema=item.outputSchema)
            if name in PAIR and tool == Q:
                assert item.inputSchema["required"] == ["orderId"] and set(
                    item.outputSchema["required"]
                ) == {"orderId", "status", "source"}
        offset = len(traces)
        try:
            r = await sdk.call_tool(key, ORDER if args is None else args)
        except McpError as e:
            assert e.error.code == fail[expected]
            expected_trace = e.error.data["traceId"]
            info.update(errorCode=e.error.code, actualResult=expected)
        else:
            assert expected not in fail
            assert r.isError == (expected != "SUCCESS"), (
                key,
                expected,
                r.isError,
                r.content[0].text[:100],
            )
            expected_trace = r.meta["traceId"]
            info.update(
                meta=r.meta, isError=r.isError, structuredContent=r.structuredContent
            )
            if r.isError:
                value = json.loads(r.content[0].text)["code"]
                assert value == expected and r.structuredContent is None, (
                    value,
                    expected,
                )
            else:
                value = r.structuredContent or r.content[0].text
                if name in PAIR and tool == Q:
                    assert value == dict(**ORDER, source=name, status="SHIPPED")
                if name in (R, C):
                    assert name in value and next(iter(args.values())) in value
                if name == POC:
                    assert value["source"] == name
            info["actualResult"] = value
        (trace,) = traces[offset:]
        assert expected_trace == trace and trace
    await record(lab, name, tool, trace, expected, info)
    return info


def start(lab, name, port=None, label=None, simulate=False):
    port = port or PORT[name]
    label = label or name
    if name in (J, R, C):
        mod = {
            J: "examples/order-mcp-server",
            R: "research-mcp-server",
            C: "customer-mcp-server",
        }[name]
        extra = (
            [
                "--spring.profiles.active=local-simulation",
                "--spring.ai.alibaba.mcp.nacos.register.enabled=false",
            ]
            if simulate
            else []
        )
        return lab.spawn(
            label,
            port,
            ["-jar", jar(mod), "--server.port=" + str(port), *extra],
            [] if simulate else ["MERCURY_GATEWAY_PUBLIC_KEY"],
        )
    return lab.spawn(
        label,
        port,
        ["-m", "server" if name == POC else "order_server", "--port", str(port)],
        ["MERCURY_GATEWAY_PUBLIC_KEY"],
        python=True,
    )


HERE = Path(__file__).parent


async def team(lab, name):
    java = name == J
    new, port = ("b-java-lab", 18101) if java else ("b-python-lab", 18102)
    cwd = lab.dir / "new"
    cwd.mkdir()
    if java:
        src = ROOT / "examples/order-mcp-server"
        shutil.copy(src / "pom.xml", cwd)
        shutil.copytree(src / "src/main", cwd / "src/main")
        pkg = cwd / "src/main/java/example/orders"
        (pkg / "OrderTools.java").unlink()
        shutil.copy(HERE / "BatchTools.java", pkg)
        await command(
            [
                "pwsh",
                "-NoProfile",
                "-Command",
                "& $env:M7_MVN -B package; exit $LASTEXITCODE",
            ],
            cwd,
            cwd / "build.log",
        )
        args = [
            "-jar",
            jar(cwd),
            "--server.port=18101",
            "--spring.ai.mcp.server.name=" + new,
        ]
    else:
        args = [shutil.copy(HERE / "batch.py", cwd)]
    lab.spawn(new, port, args, ["MERCURY_GATEWAY_PUBLIC_KEY"], python=not java)
    await lab.ready(new)
    tool = "lookupBatch"
    await state(lab, new, [port], tool=tool)

    async def check(outcome, code="B1", method=tool):
        return await call(lab, new, outcome, method, {"code": code}, "admin")

    await check("NOT_AUTHORIZED")
    await approve(lab)
    await publish(lab, {(name, Q): ON, (new, tool): ON, (new, "brokenOutput"): ON})
    assert (await check("SUCCESS"))["actualResult"] == {"source": new, "code": "B1"}
    await check("BUSINESS_ERROR", "business")
    await check("INTERNAL_ERROR", method="brokenOutput")
    await lab.stop(new)
    await state(lab, new, [], tool=tool)
    await check("TOOL_OFFLINE")
    await call(lab, name)


async def contract(lab, name):
    await call(lab, name, "ACCESS_DENIED", args={"orderId": "DEMO-2"})
    await call(lab, name, "ACCESS_DENIED", who="admin")
    for arg in ({}, {"orderId": 42}, {**ORDER, "extra": True}):
        await call(lab, name, "INVALID_ARGUMENT", args=arg)
    async with session(port=PORT[name]) as (sdk, _, _):
        r = await sdk.call_tool(Q, ORDER)
        assert (
            r.isError
            and not r.structuredContent
            and json.loads(r.content[0].text)["code"] == "UNAUTHENTICATED"
        )
        lab.event("direct", name=name, code="UNAUTHENTICATED", rid=r.meta["requestId"])


async def timing(lab, name, fresh=False):
    start(lab, name)
    t = lab.jobs[name][5]
    marks = {"T0": 0}

    async def mark(key, fn):
        await fn()
        marks[key] = elapsed(t)

    async def init():
        await lab.ready(name)
        marks["T1"] = elapsed(t)
        async with session(port=PORT[name]) as (sdk, _, _):
            marks["T2"] = elapsed(t)
            assert Q in await tools(sdk)

    async def healthy():
        return any(i["healthy"] for i in await members(lab, name))

    async def catalog():
        return any(
            i["gatewayToolName"] == full(name) and i["gatewayRegistered"]
            for i in await lab.catalog()
        )

    async def use():
        await mark("T5", lambda: until(catalog))
        if fresh:
            row = await state(lab, name, [PORT[name]])
            assert not row["callable"]
            await call(lab, name, "NOT_AUTHORIZED")
            assets = await approve(lab)
            assert {r["asset"]["serverId"] for r in assets} == {name}
            await publish(lab, {(name, Q): ON})
        await call(lab, name)

    await asyncio.gather(
        init(),
        mark("T3", lambda: until(lambda: definition(lab, name))),
        mark("T4", lambda: until(healthy)),
        mark("T6", use),
    )
    lab.event("first-ms" if fresh else "restart-ms", server=name, **marks)


async def single(lab, name):
    await lab.platform()
    await timing(lab, name, fresh=True)
    await contract(lab, name)
    await lab.stop(name)
    await state(lab, name, [])
    await call(lab, name, "TOOL_OFFLINE")
    await timing(lab, name)
    await team(lab, name)


async def run(lab):
    from faults import legacy, life, missing, registry_checks, routes, updates

    if lab.name in ("java", "python"):
        await single(lab, J if lab.name == "java" else P)
    elif lab.name == "m1":
        await m1(lab)
    elif lab.name in ("m4", "outage"):
        await m4(lab)
    elif lab.name == "m2":
        await m2(lab)
    elif lab.name == "matrix":
        await matrix(lab)
    elif lab.name == "routes":
        await routes(lab)
    elif lab.name == "life":
        await life(lab)
    elif lab.name == "legacy":
        await legacy(lab)
    elif lab.name == "sdk":
        await lab.nacos()
        await registry_checks(lab)
    elif lab.name == "updates":
        await updates(lab)
    elif lab.name == "missing":
        await missing(lab)
    else:
        raise ValueError(lab.name)


async def m1(lab):
    await lab.platform()
    assets = {(R, "queryResult"): ON, (C, "queryCustomer"): ON}
    for s in (R, C):
        start(lab, s)
    for s, k in assets:
        await lab.ready(s)
        await state(lab, s, [PORT[s]], tool=k)
    await approve(lab)
    await publish(lab, assets)

    async def original():
        for who, names in (("research", [R]), ("customer", [C]), ("admin", None)):
            async with session(who) as (sdk, _, _):
                keys = set(await tools(sdk))
                assert keys == {
                    full(s, k) for s, k in assets if not names or s in names
                }, keys
                lab.event("list", subject=who, tools=sorted(keys))
        await call(lab, R, tool="queryResult", args={"taskId": "B7"}, who="research")
        await call(
            lab, C, tool="queryCustomer", args={"customerId": "C7"}, who="customer"
        )

    await original()
    start(lab, POC)
    await lab.ready(POC)
    await state(lab, POC, [18084])
    await call(lab, POC, "NOT_AUTHORIZED", who="admin")
    await approve(lab)
    assets.update({(POC, Q): ON, (POC, "queryResult"): ON})
    await publish(lab, assets)
    await original()
    response = await lab.http.get(G + "/tools/queryResult/status", headers=lab.gheaders)
    assert response.status_code == 409, response.status_code
    lab.event("ambiguous", status=409)
    for i in range(1, 4):
        f = lab.jobs["gateway"][3]
        offset = len(text(f))
        await script(lab, 1, run=i)
        result = text(lab.dir / f"m1-{i}.log")
        protocol = re.search(r"(?m)^initialize ([0-9-]+)", result)[1]
        rows = [
            dict(re.findall(r"(\w+)=([^\s]+)", line))
            for line in text(f)[offset:].splitlines()
            if "mcp audit " in line and "stage=COMPLETED" in line
        ]
        assert sorted((r["server"], r["tool"]) for r in rows) == sorted(assets)
        for r in rows:
            _, b = logs(lab, r["traceId"])
            assert (
                len(b) == 1
                and b[0]["requestId"] == r["downstreamRequestId"]
                and b[0]["dispatched"].lower() == "true"
            )
            assert (
                r["outcome"] == "SUCCESS" and b[0]["parentRequestId"] == r["requestId"]
            )
            lab.event(
                "M1-live",
                run=i,
                protocol=protocol,
                tool=full(r["server"], r["tool"]),
                traceId=r["traceId"],
                requestId=r["requestId"],
                downstream=b[0]["requestId"],
                count=1,
            )
    await call(lab, POC, who="admin")
    await call(lab, POC, tool="queryResult", args={"taskId": "B7"}, who="admin")


async def m4(lab):
    local(lab, {(s, k): ON for s in PAIR for k in (Q, "describeStatus")})
    await lab.platform("XINGYUN")
    start(lab, J)
    start(lab, J, 18090, "sim", True)
    await lab.ready(J)
    await lab.ready("sim")
    await synced(lab)
    await state(lab, J, [18086])
    await script(lab, 4, "-Live" if lab.name == "m4" else "-Live -Outage")
    await lab.stop("sim")
    if lab.name == "m4":
        await cross(lab)


async def cross(lab):
    from zipfile import ZipFile

    start(lab, P)
    await lab.ready(P)
    expected = {}
    for s, port in PAIR.items():
        await state(lab, s, [port])
        expected[s] = await call(lab, s)
        await contract(lab, s)
    cp = lab.dir / "lib"
    cp.mkdir()
    with ZipFile(jar("mcp-gateway")) as z:
        for path in z.namelist():
            if path.startswith("BOOT-INF/lib/") and path.endswith(".jar"):
                (cp / Path(path).name).write_bytes(z.read(path))
    out = lab.dir / "cross.log"
    await command(
        [JAVA, "-cp", str(cp / "*"), HERE / "Cross.java", *map(full, PAIR)],
        lab.dir,
        out,
    )
    results = [
        json.loads(line[6:])
        for line in text(out).splitlines()
        if line.startswith("CROSS ")
    ]
    assert len(results) == 2
    for s, info in zip(PAIR, results):
        assert info.pop("name") == full(s) and info["isError"] is False
        assert info["structuredContent"] == expected[s]["structuredContent"]
        for k in ("inputSchema", "outputSchema"):
            for field in ("required", "properties"):
                assert info[k][field] == expected[s][k][field]
        info.update(visible=True, actualResult=info["structuredContent"])
        await record(lab, s, Q, info["meta"]["traceId"], "SUCCESS", info, "Java")


async def m2(lab):
    await lab.platform()
    start(lab, R)
    await lab.ready(R)
    await state(lab, R, [8081], tool="queryResult")
    await approve(lab)
    await publish(lab, {(R, "queryResult"): ON})
    await script(lab, 1, "-M2Live")
    audit = [
        dict(re.findall(r"(\w+)=([^\s]+)", line))
        for line in text(lab.jobs["gateway"][3]).splitlines()
        if "mcp audit " in line
        and ("stage=DENIED" in line or "stage=COMPLETED" in line)
    ]
    assert [r["outcome"] for r in audit] == ["TOOL_OFFLINE", "SUCCESS"]
    for i, r in enumerate(audit):
        a, b = logs(lab, r["traceId"])
        assert len(b) == i and int(r["policyVersion"]) == i + 2
        if i:
            assert (
                b[0]["dispatched"] == "true"
                and b[0]["requestId"] == r["downstreamRequestId"]
            )
        lab.event(
            "M2Live",
            trace=r["traceId"],
            version=i + 2,
            count=len(b),
            outcome=r["outcome"],
        )


async def technical(lab, s):
    doc = await definition(lab, s)
    assert doc.get("enabled", True) and doc["toolSpec"]["tools"]
    return dict(
        definition=digest(doc),
        spec=digest(doc["toolSpec"]),
        enabled=doc.get("enabled", True),
        instances=await members(lab, s),
    )


async def matrix(lab):
    await lab.platform()
    for s in PAIR:
        start(lab, s)
    for s, p in PAIR.items():
        await lab.ready(s)
        await state(lab, s, [p])
    await approve(lab)
    await approve(lab)
    for healthy in (True, False):
        if not healthy:
            for s in PAIR:
                await lab.stop(s)
                await state(lab, s, [])
        base = {s: await technical(lab, s) for s in PAIR}

        async def test(items, action):
            await publish(lab, items)
            for (s, _), (pub, exposed, grant) in items.items():
                before = await technical(lab, s)
                assert before == base[s], (base[s], before)
                assert bool(before["instances"]) == healthy
                code = (
                    "NOT_AUTHORIZED"
                    if not exposed or not grant
                    else "TOOL_OFFLINE"
                    if not pub or not healthy
                    else "SUCCESS"
                )
                await call(lab, s, code)
                assert await technical(lab, s) == before
                lab.event(
                    "matrix",
                    server=s,
                    published=pub,
                    healthy=healthy,
                    exposure=exposed,
                    granted=grant,
                    policy=lab.version,
                    action=action,
                    technical=before,
                    diff=[],
                    expected=code,
                )

        for pub, grant in ((False, False), (False, True), (True, False), (True, True)):
            await test({(s, Q): (pub, True, grant) for s in PAIR}, "matrix")
        if healthy:
            for name in PAIR:
                for op, flags in (
                    ("hide", (True, False, True)),
                    ("show", ON),
                    ("withdraw", (False, True, True)),
                    ("republish", ON),
                    ("revoke", (True, True, False)),
                    ("grant", ON),
                ):
                    await test({**BOTH, (name, Q): flags}, op + " " + name)
