"""Nacos 3.1 definitions are create-only. Instance ownership belongs to one SDK client."""

import asyncio
import json
import logging
import os
from contextlib import AsyncExitStack
from tempfile import TemporaryDirectory

import httpx
from mcp.types import Tool

from .config import ServerConfig

OUTPUT = "mercury.outputSchema"


class RegistrationConflict(ValueError):
    """Safe, local diagnostics. Never include remote data or exception text."""


def specification(tools: list[Tool]) -> dict:
    items = []
    meta = {}
    for tool in tools:
        items.append(tool.model_dump(include={"name", "description", "inputSchema"}, mode="json"))
        if tool.outputSchema is not None:
            meta[tool.name] = {"invokeContext": {OUTPUT: json.dumps(tool.outputSchema, sort_keys=True)}}
    return {"tools": items, "toolsMeta": meta}


def _definitions(spec):
    indexed = {}
    for item in spec["tools"]:
        name = item["name"]
        if name in indexed:
            raise RegistrationConflict("Duplicate Nacos tool definition")
        meta = (spec.get("toolsMeta") or {}).get(name) or {}
        output = (meta.get("invokeContext") or {}).get(OUTPUT)
        indexed[name] = (
            item.get("description"),
            item["inputSchema"],
            json.loads(output) if output is not None else None,
        )
    return json.dumps(indexed, sort_keys=True, allow_nan=False)


async def publish(client: httpx.AsyncClient, config: ServerConfig, tools: list[Tool]):
    url = f"http://{config.server_addr}/nacos/v3/admin/ai/mcp"
    params = {"namespaceId": config.namespace, "mcpName": config.name}
    ref = {"namespaceId": config.namespace, "groupName": config.group, "serviceName": config.service}
    spec = specification(tools)

    async def read():
        response = await client.get(url, params=params)
        if response.status_code == 404:
            return None
        payload = response.raise_for_status().json()
        if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
            raise RuntimeError("Invalid Nacos MCP definition response")
        return payload["data"]

    current = await read()
    if current is None:
        server = {
            "name": config.name,
            "protocol": "mcp-streamable",
            "frontProtocol": "mcp-streamable",
            "description": config.name,
            "versionDetail": {"version": config.version, "is_latest": True},
            "remoteServerConfig": {"exportPath": config.endpoint, "serviceRef": ref},
        }
        payload = dict(
            params,
            latest="true",
            serverSpecification=json.dumps(server),
            toolSpecification=json.dumps(spec),
            endpointSpecification=json.dumps({"type": "REF", "data": ref}),
        )
        # A concurrent replica may have won the create race. Never retry with an unconditional PUT.
        try:
            response = await client.post(url, data=payload)
            if response.status_code not in (400, 409):
                response.raise_for_status()
        except httpx.TimeoutException:
            pass
        # The Nacos name index can precede the detail record. Retry only missing
        # reads, never the write. A visible but conflicting definition fails below.
        current = await read()
        for delay in (0.1, 0.2, 0.4, 0.8, 1.0):
            if current is not None:
                break
            await asyncio.sleep(delay)
            current = await read()
        if not current:
            raise RuntimeError("Nacos MCP definition creation not confirmed")

    remote = current.get("remoteServerConfig") or {}
    existing = remote.get("serviceRef") or {}
    if (
        current.get("name") != config.name
        or current.get("namespaceId") != config.namespace
        or current.get("protocol") != "mcp-streamable"
        or current.get("frontProtocol") != "mcp-streamable"
        or remote.get("exportPath") != config.endpoint
        or (current.get("versionDetail") or {}).get("version") != config.version
        or any(existing.get(k) != v for k, v in ref.items())
    ):
        raise RegistrationConflict("Incompatible Nacos service reference or version")
    if _definitions(current["toolSpec"]) != _definitions(spec):
        raise RegistrationConflict(
            "Conflicting tool definitions: deploy a new version before registering"
        )


async def _shutdown(naming):
    # 3.0.4 awaits the synchronous updater.stop() and does not close the redo listener.
    proxy = naming.grpc_client_proxy
    try:
        if proxy.rpc_client is not None:
            await proxy.close_client()
    finally:
        naming.service_info_updater.stop()
        await proxy.redo_service.on_disconnect()
        # Wake its 30-second queue wait so close need not wait for the next retry interval.
        await proxy.redo_service.start_redo_task()
        await proxy.redo_service.close_client()


def _naming(config: ServerConfig, runtime: str):
    from v2.nacos import ClientConfigBuilder, NacosNamingService

    class NamingClient(NacosNamingService):
        def init_log(self, client_config, module):
            # The SDK default adds an unclosed file handler to a shared process logger per client.
            self.logger = logging.getLogger("mercury_mcp.naming")

    settings = (
        ClientConfigBuilder()
        .server_address(config.server_addr)
        .namespace_id(config.namespace)
        .cache_dir(runtime + os.sep)
        .log_dir(runtime)
        .log_level(logging.WARNING)
        .async_update_service(False)
        .load_cache_at_start(False)
        .build()
    )
    return NamingClient(settings)


async def _deregister(naming, instance):
    from v2.nacos import DeregisterInstanceParam

    if not await naming.deregister_instance(DeregisterInstanceParam(**instance)):
        raise RuntimeError("Nacos instance deregistration failed")


class Registration:
    def __init__(self, config: ServerConfig):
        self.config = config
        self._stack = None
        self._lock = asyncio.Lock()

    async def start(self, tools: list[Tool]):
        async with self._lock:
            cfg = self.config
            if self._stack is not None or not cfg.nacos_enabled:
                return
            async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
                await publish(client, cfg, tools)

            from v2.nacos import RegisterInstanceParam

            async with AsyncExitStack() as stack:
                runtime = stack.enter_context(TemporaryDirectory(prefix="mercury-mcp-"))
                naming = _naming(cfg, runtime)
                stack.push_async_callback(_shutdown, naming)
                # Keep a handle even if the SDK factory would raise during start().
                await naming.grpc_client_proxy.start()
                instance = dict(
                    ip=cfg.ip,
                    port=cfg.port,
                    service_name=cfg.service,
                    group_name=cfg.group,
                    ephemeral=True,
                )
                if not await naming.register_instance(RegisterInstanceParam(**instance)):
                    raise RuntimeError("Nacos instance registration failed")
                stack.push_async_callback(_deregister, naming, instance)
                self._stack = stack.pop_all()

    async def close(self):
        async with self._lock:
            if self._stack is not None:
                stack, self._stack = self._stack, None
                await stack.aclose()
