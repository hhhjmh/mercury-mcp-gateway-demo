"""Do not touch selection before the first call. Old and new SDK sessions are separate samples."""

import asyncio
import json
import re
import time
import os
from contextlib import AsyncExitStack
import httpx
from f_run import setup
from cases import PAIR, definition, members, full, logs
from host import until, text
from joint import client, ref


def timings(lab):
    values = {}
    for label, f in lab.logs:
        if label != "gateway":
            continue
        for line in text(f).splitlines():
            if "mcp timing trace=" not in line:
                continue
            entry = dict(re.findall(r"(\w+)=([^\s]+)", line.split("mcp timing ")[-1]))
            assert entry["trace"] not in values
            values[entry["trace"]] = {
                k: int(v) if re.fullmatch("-?[0-9]+", v) else v
                for k, v in entry.items()
            }
    return values


async def test(lab):
    await setup(lab)
    rounds = int(os.environ.get("F_ROUNDS", "2"))
    assert 1 <= rounds <= 5
    lab.tool = full(lab.server, "describeStatus")
    begin = time.perf_counter_ns()

    def ms():
        return (time.perf_counter_ns() - begin) // 1000000

    async def sample(cl, s, age, i, n, visible):
        sdk, wire, sid, _ = cl
        offset = len(wire)
        start = ms()
        r = await sdk.call_tool(
            full(s, "describeStatus"), {"query": {"language": "en"}}
        )
        end = ms()
        ((_, code, tr, session),) = [v for v in wire[offset:] if v[0] == "tools/call"]
        assert session == sid and code == 200 and r.meta["traceId"] == tr
        a, b = logs(lab, tr)
        result = json.loads(r.content[0].text)
        outcome = result["code"] if r.isError else "SUCCESS"
        timing = timings(lab)[tr]
        lab.event(
            "attempt",
            cycle=i,
            server=s,
            age=age,
            number=n,
            sessionRef=ref(sid),
            start=start,
            finish=end,
            visible=visible,
            traceId=tr,
            requestId=a[0]["requestId"],
            http=code,
            outcome=outcome,
            timing=timing,
            audit=a,
            service=b,
        )
        assert a[-1]["outcome"] == outcome and len(b) == int(not r.isError)
        if not r.isError:
            assert (
                result["label"] == "Shipped"
                and b[0]["server"] == s
                and b[0]["result"] == "OK"
            )
            assert (
                b[0]["parentRequestId"] == timing["request"]
                and timing["port"] == PAIR[s]
            )
            return True
        assert outcome == "DOWNSTREAM_ERROR" and a[-1]["dispatched"] == "false"
        return False

    async with AsyncExitStack() as stack:
        old = {}
        for s in PAIR:
            old[s] = await stack.enter_async_context(client(lab, "admin"))
            assert await sample(old[s], s, "control", 0, 0, ms())
        for i in range(1, rounds + 1):
            points = {"inject": ms()}
            await lab.stop("nacos")
            points["stopped"] = ms()

            async def off():
                return not any(v["callable"] for v in await lab.catalog())

            await until(off, 160)
            points["offline"] = ms()

            async def boot():
                await lab.nacos()
                points["ready"] = ms()

            async def watch(s):
                while True:
                    try:
                        if s + "-definition" not in points and await definition(lab, s):
                            points[s + "-definition"] = ms()
                        if s + "-health" not in points and any(
                            x["healthy"] and x["port"] == PAIR[s]
                            for x in await members(lab, s)
                        ):
                            points[s + "-health"] = ms()
                        if s + "-definition" in points and s + "-health" in points:
                            return
                    except (httpx.HTTPError, ValueError, KeyError):
                        pass
                    await asyncio.sleep(0.12)

            async def probe(s):
                deadline = ms() + 170000
                while not any(
                    v["callable"] and v["gatewayToolName"] == full(s, "describeStatus")
                    for v in await lab.catalog()
                ):
                    assert ms() < deadline
                    await asyncio.sleep(0.1)
                at = ms()
                points[s + "-visible"] = at

                async def run(cl, age):
                    for n in range(1, 7):
                        if await sample(cl, s, age, i, n, at):
                            return
                        await asyncio.sleep(0.6)
                    raise AssertionError("no recovery")

                async def fresh():
                    async with client(lab, "admin") as cl:
                        await run(cl, "fresh")

                await asyncio.gather(run(old[s], "existing"), fresh())

            tasks = [
                asyncio.create_task(job)
                for job in [
                    boot(),
                    *(watch(s) for s in PAIR),
                    *(probe(s) for s in PAIR),
                ]
            ]
            try:
                await asyncio.wait_for(asyncio.gather(*tasks), 200)
            finally:
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            lab.event("cycle", cycle=i, monotonicMs=points)
