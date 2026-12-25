"""Isolated, bounded fault fixture. No production service switches."""

import os
import sys
import time
import asyncio
from pathlib import Path
from mercury_mcp import InvocationContext, MercuryMCP, ServerConfig, ToolFailure
from mercury_mcp.identity import gateway_verifier

cfg = ServerConfig(name="e-python", port=18088)
server = MercuryMCP(
    cfg.name,
    cfg.port,
    nacos_enabled="--offline" not in sys.argv,
    verifier=gateway_verifier(cfg, Path(os.environ["MERCURY_GATEWAY_PUBLIC_KEY"])),
    data_access=lambda c, a: c.application_id == "order-demo",
)


@server.tool(description="Count a synthetic business action")
async def queryOrder(action: str, marker: str, ctx: InvocationContext) -> str:
    def record(stage):
        with Path("counter").open("a", encoding="ascii") as f:
            f.write(f"{ctx.trace_id} {ctx.request_id} {ctx.policy_version} {stage}\n")

    record("entered")
    if action == "hold":
        end = time.monotonic() + 48
        while not Path("release").exists():
            if time.monotonic() > end:
                raise TimeoutError()
            await asyncio.sleep(0.025)
    if action == "business":
        raise ToolFailure()
    if action == "exception":
        raise RuntimeError(os.environ["E_EXCEPTION"])
    record("completed")
    if action == "serialize":
        return object()
    return os.environ["E_RESULT"]


server.run(stop_file=Path(sys.argv[-1]))
