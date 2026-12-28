"""Single disposable F group. Only synthetic inputs. All paths are inside the private run."""

import asyncio
import sys
import time
import hashlib
from pathlib import Path
from e_run import ELab
from host import J, P, jar, until, elapsed, listeners
from cases import start, state, members, approve, publish, full, PAIR
from launch import ON, local
from joint import gateway, admin
from e_cases import entrance


class Lab(ELab):
    def spawn(self, label, port, args, *rest, **kwargs):
        if label == "gateway":
            args = ["-Dmercury.measure=true", *args]
        if label in ("admin", "entrance"):
            args = ["-Dmercury.measure=true", *args]
        return super().spawn(label, port, args, *rest, **kwargs)


async def setup(lab, servers=(P, J), items=None, refresh=100):
    items = items or {
        (s, t): ON for s in servers for t in ("describeStatus", "queryOrder")
    }
    if lab.mode == "ADMIN":
        admin(lab)
    else:
        local(lab, items)
    for s in servers:
        start(lab, s)
        await lab.ready(s)

        async def registered():
            return any(
                x["healthy"] and x["port"] == PAIR[s] for x in await members(lab, s)
            )

        await until(registered, 40, s)
    entrance(lab)
    await asyncio.gather(lab.ready("entrance"), gateway(lab, refresh=refresh))
    for s in servers:
        await state(lab, s, [PAIR[s]])
    if lab.mode == "ADMIN":
        await lab.ready("admin")
        await approve(lab)
        await publish(lab, items)
    lab.server = servers[0]
    lab.tool = full(lab.server)


async def execute(lab):
    await lab.nacos()
    if lab.name.endswith("route"):
        from f_route import test
    elif lab.name == "outage":
        from e_outage import cycles as test
    elif lab.name == "stop":
        from f_stop import test
    elif lab.name.endswith("load"):
        from f_load import test
    elif lab.name.endswith("policy"):
        from f_policy import test
    elif lab.name == "history":
        from f_history import test
    elif lab.name.endswith("team"):
        from f_team import test
    else:
        raise ValueError(lab.name)
    await test(lab)


async def run(base, release, name, sha):
    assert __debug__ and not set(range(18105, 18112)).intersection(listeners())
    start = time.monotonic()
    lab = Lab(base, name, release)
    lab.mode = "XINGYUN" if name.startswith("x") else "ADMIN"
    lab.history = []
    lab.acceptance = "F-01"
    lab.matrix = []
    lab.event(
        "baseline",
        sha=sha,
        mode=lab.mode,
        artifacts={
            n: hashlib.sha256(jar(n).read_bytes()).hexdigest()
            for n in (
                "mcp-gateway",
                "admin-server",
                "entrance-gateway",
                "examples/order-mcp-server",
            )
        },
    )
    try:
        await asyncio.wait_for(execute(lab), 1200)
    except BaseException as e:
        lab.event("failure", error=type(e).__name__)
        raise
    finally:
        await lab.close()
        lab.event("duration", ms=elapsed(start))
    lab.event("done", status="PASS")


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:]))
