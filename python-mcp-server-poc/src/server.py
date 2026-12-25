"""M1 synthetic tools. Process ownership remains with python-demo.ps1."""

import argparse
import os
from pathlib import Path

from mercury_mcp import MercuryMCP
from pydantic import BaseModel

NAME = "mercury-python-demo"


class Order(BaseModel):
    orderId: str
    status: str
    source: str


class Result(BaseModel):
    taskId: str
    status: str
    source: str


def create_server(port=18084, namespace="public"):
    key = os.environ.get("MERCURY_GATEWAY_PUBLIC_KEY")
    server = MercuryMCP(
        name=NAME, port=port, namespace=namespace, gateway_public_key=Path(key) if key else None
    )

    @server.tool(public=True)
    def queryOrder(orderId: str) -> Order:
        """Query a synthetic order by ID."""
        return Order(orderId=orderId, status="SHIPPED", source=NAME)

    @server.tool(public=True)
    async def queryResult(taskId: str) -> Result:
        """Query a synthetic Python task by ID."""
        return Result(taskId=taskId, status="COMPLETED", source=NAME)

    return server


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--port", type=int, default=18084)
    cli.add_argument("--namespace", default="public")
    cli.add_argument("--stop-file", type=Path)
    args = cli.parse_args()
    # M1 local gRPC proxy exception applies only to this standalone demo process.
    os.environ["no_grpc_proxy"] = ",".join(
        filter(None, [os.getenv("no_grpc_proxy"), "127.0.0.1", "localhost"])
    )
    create_server(args.port, args.namespace).run(stop_file=args.stop_file)
