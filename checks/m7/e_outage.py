"""M7-B-P2-03. Real registry restarts. Never prewarm the first business call."""

import asyncio
import json
import time
from cases import P, J, definition, members, start, state, full, logs
from joint import gateway, client, ref
from e_cases import entrance
from host import now, until, elapsed
import httpx
from launch import local, ON


async def cycles(lab):
    lab.mode = "XINGYUN"
    lab.tool = full(P, "describeStatus")
    local(lab, {(s, t): ON for s in (J, P) for t in ("queryOrder", "describeStatus")})
    # Avoid competing with three JVM boots during initial Python registration.
    start(lab, P)
    await lab.ready(P)

    async def registered():
        from cases import members

        return any(x["healthy"] and x["port"] == 18088 for x in await members(lab, P))

    await until(registered, 30, "initial registration")
    entrance(lab)
    start(lab, J)
    await asyncio.gather(gateway(lab), lab.ready("entrance"), lab.ready(J))
    await state(lab, P, [18088])
    await state(lab, J, [18086])

    async def visible():
        return any(
            r["gatewayToolName"] == lab.tool and r["callable"]
            for r in await lab.catalog()
        )

    async def offline():
        return not await visible()

    async def sample(i, n, at):
        async with client(lab, "admin") as (sdk, wire, sid, _):
            t = now()
            offset = len(wire)
            result = await sdk.call_tool(lab.tool, {"query": {"language": "en"}})
            ((_, code, trace, session),) = [
                r for r in wire[offset:] if r[0] == "tools/call"
            ]
            assert session == sid and code == 200
            a, b = logs(lab, trace)
            expected = (
                "SUCCESS"
                if not result.isError
                else json.loads(result.content[0].text)["code"]
            )
            lab.event(
                "first" if n == 1 else "new-probe",
                cycle=i,
                attempt=n,
                caseId=f"cycle-{i}-{n}",
                traceId=trace,
                sessionRef=ref(sid),
                http=code,
                started=t,
                elapsedFromVisibleMs=elapsed(at),
                isError=result.isError,
                outcome=expected,
                audit=a,
                service=b,
                selectionTime="UNKNOWN",
            )
            assert a[-1]["outcome"] == expected and len(b) == int(expected == "SUCCESS")
            if expected == "SUCCESS":
                assert (
                    json.loads(result.content[0].text)["label"] == "Shipped"
                    and b[0]["result"] == "OK"
                )
                return True
            assert expected == "DOWNSTREAM_ERROR" and a[-1]["dispatched"] == "false"
            return False

    await sample(0, 0, time.monotonic())
    for i in range(1, 6):
        await lab.stop("nacos")
        stopped = now()
        await until(offline, 180, "registry unavailable")
        times = dict(stopped=stopped, offline=now(), start=now())

        async def track():
            while True:
                try:
                    if "definition" not in times and await definition(lab, P):
                        times["definition"] = now()
                    if "healthy" not in times and any(
                        r["healthy"] and r["port"] == 18088
                        for r in await members(lab, P)
                    ):
                        times["healthy"] = now()
                    if "healthy" in times and "definition" in times:
                        return
                except (httpx.HTTPError, ValueError, KeyError):
                    pass
                await asyncio.sleep(0.12)

        async def boot():
            await lab.nacos()
            times["ready"] = now()

        restart = asyncio.create_task(boot())
        monitor = asyncio.create_task(track())
        try:
            await until(visible, 180, "first catalogue")
            at = time.monotonic()
            times["visible"] = now()
            success = await sample(i, 1, at)
            for n in range(2, 12):
                if success:
                    break
                await asyncio.sleep(0.6)
                success = await sample(i, n, at)
            assert success
            times["confirmed"] = now()
            await restart
            await asyncio.wait_for(monitor, 15)
            lab.event(
                "cycle",
                cycle=i,
                times=times,
                session="fresh after visibility",
                selectionTime="UNKNOWN",
            )
        finally:
            if not monitor.done():
                monitor.cancel()
            await asyncio.gather(restart, monitor, return_exceptions=True)
