"""Dedicated C-T06 real signed context and directory fixture."""

import asyncio
import json
import time
from pathlib import Path
from zipfile import ZipFile

from cases import full, logs, state
from host import BIN, JAVA, ROOT, command, jar, listeners, text, until
from joint import APP, NO, OTHER, PEER, U, client, gateway, ref, replace, wait_status
from mcp import McpError

HERE = Path(__file__).parent
SERVERS = {"c-java": 18086, "c-python": 18090}
PEOPLE = {
    U: ("order-demo", "buyer", "orders", ["reader"]),
    PEER: ("order-demo", "peer", "support", ["reviewer"]),
    "multi": ("order-demo", "fixture", "support", ["reader", "reviewer"]),
    "research": ("mercury-demo", "research", "research", []),
    APP: ("order-demo", None, None, []),
    "bpeer": ("other-demo", "peer", "support", ["reviewer"]),
}


async def compile_fixture(base, module, source):
    target = base / source
    target.mkdir()
    with ZipFile(jar(module)) as z:
        for item in z.namelist():
            if item.startswith("BOOT-INF/lib/") and item.endswith(".jar"):
                (target / Path(item).name).write_bytes(z.read(item))
    cp = f"{target};{ROOT / module / 'target/classes'};{target}/*"
    await command(
        [
            BIN / "javac.exe",
            "-parameters",
            "-encoding",
            "UTF-8",
            "-cp",
            cp,
            "-d",
            target,
            HERE / (source + ".java"),
        ],
        target,
        target / "compile.log",
    )
    return cp


def sample(lab, layer, trace, server):
    prefix = "OBS " + layer + " "
    values = [
        json.loads(s[len(prefix) :])
        for s in text(lab.jobs[server][3]).splitlines()
        if s.startswith(prefix)
    ]
    (row,) = [r for r in values if r["traceId"] == ref(trace)]
    return row


async def inspect_call(lab, cl, server, allow=True):
    sdk, wire, sid, who = cl
    t = int(time.time())
    name = full(server, "observe")
    offset = len(wire)
    try:
        result = await sdk.call_tool(name, {}, meta={"mercury/identity": "untrusted"})
    except McpError as e:
        assert not allow and e.error.code == -32001
    else:
        # Spring AI DefaultToolCallResultConverter encodes a String as JSON.
        # The Python Starter uses a plain TextContent for a str return annotation.
        assert allow and not result.isError and result.structuredContent is None
        expected_text = json.dumps("confirmed") if server == "c-java" else "confirmed"
        assert len(result.content) == 1 and result.content[0].text == expected_text
        assert set(result.meta) == {"traceId", "parentRequestId", "requestId"}
    # ClientSession can fetch the directory after a call to validate its result.
    ((_, status, trace, session),) = [r for r in wire[offset:] if r[0] == "tools/call"]
    assert status == 200 and trace and session == sid

    async def end():
        a, b = logs(lab, trace)
        if a and a[-1]["stage"] in ("DENIED", "COMPLETED"):
            return a, b

    a, b = await until(end, 5, "audit")
    last = a[-1]
    assert len(b) == int(allow) and int(last["policyVersion"]) == lab.version
    assert last["outcome"] == ("SUCCESS" if allow else NO)
    if allow:
        app, user, dept, roles = PEOPLE[who]
        assert last["application"] == app
        assert last["principalKind"] == ("USER" if user else "APPLICATION")
        assert last["executed"] == "true" and b[0]["dispatched"].lower() == "true"
        assert last["requestId"] == result.meta["parentRequestId"] == b[0]["parentRequestId"]
        assert (
            trace == result.meta["traceId"]
            and result.meta["requestId"] == b[0]["requestId"] == last["downstreamRequestId"]
        )
        assert len({trace, last["parentRequestId"], last["requestId"], b[0]["requestId"]}) == 4
        assert f"traceId={trace} requestId={last['parentRequestId']} stage=RECEIVED" in text(
            lab.jobs["entrance"][3]
        )
        claims = sample(lab, "claims", trace, server)
        ctx = sample(lab, "context", trace, server)
        common = dict(
            applicationId=ref(app),
            iss=ref("mercury-gateway"),
            toolName=ref("observe"),
            traceId=ref(trace),
            policyVersion=lab.version,
        )
        if user:
            common.update(userId=ref(user), departmentId=ref(dept), roles=ref(",".join(sorted(roles))))
        expected = dict(
            common,
            requestId=ref(last["requestId"]),
            aud=ref(server),
            serverId=ref(server),
            environment=ref("local"),
            namespace=ref("public"),
            kind=ref("USER" if user else "APPLICATION"),
        )
        assert t <= claims["iat"] <= int(time.time()) < claims["exp"] == claims["iat"] + 30
        expected.update(iat=claims["iat"], exp=claims["exp"])
        assert claims == expected, ("claims", server, who)
        expected_ctx = dict(
            common, parentRequestId=ref(last["requestId"]), requestId=ref(b[0]["requestId"])
        )
        if not user:
            expected_ctx.update(roles=ref(""))
        assert ctx == expected_ctx, ("context", server, who)
        lab.event(
            "fields",
            caseId="C-T06",
            syntheticSubjectRef=who,
            sessionRef=ref(sid),
            identityType=last["principalKind"],
            server=server,
            policyVersion=lab.version,
            claimsMatched=sorted(expected),
            contextMatched=sorted(ctx),
            iat=claims["iat"],
            exp=claims["exp"],
            traceId=trace,
            requestId=last["requestId"],
            parentRequestId=last["parentRequestId"],
            public=result.meta,
            publicText=result.content[0].text,
            downstreamExecutionCount=len(b),
            testStatus="PASS",
        )
    lab.event(
        "pair",
        server=server,
        who=who,
        traceId=trace,
        actual=last["outcome"],
        downstreamExecutionCount=len(b),
    )


async def run(lab):
    from order_server import create_server

    try:
        create_server(host="0.0.0.0", register_host="127.0.0.1")._app()
        raise AssertionError("Non-loopback accepted")
    except ValueError as e:
        assert "requires loopback" in str(e)
    bad = lab.spawn(
        "disabled",
        8080,
        ["-jar", jar("entrance-gateway"), "--mercury.identity.source=NONE"],
        ["MERCURY_INTERNAL_KEY"],
    )
    assert await asyncio.to_thread(bad.wait, 50) != 0
    assert "IdentitySource" in text(lab.jobs["disabled"][3]) and 8080 not in listeners()
    await lab.stop("disabled", "rejected")
    lab.event("invalid-settings", mockDisabled="startup-rejected", pythonWildcard="rejected")
    await lab.nacos()
    lab.mode = "XINGYUN"
    lab.tool = full("c-java", "observe")
    source = await compile_fixture(lab.dir, "entrance-gateway", "SyntheticSource")
    java = await compile_fixture(lab.dir, "examples/order-mcp-server", "ContextProbe")
    binding = lab.dir / "binding.log"
    await command([JAVA, "-cp", java, "m7.fixture.ContextProbe$Binding"], lab.dir, binding)
    values = [line.split()[1] for line in text(binding).splitlines() if line.startswith("ADDRESS ")]
    assert values == ["unspecified", "127.0.0.1", "0.0.0.0"]
    lab.event("java-binding", configOnly=values)
    lab.spawn(
        "entrance",
        8080,
        ["-cp", source, "demo.mercury.entrance.EntranceApplication"],
        ["MERCURY_INTERNAL_KEY"],
    )
    lab.spawn(
        "c-java",
        18086,
        ["-cp", java, "m7.fixture.ContextProbe", "--spring.ai.mcp.server.name=c-java"],
        ["MERCURY_GATEWAY_PUBLIC_KEY"],
    )
    lab.spawn(
        "c-python", 18090, [HERE / "context_probe.py"], ["MERCURY_GATEWAY_PUBLIC_KEY"], python=True
    )
    await asyncio.gather(lab.ready("entrance"), lab.ready("c-java"), lab.ready("c-python"), gateway(lab))
    for name, port in SERVERS.items():
        await state(lab, name, [port], tool="observe")

    async def publish(version):
        lab.version = version
        d = dict(schemaVersion=2, version=version, assets=[], grants=[])
        for server in SERVERS:
            entries = ["observe"] + (
                ["page" + str(i) for i in range(128)] if server == "c-python" and version == 1 else []
            )
            for tool in entries:
                asset = dict(
                    environment="local", namespace="public", serverId=server, originalToolName=tool
                )
                d["assets"].append(dict(asset=asset, published=True, exposure=True))
                if version == 1:
                    rules = (
                        [(a, "USER" if u else "APPLICATION", u or a) for a, u, _, _ in PEOPLE.values()]
                        if tool == "observe"
                        else [("order-demo", "USER", "buyer")]
                    )
                else:
                    rules = (
                        [("order-demo", "DEPARTMENT", "orders"), ("other-demo", "DEPARTMENT", "support")]
                        if server == "c-java"
                        else []
                    )
                for a, k, i in rules:
                    d["grants"].append(
                        dict(asset=asset, application=a, subjectType=k, subjectId=i, enabled=True)
                    )
        replace(lab, json.dumps(d).encode())
        await wait_status(lab, "fields", lambda s: s["effective"] and s["loadedVersion"] == version)

    await publish(1)

    async def subject(who):
        async with client(lab, who) as cl:
            for server in SERVERS:
                await inspect_call(lab, cl, server)

    await asyncio.gather(*(subject(who) for who in PEOPLE))
    async with client(lab) as cl:
        page = await cl[0].list_tools()
        names = []
        cursors = []
        while True:
            names.extend(t.name for t in page.tools)
            if not page.nextCursor:
                break
            assert page.nextCursor not in cursors
            cursors.append(page.nextCursor)
            page = await cl[0].list_tools(cursor=page.nextCursor)
        assert len(names) == len(set(names)) == 130, len(names)
        lab.event("directory", tools=len(names), pages=1 + len(cursors), nextCursor=page.nextCursor)
        await publish(2)
        for who in (U, PEER, OTHER, "bpeer"):
            async with client(lab, who) as other:
                allowed = who in (U, "bpeer")
                assert [x.name for x in (await other[0].list_tools()).tools] == (
                    [lab.tool] if allowed else []
                )
                await inspect_call(lab, other, "c-java", allowed)
                await inspect_call(lab, other, "c-python", False)
        await inspect_call(lab, cl, "c-java")
    for server in SERVERS:
        records = [line for line in text(lab.jobs[server][3]).splitlines() if line.startswith("OBS ")]
        assert sum(line.startswith("OBS context ") for line in records) == len(PEOPLE) + (
            3 if server == "c-java" else 0
        )
