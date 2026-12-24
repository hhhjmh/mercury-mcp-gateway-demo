"""Nacos 3.1.0 元数据适配。业务调用全部走官方 MCP，不在这里转发。"""
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from v2.nacos import (ClientConfigBuilder, DeregisterInstanceParam, NacosNamingService,
                      RegisterInstanceParam)

NAME = "mercury-python-demo"
ADDRESS = "127.0.0.1:8848"
API = f"http://{ADDRESS}/nacos/v3/admin/ai/mcp"
GROUP = "DEFAULT_GROUP"
SERVICE = f"{NAME}::1.0.0"


def specification(tools, previous):
    """从 FastMCP 实际定义生成 Schema，保留已有工具上下架和时间戳。"""
    meta = {}
    items = []
    for tool in tools:
        items.append(tool.model_dump(include={"name", "description", "inputSchema"}, mode="json"))
        entry = dict((previous.get("toolsMeta") or {}).get(tool.name) or {"enabled": True})
        context = dict(entry.get("invokeContext") or {})
        if tool.outputSchema:
            context["mercury.outputSchema"] = json.dumps(tool.outputSchema, sort_keys=True)
        else:
            context.pop("mercury.outputSchema", None)
        entry["invokeContext"] = context
        meta[tool.name] = entry
    return {"tools": items, "toolsMeta": meta}


async def publish(client, tools, namespace):
    params = {"namespaceId": namespace, "mcpName": NAME}
    response = await client.get(API, params=params)
    if response.status_code == 404:
        old = {}
    else:
        old = response.raise_for_status().json()["data"]
    ref = {"namespaceId": namespace, "groupName": GROUP, "serviceName": SERVICE}
    if old:
        current = old["remoteServerConfig"]["serviceRef"]
        if any(current.get(key) != value for key, value in ref.items()):
            raise ValueError("Incompatible Nacos service reference")
    server = {
        "name": NAME, "protocol": "mcp-streamable", "frontProtocol": "mcp-streamable",
        "description": "Synthetic Python MCP demo", "enabled": old.get("enabled", True),
        "versionDetail": {"version": "1.0.0", "is_latest": True},
        "remoteServerConfig": {"exportPath": "/mcp", "serviceRef": ref},
    }
    if old:
        server["id"] = old["id"]
    previous = old.get("toolSpec") or {}
    spec = specification(tools, previous)
    if old and all(previous.get(k) == v for k, v in spec.items()):
        return
    payload = dict(params, latest="true", serverSpecification=json.dumps(server),
                   toolSpecification=json.dumps(spec),
                   endpointSpecification=json.dumps({"type": "REF", "data": ref}))
    response = await client.request("PUT" if old else "POST", API, data=payload)
    if response.raise_for_status().json()["code"] != 0:
        raise RuntimeError("Nacos MCP metadata publication failed")


@asynccontextmanager
async def register(tools, port, namespace):
    async with httpx.AsyncClient(trust_env=False) as client:
        await publish(client, tools, namespace)
    runtime = Path(__file__).resolve().parents[2] / ".demo-runtime" / f"python-{port}"
    runtime.mkdir(exist_ok=True, parents=True)
    config = (ClientConfigBuilder().server_address(ADDRESS).namespace_id(namespace)
              .log_dir(str(runtime)).cache_dir(str(runtime)).build())
    # 本地 gRPC 不经系统代理。
    os.environ["no_grpc_proxy"] = "127.0.0.1,localhost"
    naming = await NacosNamingService.create_naming_service(config)
    instance = dict(ip="127.0.0.1", port=port, service_name=SERVICE,
                    group_name=GROUP, ephemeral=True)
    try:
        if not await naming.register_instance(RegisterInstanceParam(**instance)):
            raise RuntimeError("Instance registration failed")
        try:
            yield
        finally:
            await naming.deregister_instance(DeregisterInstanceParam(**instance))
    finally:
        # 3.0.4 的 shutdown() 对同步的 stop() 执行 await，按该版实际签名关闭。
        await naming.grpc_client_proxy.close_client()
        naming.service_info_updater.stop()
