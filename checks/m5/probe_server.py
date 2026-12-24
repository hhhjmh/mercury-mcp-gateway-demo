"""Isolated synthetic M7 fault fixture. Never shipped with the Starter."""

import asyncio
from pathlib import Path
import os
import sys

from mercury_mcp import InvocationContext, MercuryMCP, ServerConfig, ToolFailure
from mercury_mcp.identity import gateway_verifier


def main():
    config = ServerConfig(name="mercury-m5-probe", port=18089)
    verify = gateway_verifier(config, Path(os.environ["MERCURY_GATEWAY_PUBLIC_KEY"]))

    def verifier(request, tool):
        return None if tool == "rejectCaller" else verify(request, tool)

    server = MercuryMCP(
        config.name,
        config.port,
        verifier=verifier,
        data_access=lambda ctx, args: ctx.application_id == "mercury-demo"
        and ctx.user_id == "research",
    )

    @server.tool(description="Exercise a counted synthetic side effect")
    async def perform(action: str, marker: str, ctx: InvocationContext) -> str:
        with Path("executions.log").open("a", encoding="utf8") as file:
            file.write(ctx.trace_id + "\n")
        if action == "inflight":
            Path("entered").write_text(ctx.trace_id, encoding="ascii")
            while not Path("release").exists():
                await asyncio.sleep(0.025)
        if action == "timeout":
            await asyncio.sleep(6)
        if action == "business":
            raise ToolFailure()
        if action == "exception":
            raise RuntimeError(marker)
        if action == "serialize":
            return object()
        return marker

    @server.tool(description="Always reject the service identity")
    def rejectCaller(marker: str) -> str:
        raise AssertionError("Unverified caller reached business")

    server.run(stop_file=Path(sys.argv[1]))


if __name__ == "__main__":
    main()
