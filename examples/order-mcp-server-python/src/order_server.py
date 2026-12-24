"""A standalone consumer of the installed Mercury distribution."""

import argparse
import os
from pathlib import Path

from mercury_mcp import MercuryMCP
from pydantic import BaseModel


class Order(BaseModel):
    orderId: str
    status: str
    source: str


class StatusQuery(BaseModel):
    language: str


class Status(BaseModel):
    code: str
    label: str


def order_scope(context, arguments):
    return (
        context.tool_name == "queryOrder"
        and context.application_id == "order-demo"
        and arguments.get("orderId") == "DEMO-1"
    )


def create_server(*, simulate=False, name="mercury-orders-python", port=18088, **settings):
    public_key = os.environ.get("MERCURY_GATEWAY_PUBLIC_KEY")
    if not simulate and public_key:
        settings.setdefault("gateway_public_key", Path(public_key))
    server = MercuryMCP(
        name=name,
        port=port,
        data_access=order_scope,
        simulate_application="order-demo" if simulate else None,
        **settings,
    )

    @server.tool(description="Query a synthetic order by ID.")
    async def queryOrder(orderId: str) -> Order:
        return Order(orderId=orderId, status="SHIPPED", source=server.config.name)

    @server.tool(description="Describe the public shipped status in English or Chinese.", public=True)
    def describeStatus(query: StatusQuery) -> Status:
        return Status(code="SHIPPED", label="已发货" if query.language == "zh" else "Shipped")

    return server


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--name", default="mercury-orders-python")
    cli.add_argument("--port", type=int, default=18088)
    cli.add_argument("--host", default="127.0.0.1")
    cli.add_argument("--register-host")
    cli.add_argument("--server-addr", default="127.0.0.1:8848")
    cli.add_argument("--namespace", default="public")
    cli.add_argument("--no-nacos", action="store_true")
    cli.add_argument("--simulate", action="store_true")
    cli.add_argument("--stop-file", type=Path)
    args = vars(cli.parse_args())
    stop = args.pop("stop_file")
    create_server(nacos_enabled=not args.pop("no_nacos"), **args).run(stop_file=stop)


if __name__ == "__main__":
    main()
