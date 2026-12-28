"""Disposable M7-E. Run one group at a time, never attach to an existing registry."""

import asyncio
import hashlib
import sys
import time
from pathlib import Path
from zipfile import ZipFile
from importlib.metadata import version
from host import Lab, elapsed, jar, listeners


class ELab(Lab):
    def event(self, kind, **fields):
        self.history.append({"event": kind, **fields})
        super().event(kind, **fields)


async def run(base, release, name, product, driver):
    if not __debug__ or set(range(18105, 18111)).intersection(listeners()):
        raise RuntimeError("Use assertions and free ports")
    start = time.monotonic()
    lab = ELab(base, name, release)
    lab.history = []
    lab.acceptance = "E-01"
    lab.matrix = []
    with ZipFile(jar("mcp-gateway")) as z:
        libs = [Path(n).name for n in z.namelist() if "/mcp-core-" in n or "/h2-" in n]
    lab.event(
        "baseline",
        product=product,
        driver=driver,
        python=sys.version.split()[0],
        sdk=version("mcp"),
        nacosSDK=version("nacos-sdk-python"),
        libs=libs,
        artifacts={
            n: hashlib.sha256(jar(n).read_bytes()).hexdigest()
            for n in [
                "mcp-gateway",
                "entrance-gateway",
                "admin-server",
                "examples/order-mcp-server",
            ]
        },
    )
    try:
        if name == "m5":
            from accept import original

            await original(lab)
        elif name == "m6":
            from admin_d import legacy

            await legacy(lab)
        elif name == "api":
            from d_platform import execute

            await execute(lab)
        elif name in ("adual", "xdual"):
            from joint import dual

            await dual(lab)
        else:
            from e_cases import execute

            await execute(lab)
    except BaseException as exc:
        lab.event("failure", error=type(exc).__name__)
        raise
    finally:
        t = time.monotonic()
        await lab.close()
        lab.event("duration", wallMs=elapsed(start), cleanupMs=elapsed(t))
    lab.event("done", status="PASS")


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:]))
