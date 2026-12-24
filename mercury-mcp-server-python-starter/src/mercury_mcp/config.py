"""Explicit, immutable deployment settings. No implicit dotenv or process environment changes."""

import ipaddress
import re
from dataclasses import dataclass


def identifier(value: str, field: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", value):
        raise ValueError(f"Invalid {field}")


def tool_name(server: str, name: str) -> str:
    identifier(name, "tool name")
    full = server + "_tools_" + name
    if full.find("_tools_") != len(server) or full.rfind("_tools_") != len(server):
        raise ValueError("Ambiguous Gateway tool name")
    return name


def address(value: str, field: str) -> ipaddress.IPv4Address:
    try:
        if not isinstance(value, str):
            raise ValueError
        ip = ipaddress.IPv4Address(value)
        if ip.is_multicast or ip.is_reserved:
            raise ValueError
        return ip
    except ValueError:
        raise ValueError(f"Invalid {field}, expected IPv4") from None


@dataclass(frozen=True, kw_only=True)
class ServerConfig:
    name: str
    port: int
    host: str = "127.0.0.1"
    register_host: str | None = None
    environment: str = "local"
    version: str = "1.0.0"
    endpoint: str = "/mcp"
    nacos_enabled: bool = True
    server_addr: str = "127.0.0.1:8848"
    namespace: str = "public"
    group: str = "DEFAULT_GROUP"
    gateway_service_id: str = "mercury-gateway"

    def __post_init__(self):
        for key in ("name", "environment", "version", "namespace", "group", "gateway_service_id"):
            identifier(getattr(self, key), key)
        if "_tools_" in self.name or self.name.endswith("_tools"):
            raise ValueError("Ambiguous Gateway service name")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Invalid server port")
        if type(self.nacos_enabled) is not bool:
            raise ValueError("nacos_enabled must be bool")
        if not isinstance(self.endpoint, str) or not re.fullmatch(r"(/[a-zA-Z0-9_-]+)+", self.endpoint):
            raise ValueError("Invalid MCP endpoint")
        address(self.host, "host")
        if self.nacos_enabled:
            if address(self.ip, "register_host").is_unspecified:
                raise ValueError("Set register_host when listening on 0.0.0.0")
            if not isinstance(self.server_addr, str):
                raise ValueError("Missing Nacos server_addr")
            match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9.-]*):([0-9]{1,5})", self.server_addr)
            if not match or not 1 <= int(match[2]) <= 64535:
                raise ValueError(
                    "Invalid Nacos server_addr, expected host:port with gRPC port available"
                )

    @property
    def ip(self) -> str:
        return self.host if self.register_host is None else self.register_host

    @property
    def service(self) -> str:
        return f"{self.name}::{self.version}"
