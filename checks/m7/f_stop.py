"""Observe SDK ownership across Spring/Tomcat shutdown. No application retry."""

import asyncio
import json
import re
import time
from f_clock import millis
import httpx
from f_run import setup
from cases import synced, state, logs, ORDER
from host import J, text, listeners, until
from joint import (
    gateway,
    client,
    headers,
    URL,
    ClientSession,
    streamable_http_client,
    ref,
)


async def test(lab):
    await setup(lab, (J,))
    traces = []
    for case in ("idle", "initialized", "listed", "retained", "closed"):
        wire = []
        log = lab.jobs["gateway"][3]
        pid = lab.jobs["gateway"][0].pid

        async def capture(r):
            k = (
                json.loads(r.request.content)["method"]
                if r.request.method == "POST"
                else r.request.method
            )
            wire.append((k, r.status_code, r.headers.get("X-Mercury-Trace-Id")))

        async def stop():
            start = time.perf_counter()
            status = await lab.admin("/audits/status")
            await lab.stop("gateway")
            body = text(log)
            assert 19000 not in listeners()
            lab.event(
                "stop",
                case=case,
                pid=pid,
                ms=millis(start),
                status=status,
                graceful="Graceful shutdown complete" in body,
                aborted="Graceful shutdown aborted" in body,
                summary=re.findall(
                    r"MCP (?:audit shutdown|stream shutdown)[^\n]+", body
                ),
            )

            assert (
                "Graceful shutdown complete" in body
                and "Graceful shutdown aborted" not in body
            )
            assert (
                "MCP audit shutdown queued=0 inFlight=false" in body
                and "writerAlive=false" in body
            )

        if case == "idle":
            await stop()
        elif case == "closed":
            async with client(lab) as cl:
                result = await cl[0].call_tool(lab.tool, ORDER)
                assert not result.isError
                traces.append(result.meta["traceId"])
            await stop()
        else:
            async with httpx.AsyncClient(
                headers=headers("order-user"),
                trust_env=False,
                timeout=60,
                event_hooks={"response": [capture]},
            ) as http:
                async with streamable_http_client(URL, http_client=http) as (
                    rx,
                    tx,
                    get_id,
                ):
                    async with ClientSession(rx, tx) as sdk:
                        await sdk.initialize()
                        sid = ref(get_id())
                        if case != "initialized":
                            assert lab.tool in {
                                t.name for t in (await sdk.list_tools()).tools
                            }
                        if case == "retained":
                            result = await sdk.call_tool(lab.tool, ORDER)
                            assert not result.isError
                            traces.append(result.meta["traceId"])
                        await asyncio.sleep(0.3)
                        await stop()
            lab.event("wire", case=case, sessionRef=sid, methods=wire)
            assert all(code in (200, 202, 503) for _, code, _ in wire)
            assert any(method == "DELETE" and code == 503 for method, code, _ in wire)
        await gateway(lab, refresh=100)
        await state(lab, J, [18086])
        await synced(lab)

        async def durable():
            for tr in traces:
                data = await lab.admin(
                    "/audits/calls", "POST", dict(page=1, traceId=tr)
                )
                if len(data["items"]) != 3:
                    return False
                a, b = logs(lab, tr)
                assert len(a) == 3 and len(b) == 1
            return True

        await until(durable, 8)
        async with client(lab) as cl:
            assert lab.tool in {t.name for t in (await cl[0].list_tools()).tools}
        lab.event("restarted", case=case, durable=list(traces))
