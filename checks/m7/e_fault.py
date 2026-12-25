"""Use real Starter tools; lose a response only after receipt by the relay."""

import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4
from aiohttp import web
from cases import Q, logs, session, state
from host import text
from e_cases import entrance, management, probe, counter
from joint import gateway, change, client, USER, ref
from faults import member

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m5"))
from identity_matrix import signed


def result(lab, r, expected, internal=False):
    assert len(r.content) == 1 and r.structuredContent is None and not r.content[0].meta
    assert r.isError == (expected != "SUCCESS")
    meta = r.meta
    keys = {"traceId", "requestId"}
    if expected not in {
        "RESULT_UNKNOWN",
        "DOWNSTREAM_ERROR",
        "TIMEOUT",
        "UNAUTHENTICATED",
        "PROTOCOL_ERROR",
    }:
        keys.add("parentRequestId")
        if internal:
            keys.add("mercury/executed")
    assert set(meta) == keys, (expected, list(meta))
    if r.isError:
        obj = json.loads(r.content[0].text)
        assert (
            obj["code"] == expected
            and obj["requestId"] == meta["requestId"]
            and obj["traceId"] == meta["traceId"]
        )
        assert set(obj) <= {"code", "traceId", "requestId", "parentRequestId"}
        assert not any(x in r.content[0].text for x in lab.canary.values())
    else:
        raw = r.content[0].text
        assert (json.loads(raw) if lab.server == "e-java" else raw) == lab.canary[
            "result"
        ]
    return meta


def args(lab, action):
    return (
        {}
        if action == "input"
        else {"action": action, "marker": lab.canary["argument"] + uuid4().hex[:6]}
    )


def sample(lab, trace, action, expected):
    a, b = logs(lab, trace)
    (svc,) = b
    assert svc["result"] == ("OK" if expected == "SUCCESS" else expected)
    events = counter(lab, trace)
    target = (
        []
        if action in ("input", "unauth")
        else ["entered"]
        if action in ("exception", "business")
        else ["entered", "completed"]
    )
    assert [v[-1] for v in events] == target, (action, svc["phase"], events)
    if action in ("business", "exception", "input", "serialize"):
        assert (
            svc["phase"]
            == {
                "business": "business",
                "exception": "business",
                "input": "input",
                "serialize": "serialize" if lab.server == "e-java" else "output",
            }[action]
        )
    assert (svc["dispatched"].lower() == "true") == bool(events)
    return svc, events


async def forward(lab, cl, action, expected, case):
    sdk, wire, sid, _ = cl
    offset = len(wire)
    r = await sdk.call_tool(lab.tool, args(lab, action))
    ((_, http, trace, session_id),) = [v for v in wire[offset:] if v[0] == "tools/call"]
    assert session_id == sid and http == 200
    a, b = logs(lab, trace)
    lab.event(
        "response",
        caseId=case,
        traceId=trace,
        expected=expected,
        actual=a[-1]["outcome"],
        isError=r.isError,
    )
    m = result(lab, r, expected)
    assert trace == m["traceId"]
    assert a[-1]["outcome"] == expected and all(
        int(v["policyVersion"]) == lab.version for v in a
    )
    assert [v["stage"] for v in a] == (
        ["ADMITTED", "COMPLETED"]
        if expected == "DOWNSTREAM_ERROR"
        else ["ADMITTED", "DISPATCHED", "COMPLETED"]
    )
    assert (
        f"traceId={trace} requestId={a[0]['parentRequestId']} stage=RECEIVED"
        in text(lab.jobs["entrance"][3])
    )
    ev = []
    if expected in ("DOWNSTREAM_ERROR", "PROTOCOL_ERROR"):
        assert not b and not counter(lab, trace)
    else:
        svc, ev = sample(
            lab,
            trace,
            action,
            "SUCCESS" if expected in ("TIMEOUT", "RESULT_UNKNOWN") else expected,
        )
        assert (
            svc["parentRequestId"] == a[0]["requestId"]
            and int(svc["policyVersion"]) == lab.version
        )
        if expected not in ("TIMEOUT", "RESULT_UNKNOWN"):
            assert svc["requestId"] == m["requestId"] == a[-1]["downstreamRequestId"]
            assert m["parentRequestId"] == a[0]["requestId"]
    if expected in ("DOWNSTREAM_ERROR", "TIMEOUT", "RESULT_UNKNOWN", "PROTOCOL_ERROR"):
        assert a[-1]["executed"] == "null"
    else:
        assert a[-1]["executed"] == str(bool(ev)).lower()
    lab.event(
        "fault",
        caseId=case,
        mode=lab.mode,
        traceId=trace,
        requestId=a[0]["requestId"],
        sessionRef=ref(sid),
        http=http,
        public=m,
        audit=a,
        service=b,
        counter=ev,
        executions=int(bool(ev)),
        outcome=expected,
    )


async def errors(lab):
    lang = "java" if lab.name[1] == "j" else "python"
    port = 18086 if lang == "java" else 18088
    entrance(lab)
    if lab.mode == "ADMIN":
        management(lab)
        await lab.ready("admin")
    await asyncio.gather(lab.ready("entrance"), gateway(lab))
    await probe(lab, lang)
    await change(lab, "open", [USER])
    cases = [
        ("ok", "SUCCESS"),
        ("input", "INVALID_ARGUMENT"),
        ("business", "BUSINESS_ERROR"),
        ("exception", "INTERNAL_ERROR"),
        ("serialize", "INTERNAL_ERROR"),
        ("back", "SUCCESS"),
    ]
    async with session(port=port) as (sdk, _, _):
        for action, expected in [cases[0], ("unauth", "UNAUTHENTICATED"), *cases]:
            jwt = signed(
                (lab.dir / "sign.pem").read_bytes(),
                lab.server,
                policyVersion=lab.version,
            )
            r = await sdk.call_tool(
                Q,
                args(lab, action),
                meta={} if action == "unauth" else {"mercury/identity": jwt},
            )
            m = result(lab, r, expected, True)
            svc, ev = sample(lab, m["traceId"], action, expected)
            if action != "unauth":
                assert m["mercury/executed"] == bool(ev)
            lab.event(
                "direct",
                caseId=action,
                mode=lab.mode,
                expected=expected,
                isError=r.isError,
                internal=m,
                service=svc,
                counter=ev,
            )
    async with client(lab) as cl:
        for action, expected in cases:
            await forward(lab, cl, action, expected, action)
        await lab.stop(lab.server)
        await state(lab, lab.server, [])
        options = (
            ["--offline"]
            if lang == "python"
            else ["--spring.ai.alibaba.mcp.nacos.register.enabled=false"]
        )
        lab.spawn(
            lab.server,
            port,
            [*lab.probe_args, *options],
            ["MERCURY_GATEWAY_PUBLIC_KEY"],
            dict(E_RESULT=lab.canary["result"], E_EXCEPTION=lab.canary["exception"]),
            python=lang == "python",
        )
        await lab.ready(lab.server)
        async with member(lab, lab.server, 18104):
            await state(lab, lab.server, [18104])
            await forward(lab, cl, "ok", "DOWNSTREAM_ERROR", "connect")
            await relay(lab, cl, port)


async def relay(lab, cl, port):
    observed = []
    release = asyncio.Event()

    async def handle(req):
        data = await req.read()
        if req.method == "GET":
            return web.Response(status=405)
        message = json.loads(data) if data else {}
        method = message.get("method", req.method)
        observed.append(method)
        if method == "tools/call" and fault == "protocol":
            return web.json_response(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32602, "message": "Invalid params"},
                }
            )
        headers = {
            k: v
            for k, v in req.headers.items()
            if k.lower()
            in ("accept", "content-type", "mcp-session-id", "mcp-protocol-version")
        }
        r = await lab.http.request(
            req.method, f"http://127.0.0.1:{port}/mcp", headers=headers, content=data
        )
        if method == "tools/call":
            if fault == "lost":
                req.transport.abort()
            if fault == "timeout":
                await asyncio.wait_for(release.wait(), 25)
        return web.Response(
            status=r.status_code,
            body=r.content,
            headers={
                k: v
                for k, v in r.headers.items()
                if k.lower()
                in ("content-type", "mcp-session-id", "mcp-protocol-version")
            },
        )

    app = web.Application()
    app.router.add_route("*", "/mcp", handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 18104).start()
        for fault, expected in [
            ("connect-back", "SUCCESS"),
            ("protocol", "PROTOCOL_ERROR"),
            ("rpc-back", "SUCCESS"),
            ("timeout", "TIMEOUT"),
            ("timer-back", "SUCCESS"),
            ("lost", "RESULT_UNKNOWN"),
            ("loss-back", "SUCCESS"),
        ]:
            pos = len(observed)
            await forward(lab, cl, "ok", expected, fault)
            if fault == "timeout":
                release.set()
            assert observed[pos:].count("tools/call") == 1
            lab.event("transport", caseId=fault, methods=observed[pos:])
    finally:
        release.set()
        await runner.cleanup()
