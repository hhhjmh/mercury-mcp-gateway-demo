"""Joint checks. The frozen products receive only ordinary configuration."""

import asyncio
import json
import secrets
from pathlib import Path
from cases import Q, logs, approve, state
from host import A, jar, now, text, until
from joint import USER, NO, client, change, check, ref, gateway
from d_platform import effective, choose

HERE = Path(__file__).parent.resolve()


async def execute(lab):
    lab.mode = "XINGYUN" if lab.name.startswith("x") else "ADMIN"
    lab.staff = {
        d: "MERCURY_" + d.upper() + "_READER_TOKEN" for d in ["research", "customer"]
    }
    lab.keys.update({v: secrets.token_urlsafe(32) for v in lab.staff.values()})
    lab.staff["platform"] = "MERCURY_ADMIN_TOKEN"
    lab.canary = {
        k: "synth" + k + secrets.token_hex(9)
        for k in ["argument", "result", "exception", "identity", "credential", "key"]
    }
    (lab.dir / "canaries.json").write_text(json.dumps(lab.canary), "ascii")
    await lab.nacos()
    if lab.name == "transfer":
        await transfer(lab)
    else:
        from e_matrix import route

        await route(lab)
    for label in list(lab.jobs):
        if label != "nacos":
            await lab.stop(label)


def entrance(lab):
    lab.spawn(
        "entrance", 8080, ["-jar", jar("entrance-gateway")], ["MERCURY_INTERNAL_KEY"]
    )


def management(lab, extra=None):
    lab.spawn(
        "admin",
        19090,
        ["-jar", jar("admin-server")],
        [
            "MERCURY_ADMIN_PULL_KEY",
            "MERCURY_CATALOG_KEY",
            "MERCURY_INTERNAL_KEY",
            "MERCURY_AUDIT_KEY_FILE",
            *lab.staff.values(),
        ],
        extra,
    )


async def probe(lab, lang):
    from identity import compile_fixture

    s = "e-" + lang
    port = 18088 if lang == "python" else 18086
    choose(lab, s)
    if lang == "java":
        cp = await compile_fixture(lab.dir, "examples/order-mcp-server", "ErrorProbe")
        args = ["-cp", cp, "m7.fixture.ErrorProbe", "--spring.ai.mcp.server.name=" + s]
    else:
        args = [HERE / "e_probe.py"]
    lab.probe_args = args
    lab.spawn(
        s,
        port,
        args,
        ["MERCURY_GATEWAY_PUBLIC_KEY"],
        dict(E_RESULT=lab.canary["result"], E_EXCEPTION=lab.canary["exception"]),
        python=lang == "python",
    )
    await lab.ready(s)
    await state(lab, s, [port])
    if lab.mode == "ADMIN":
        await approve(lab)


def counter(lab, trace):
    return [
        line.split()[1:]
        for line in text(lab.dir / lab.server / "counter").splitlines()
        if line.split()[0] == trace
    ]


async def rows(lab, trace, n):
    async def ready():
        r = (await lab.admin("/audits/calls", "POST", dict(traceId=trace)))["items"]
        if len(r) == n:
            return r

    return await until(ready, 6, "audit phases")


async def see(lab, phase, trace, stages, owner, origin):
    allrows = await rows(lab, trace, len(stages))
    assert sorted(r["stage"] for r in allrows) == sorted(stages)
    rid = allrows[0]["request_id"]
    for who in ["platform", "research", "customer"]:
        for field, val in [
            ("traceId", trace),
            ("requestId", rid),
            ("server", lab.server),
        ]:
            q = dict(server=lab.server)
            q[field] = val
            r = await lab.http.post(
                A + "/audits/calls",
                headers={"Authorization": "Bearer " + lab.keys[lab.staff[who]]},
                json=q,
            )
            visible = [
                v["stage"] for v in r.json().get("items", []) if v["trace_id"] == trace
            ]
            http = 200 if who in ("platform", owner) else 403
            expected = stages if who == "platform" or who == origin == owner else []
            lab.event(
                "projection",
                phase=phase,
                role=who,
                filter=field,
                traceId=trace,
                requestId=rid,
                http=r.status_code,
                expectedHttp=http,
                visible=visible,
                expected=expected,
            )
            assert r.status_code == http and sorted(visible) == sorted(expected), (
                "projection",
                phase,
                who,
                visible,
            )
    return allrows


async def counted(lab, cl, case, action="ok"):
    sdk, wire, sid, _ = cl
    pos = len(wire)
    v = lab.version
    result = await sdk.call_tool(
        lab.tool, dict(action=action, marker=lab.canary["argument"])
    )
    ((_, http, trace, session),) = [w for w in wire[pos:] if w[0] == "tools/call"]
    assert session == sid and http == 200 and result.meta["traceId"] == trace
    assert not result.isError and result.content[0].text == lab.canary["result"]
    a, b = logs(lab, trace)
    assert [r["stage"] for r in a] == ["ADMITTED", "DISPATCHED", "COMPLETED"] and len(
        b
    ) == 1
    assert all(int(row["policyVersion"]) == v for row in a)
    assert (
        b[0]["parentRequestId"] == a[0]["requestId"] == result.meta["parentRequestId"]
    )
    assert b[0]["requestId"] == result.meta["requestId"] == a[-1]["downstreamRequestId"]
    observed = counter(lab, trace)
    assert [r[-1] for r in observed] == ["entered", "completed"]
    lab.event(
        "counted",
        caseId=case,
        sessionRef=ref(sid),
        traceId=trace,
        requestId=a[0]["requestId"],
        admission=v,
        current=lab.version,
        counter=observed,
        audit=a,
    )
    return trace


async def transfer(lab):
    entrance(lab)
    management(lab)
    await asyncio.gather(gateway(lab), lab.ready("entrance"), lab.ready("admin"))
    await probe(lab, "python")
    await change(lab, "A", [USER])
    await effective(lab, 1)
    stages = ["ADMITTED", "DISPATCHED", "COMPLETED"]
    release = lab.dir / lab.server / "release"
    async with client(lab) as cl, client(lab) as other:
        before = await counted(lab, cl, "before")
        await see(lab, "before", before, stages, "research", "research")
        task = asyncio.create_task(counted(lab, cl, "held", "hold"))
        try:

            async def entered():
                lines = text(lab.dir / lab.server / "counter").splitlines()
                if len(lines) == 3:
                    return lines[-1].split()[0]

            trace = await until(entered, 5)
            lab.event("entered", traceId=trace, at=now())
            await see(lab, "admitted", trace, stages[:2], "research", "research")
            await change(lab, "close", [], published=False, exposure=False)
            await effective(lab, 2)
            await check(lab, other, "new-denied", NO)
            assert len(text(lab.dir / lab.server / "counter").splitlines()) == 3
            start = now()
            await lab.admin(
                "/servers/" + lab.server + "/owner",
                "PUT",
                dict(department="customer", owner="next"),
            )
            lab.event("transfer", begin=start, committedBy=now(), traceId=trace)
            await see(lab, "moved", trace, stages[:2], "customer", "research")
            assert not task.done()
        finally:
            release.touch()
            done = await task
        assert done == trace
        await see(lab, "completed", trace, stages, "customer", "research")
        await see(lab, "old-control", before, stages, "customer", "research")
        await lab.admin(f"/tools/{lab.server}/{Q}/review", "POST", dict(approved=True))
        await change(lab, "B", [USER])
        after = await counted(lab, cl, "after")
        await see(lab, "new-control", after, stages, "customer", "customer")
