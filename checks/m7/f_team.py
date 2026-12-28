"""Independent Starter-only parcel integrations. No source dependency on the platform."""

import asyncio
import shutil
import json
from pathlib import Path
from cases import full, state, approve, record
from host import ROOT, command, jar
from joint import change, gateway, admin, client, McpError
from e_cases import entrance
from launch import local, ON, policy

HERE = Path(__file__).resolve().parent
JAVA, PY = "parcel-java", "parcel-python"
PORT = {JAVA: 18101, PY: 18102}
TOOL = "quoteParcel"


async def project(lab):
    root = lab.dir / "team"
    root.mkdir()
    source = ROOT / "examples/order-mcp-server"
    shutil.copy(source / "pom.xml", root)
    shutil.copytree(source / "src/main/resources", root / "src/main/resources")
    package = Path("src/main/java/example/orders")
    (root / package).mkdir(parents=True)
    app = (source / package / "OrderApplication.java").read_text("utf8")
    for before, after in [
        ("queryOrder", TOOL),
        ("orderId", "parcelId"),
        ("DEMO-1", "PK-1"),
    ]:
        assert before in app
        app = app.replace(before, after)
    (root / package / "OrderApplication.java").write_text(app, "utf8")
    shutil.copy(HERE / "ParcelTools.java", root / package)
    shutil.copy(HERE / "parcel.py", root)
    await command(
        [
            "pwsh",
            "-NoProfile",
            "-Command",
            "& mvn.cmd -B -ntp package; exit $LASTEXITCODE",
        ],
        root,
        root / "team.log",
    )
    return root


async def test(lab):
    root = await project(lab)

    async def up(s):
        args = (
            [
                "-jar",
                jar(root),
                "--server.port=18101",
                "--spring.ai.mcp.server.name=" + JAVA,
            ]
            if s == JAVA
            else [root / "parcel.py"]
        )
        lab.spawn(s, PORT[s], args, ["MERCURY_GATEWAY_PUBLIC_KEY"], python=s == PY)
        await lab.ready(s)
        await state(lab, s, [PORT[s]], tool=TOOL)

    async def put(servers, phase):
        data = policy(
            lab.version + 1,
            {
                (s, TOOL): ON
                if phase == "allow"
                else (phase == "revoke", phase == "revoke", False)
                for s in servers
            },
        )
        for row in data["assets"]:
            if phase == "allow":
                data["grants"].append(
                    dict(
                        asset=row["asset"],
                        application="order-demo",
                        subjectType="DEPARTMENT",
                        subjectId="orders",
                        enabled=True,
                    )
                )
        await change(lab, phase, [], document=data)

    async def attempt(cl, s, expect, parcel="PK-1"):
        sdk, wire, sid, who = cl
        key = full(s, TOOL)
        assert (key in {v.name for v in (await sdk.list_tools()).tools}) == (
            expect in ("SUCCESS", "ACCESS_DENIED")
        )
        offset = len(wire)
        try:
            r = await sdk.call_tool(key, {"parcelId": parcel})
        except McpError as e:
            assert (
                e.error.code
                == {"NOT_AUTHORIZED": -32001, "TOOL_OFFLINE": -32002}[expect]
            )
            meta = e.error.data
            actual = expect
        else:
            meta = r.meta
            actual = json.loads(r.content[0].text)
            if expect == "SUCCESS":
                assert not r.isError and r.structuredContent == actual == dict(
                    parcelId=parcel, source=s, cents=625 if s == JAVA else 725
                )
            else:
                assert r.isError and actual["code"] == expect
        ((_, status, tr, session),) = [
            row for row in wire[offset:] if row[0] == "tools/call"
        ]
        assert tr == meta["traceId"] and session == sid and status == 200
        await record(
            lab, s, TOOL, tr, expect, dict(meta=meta, actualResult=actual, subject=who)
        )

    lab.tool = full(JAVA, TOOL)
    if lab.mode == "ADMIN":
        admin(lab)
    else:
        local(lab, {})
    entrance(lab)
    await asyncio.gather(lab.ready("entrance"), gateway(lab))
    if lab.mode == "ADMIN":
        await lab.ready("admin")
    for s in PORT:
        await up(s)
        async with client(lab) as cl:
            await attempt(cl, s, "NOT_AUTHORIZED")
            if lab.mode == "ADMIN":
                await approve(lab)
            await put([s], "allow")
            await attempt(cl, s, "SUCCESS")
            await attempt(cl, s, "ACCESS_DENIED", "PK-2")
            async with client(lab, "admin") as foreign:
                await attempt(foreign, s, "ACCESS_DENIED")
            await put([s], "revoke")
            await attempt(cl, s, "NOT_AUTHORIZED")
            await put([s], "delist")
            await attempt(cl, s, "NOT_AUTHORIZED")
            await put([s], "allow")
            await lab.stop(s)
            await state(lab, s, [], tool=TOOL)
            await attempt(cl, s, "TOOL_OFFLINE")
            await up(s)
            await attempt(cl, s, "SUCCESS")
        await lab.stop(s)
        await state(lab, s, [], tool=TOOL)
    for s in PORT:
        await up(s)
    await put(PORT, "allow")
    async with client(lab) as cl:
        for s in PORT:
            await attempt(cl, s, "SUCCESS")
    await put(PORT, "delist")
