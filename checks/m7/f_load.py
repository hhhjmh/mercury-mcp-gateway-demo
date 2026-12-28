"""Closed-loop SDK load. All windows include outstanding completions in the raw file."""

import asyncio
import time
from f_clock import millis
import json
import re
import os
from contextlib import AsyncExitStack, asynccontextmanager
import psutil
from cases import PAIR, ORDER, full, state, start, members
from host import J, P, G, text, BIN, until, environment
from joint import client, ref, McpError
from f_run import setup
from f_route import timings


def us():
    return time.perf_counter_ns() // 1000


async def queue(lab):
    r = (
        (await lab.http.get(G + "/audits/status", headers=lab.gheaders))
        .raise_for_status()
        .json()
    )
    return {
        k: r[k]
        for k in (
            "queued",
            "dropped",
            "failures",
            "permanentFailures",
            "duplicates",
            "ready",
        )
    }


@asynccontextmanager
async def monitoring(lab):
    done = asyncio.Event()
    lab.window = "idle"

    def capture():
        procs = {k: v[0] for k, v in lab.jobs.items()}
        procs["driver"] = psutil.Process()
        conns = psutil.net_connections("tcp")
        output = {}
        for k, p in procs.items():
            try:
                tree = [p] + p.children(recursive=True) if k == P else [p]
                pids = {t.pid for t in tree}
                cpu = sum(sum(t.cpu_times()[:2]) for t in tree)
                output[k] = dict(
                    pid=p.pid,
                    cpuSec=cpu,
                    rss=sum(t.memory_info().rss for t in tree),
                    threads=sum(t.num_threads() for t in tree),
                    handles=sum(t.num_handles() for t in tree),
                    tcp=sum(c.pid in pids and c.status == "ESTABLISHED" for c in conns),
                )
            except psutil.Error:
                continue
        return output

    async def poll():
        psutil.cpu_percent()
        while not done.is_set():
            t = us()
            resource = await asyncio.to_thread(capture)
            journal = await queue(lab)
            lab.event(
                "resources",
                window=lab.window,
                at=t,
                costUs=us() - t,
                procs=resource,
                journal=journal,
                systemCPU=psutil.cpu_percent(),
                available=psutil.virtual_memory().available,
            )
            try:
                await asyncio.wait_for(done.wait(), 0.9)
            except asyncio.TimeoutError:
                pass

    task = asyncio.create_task(poll())
    file = lab.dir / ("gc-" + str(lab.jobs["gateway"][0].pid) + ".txt")
    with file.open("wb") as fd:
        t = us()
        proc = await asyncio.create_subprocess_exec(
            BIN / "jstat.exe",
            "-gc",
            "-t",
            str(lab.jobs["gateway"][0].pid),
            "1000",
            "1200",
            stdout=fd,
            stderr=fd,
            env=dict(
                environment(),
                TMP=str(lab.dir / "gateway/tmp"),
                TEMP=str(lab.dir / "gateway/tmp"),
            ),
        )
        try:
            yield
        finally:
            done.set()
            if proc.returncode is None:
                proc.terminate()
            await proc.wait()
            await task
    lines = text(file).splitlines()
    assert any("YGC" in line for line in lines), (
        "jstat did not observe the isolated Gateway"
    )
    header = next(i for i, line in enumerate(lines) if "YGC" in line)
    keys = lines[header].split()
    data = [
        line.split() for line in lines[header + 1 :] if len(line.split()) == len(keys)
    ]
    assert data
    lab.event("gc", start=t, keys=keys, data=data)


async def test(lab):
    await setup(lab)
    rows = []
    expected = {full(s) for s in PAIR}

    async def one(cl, op, server):
        sdk, wire, sid, who = cl
        offset = len(wire)
        t = us()
        outcome = "UNKNOWN"
        row = dict(op=op, session=ref(sid), server=server, start=t, window=lab.window)
        try:
            if op == "list":
                wanted = (
                    expected
                    if who != "admin"
                    else expected | {full(s, "describeStatus") for s in PAIR}
                )
                row["visible"] = len(wanted)
                page = await sdk.list_tools()
                assert (
                    not page.nextCursor
                    and len(page.tools) == len(wanted)
                    and {v.name for v in page.tools} == wanted
                )
            elif op == "deny":
                try:
                    await sdk.call_tool(
                        full(server, "describeStatus"), {"query": {"language": "en"}}
                    )
                except McpError as error:
                    assert error.error.code == -32001
                    row["meta"] = error.error.data["traceId"]
                else:
                    raise AssertionError("unexpected grant")
            else:
                result = await sdk.call_tool(full(server), ORDER)
                assert not result.isError and result.structuredContent == dict(
                    **ORDER, status="SHIPPED", source=server
                )
                row["meta"] = result.meta["traceId"]
            end = us()
            method = "tools/list" if op == "list" else "tools/call"
            ((_, code, trace, session),) = [v for v in wire[offset:] if v[0] == method]
            assert (
                code == 200
                and session == sid
                and row.get("meta", trace) == trace
                and trace
            )
            row.update(trace=trace, end=end, us=end - t)
            outcome = "DENIED" if op == "deny" else "SUCCESS"
        except BaseException as e:
            outcome = (
                "TIMEOUT"
                if isinstance(e, asyncio.TimeoutError)
                or "timeout" in type(e).__name__.lower()
                else "FAIL"
            )
            row.update(error=type(e).__name__)
            raise
        finally:
            row["outcome"] = outcome
            rows.append(row)

    async def window(clients, kind, repeat, duration):
        count = len(clients)
        label = f"{lab.phase}/{kind}/{count}/{repeat}"
        lab.window = label
        begin = us()
        cutoff = begin + int(duration * 1e6)
        base = len(rows)

        async def worker(i, cl):
            n = i
            while us() < cutoff:
                if kind == "mixed":
                    op, server = [("list", "-"), ("call", J), ("call", P), ("deny", P)][
                        n % 4
                    ]
                else:
                    op, server = ("list", "-") if kind == "list" else ("call", kind)
                await one(cl, op, server)
                n += 1

        tasks = [asyncio.create_task(worker(i, cl)) for i, cl in enumerate(clients)]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            end = us()
            with (lab.dir / "requests.jsonl").open("a", encoding="utf8") as file:
                for row in rows[base:]:
                    file.write(json.dumps(row) + "\n")
            lab.event(
                "window",
                label=label,
                start=begin,
                cutoff=cutoff,
                end=end,
                attempts=len(rows) - base,
            )
        assert len(rows) > base and psutil.virtual_memory().available > 768 * 1024**2
        stat = await queue(lab)
        assert stat["queued"] < 2048 and not stat["dropped"] and not stat["failures"]
        lab.window = "cool"
        await asyncio.sleep(0.6)

    async with monitoring(lab):
        await asyncio.sleep(3)
        async with AsyncExitStack() as stack:
            clients = []
            lab.phase = "single"
            for n in (1, 2, 4):
                while len(clients) < n:
                    cl = await stack.enter_async_context(client(lab))
                    await cl[0].list_tools()
                    clients.append(cl)
                for kind in ("list", J, P, "mixed"):
                    await window(clients, kind, "warm", 1)
                    for rep in (1, 2):
                        await window(clients, kind, rep, 4)
                if os.environ.get("F_PILOT"):
                    break
            if not os.environ.get("F_PILOT"):
                await window(clients, "mixed", "sustain", 30)
                for s, p in [(J, 18087), (P, 18089)]:
                    label = "member" + str(p)
                    begin = time.perf_counter()
                    start(lab, s, p, label)
                    await lab.ready(label)

                    async def healthy():
                        return any(
                            x["port"] == p and x["healthy"]
                            for x in await members(lab, s)
                        )

                    await until(healthy, 45)
                    registered = millis(begin)
                    await state(lab, s, sorted([PAIR[s], p]))
                    lab.event(
                        "member",
                        server=s,
                        port=p,
                        healthy=registered,
                        visible=millis(begin),
                    )
                    lab.phase = "pair"
                    await window(clients, s, 1, 5)
                    begin = time.perf_counter()
                    await lab.stop(label)
                    stopped = millis(begin)
                    await state(lab, s, [PAIR[s]])
                    lab.event("removed", server=s, stop=stopped, visible=millis(begin))
                    lab.phase = "after"
                    await window(clients, s, 1, 3)
        async with client(lab, "admin") as role:
            lab.phase = "role-four"
            await window([role], "list", "warm", 1)
            for rep in (1, 2):
                await window([role], "list", rep, 4)
        lab.window = "released"
        await asyncio.sleep(12)
    await reconcile(lab, rows)


async def reconcile(lab, rows):
    from collections import defaultdict

    index = defaultdict(dict)
    markers = {
        "entrance timing ": "entry",
        "mcp ingress ": "ingress",
        "mcp list ": "list",
        "mcp audit ": "audit",
        "mcp requestId=": "service",
    }
    phase = timings(lab)
    for label, file in lab.logs:
        if label in ("nacos", "admin"):
            continue
        for line in text(file).splitlines():
            for pattern, key in markers.items():
                if pattern not in line:
                    continue
                attrs = dict(re.findall(r"(\w+)=([^\s]+)", line))
                if key == "audit" and attrs["stage"] not in ("DENIED", "COMPLETED"):
                    continue
                trace = attrs.get("traceId", attrs.get("trace"))
                assert key not in index[trace], key
                index[trace][key] = attrs
                break
    assert len(set(r["trace"] for r in rows)) == len(rows)
    pair = {J: set(), P: set()}
    with (lab.dir / "joined.jsonl").open("w", encoding="utf8") as file:
        for row in rows:
            tr = row["trace"]
            entry = index[tr]
            gw = entry["ingress"]
            assert gw["parentRequestId"] == entry["entry"]["request"]
            row.update(
                entryUs=int(entry["entry"]["us"]),
                entranceId=gw["parentRequestId"],
                gatewayId=gw["requestId"],
            )
            if row["op"] == "list":
                assert (
                    int(entry["list"]["count"]) == row["visible"]
                    and "audit" not in entry
                )
            else:
                end = entry["audit"]
                assert end["requestId"] == row["gatewayId"]
                row.update(gatewayUs=int(end["elapsedUs"]))
            if row["op"] == "call":
                server = row["server"]
                member = entry["service"]
                assert (
                    end["outcome"] == "SUCCESS"
                    and end["downstreamRequestId"] == member["requestId"]
                )
                assert (
                    member["server"] == server
                    and gw["requestId"] == member["parentRequestId"]
                    and member["result"] == "OK"
                )
                timing = phase[tr]
                assert (
                    timing["request"] == gw["requestId"] and timing["phase"] == "reply"
                )
                if row["window"].startswith("pair/"):
                    pair[server].add(timing["port"])
                else:
                    assert timing["port"] == PAIR[server]
                service = int(member["elapsedUs"])
                row.update(
                    serviceId=member["requestId"],
                    serviceUs=service,
                    extraUs=row["us"] - service,
                    gatewayExtraUs=row["gatewayUs"] - service,
                    phase=timing,
                )
            else:
                assert tr not in phase and "service" not in entry
                if row["op"] == "deny":
                    assert end["stage"] == "DENIED"
            file.write(json.dumps(row) + "\n")
    for s, ports in pair.items():
        if not os.environ.get("F_PILOT"):
            assert ports == {PAIR[s], 18087 if s == J else 18089}
    assert (await queue(lab))["queued"] == 0
    lab.event(
        "verified", attempts=len(rows), ports={s: sorted(ps) for s, ps in pair.items()}
    )
