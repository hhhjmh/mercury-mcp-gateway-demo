"""Registration and lifecycle around the official MCP server and Streamable HTTP transport."""

import asyncio
import logging
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import uvicorn
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Route

from .config import ServerConfig, address, tool_name
from .context import DataAccessPolicy, InvocationContext, TrustedCaller, TrustedCallerVerifier
from .identity import gateway_verifier
from .registry import Registration, RegistrationConflict
from .tools import Binding, Dispatcher, ErrorCode, _failure

log = logging.getLogger("mercury_mcp")


@contextmanager
def _safe_sdk_logs():
    # Some SDK paths log arbitrary request or exception text, even at ERROR.
    # Scope these overrides to serving, including registration and shutdown.
    names = (
        "mcp.server.lowlevel.server",
        "mcp.server.streamable_http",
        "mcp.server.streamable_http_manager",
        "mcp.shared.session",
        "uvicorn.error",
        "naming",
        "mercury_mcp.naming",
        "httpx",
        "httpcore",
    )
    previous = {logging.getLogger(name): logging.getLogger(name).level for name in names}
    try:
        for logger in previous:
            logger.setLevel(logging.CRITICAL + 1)
        yield
    finally:
        for logger, level in previous.items():
            logger.setLevel(level)


class MercuryMCP:
    def __init__(
        self,
        name: str,
        port: int,
        *,
        gateway_public_key: Path | None = None,
        verifier: TrustedCallerVerifier | None = None,
        data_access: DataAccessPolicy | None = None,
        simulate_application: str | None = None,
        **settings,
    ):
        self.config = cfg = ServerConfig(name=name, port=port, **settings)
        if gateway_public_key is not None:
            if verifier is not None:
                raise ValueError("Select one verifier")
            verifier = gateway_verifier(cfg, gateway_public_key)
        if simulate_application is not None:
            if (
                verifier is not None
                or cfg.environment != "local"
                or cfg.nacos_enabled
                or not address(cfg.host, "host").is_loopback
            ):
                raise ValueError("Simulation requires local loopback, registration off and no verifier")
            caller = TrustedCaller(
                service_id=cfg.gateway_service_id, application_id=simulate_application
            )

            def verifier(request, tool):
                return caller

        self._dispatcher = Dispatcher(cfg, verifier, data_access)
        self._tools: dict[str, Binding] = {}
        self._serving = False
        self._sdk = Server(name=cfg.name, version=cfg.version)
        self._sdk.list_tools()(self.list_tools)
        self._sdk.call_tool(validate_input=False)(self.call_tool)

    def tool(self, *, name: str | None = None, description: str | None = None, public: bool = False):
        def register(fn):
            if self._serving:
                raise RuntimeError("Declare tools before starting the server")
            original = tool_name(self.config.name, fn.__name__ if name is None else name)
            if original in self._tools:
                raise ValueError(f"Duplicate tool: {original}")
            self._tools[original] = Binding.create(fn, original, description, public)
            return fn

        return register

    async def list_tools(self):
        return [binding.definition() for binding in self._tools.values()]

    async def call_tool(self, name: str, arguments: dict):
        binding = self._tools.get(name)
        if binding is None:
            rid = str(uuid4())
            return _failure(
                ErrorCode.INVALID_ARGUMENT,
                InvocationContext(request_id=rid, trace_id=rid, tool_name="unknown"),
            )
        try:
            request = self._sdk.request_context
        except LookupError:
            request = None
        return await self._dispatcher.invoke(binding, arguments, request)

    def _app(self):
        cfg = self.config
        if not address(cfg.host, "host").is_loopback:
            raise ValueError("The Demo requires loopback and a trusted local Gateway")
        origins = [f"{host}:{cfg.port}" for host in (cfg.host, "localhost")]
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=origins,
            allowed_origins=[f"http://{host}" for host in origins],
        )
        manager = StreamableHTTPSessionManager(
            app=self._sdk, stateless=True, security_settings=security
        )
        return Starlette(
            routes=[Route(cfg.endpoint, endpoint=StreamableHTTPASGIApp(manager))],
            lifespan=lambda app: manager.run(),
        )

    async def serve(self, *, stop_file: Path | None = None):
        with _safe_sdk_logs():
            await self._serve(stop_file)

    async def _serve(self, stop_file):
        if self._serving or not self._tools:
            raise RuntimeError("Server is already running or has no tools")
        self._serving = True
        try:
            cfg = self.config
            uv_config = uvicorn.Config(
                self._app(),
                host=cfg.host,
                port=cfg.port,
                log_config=None,
                access_log=False,
                timeout_graceful_shutdown=5,
            )
            http = _HttpServer(uv_config, cfg, await self.list_tools(), stop_file)
            try:
                await http.serve()
            except asyncio.CancelledError:
                if http.started:
                    await http.shutdown()
                raise
            if http.failure or not http.started:
                raise RuntimeError(http.failure or "HTTP startup failed")
        finally:
            self._serving = False

    def run(self, *, stop_file: Path | None = None):
        handler = None
        previous = log.level
        propagate = log.propagate
        if not log.isEnabledFor(logging.INFO):
            log.setLevel(logging.INFO)
        if not log.hasHandlers():
            handler = logging.StreamHandler()
            log.addHandler(handler)
            # SDKs may configure the root logger after registration. Keep a single sink.
            log.propagate = False
        try:
            asyncio.run(self.serve(stop_file=stop_file))
        finally:
            log.setLevel(previous)
            if handler is not None:
                log.removeHandler(handler)
                log.propagate = propagate
                handler.close()


class _HttpServer(uvicorn.Server):
    """Uvicorn enters main_loop only after bind. Let Uvicorn shut down ASGI even if registration fails."""

    def __init__(self, uv_config, settings, tools, stop_file):
        super().__init__(uv_config)
        self.settings = settings
        self.tools = tools
        self.stop_file = stop_file
        self.failure = None

    async def on_tick(self, counter):
        if self.stop_file is not None and self.stop_file.exists():
            return True
        return await super().on_tick(counter)

    async def main_loop(self):
        cfg = self.settings
        registration = Registration(cfg)
        try:
            await asyncio.wait_for(registration.start(self.tools), timeout=35)
            log.info(
                "%s %s port=%d", "registered" if cfg.nacos_enabled else "listening", cfg.name, cfg.port
            )
            await super().main_loop()
        except RegistrationConflict as exc:
            self.failure = str(exc)
        except Exception as exc:
            self.failure = f"Server or registration failed ({type(exc).__name__})"
        finally:
            try:
                await registration.close()
            except Exception as exc:
                self.failure = f"Instance cleanup failed ({type(exc).__name__})"
