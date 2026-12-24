"""独立 Streamable HTTP 示例。监听成功后登记，停止时只注销本实例。"""
import argparse
import asyncio
import logging
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

from registry import NAME, register

mcp = FastMCP(NAME, host="127.0.0.1", stateless_http=True, streamable_http_path="/mcp")
log = logging.getLogger("uvicorn.error")


class Order(BaseModel):
    orderId: str
    status: str
    source: str


class Result(BaseModel):
    taskId: str
    status: str
    source: str


@mcp.tool()
def queryOrder(orderId: str) -> Order:
    """Query a synthetic order by ID."""
    log.info("business service=%s tool=queryOrder id=%r", NAME, orderId)
    return Order(orderId=orderId, status="SHIPPED", source=NAME)


@mcp.tool()
def queryResult(taskId: str) -> Result:
    """Query a synthetic Python task by ID."""
    log.info("business service=%s tool=queryResult id=%r", NAME, taskId)
    return Result(taskId=taskId, status="COMPLETED", source=NAME)


async def serve(port: int, namespace: str, stop: Path | None):
    config = uvicorn.Config(mcp.streamable_http_app(), host="127.0.0.1", port=port)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        while not server.started and not task.done():
            await asyncio.sleep(0.1)
        if server.started:
            async with register(await mcp.list_tools(), port, namespace):
                log.info("registered %s port=%d", NAME, port)
                while not task.done() and not server.should_exit and not (stop and stop.exists()):
                    await asyncio.sleep(0.25)
    finally:
        server.should_exit = True
        await task


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18084)
    parser.add_argument("--namespace", default="public")
    parser.add_argument("--stop-file", type=Path)
    args = parser.parse_args()
    asyncio.run(serve(args.port, args.namespace, args.stop_file))
