"""FastMCP builds signatures and schemas. Mercury validates the wire types before calling Python."""

import asyncio
import inspect
import json
import logging
import re
import time
from dataclasses import dataclass
from enum import Enum
from uuid import uuid4

from httpx import TimeoutException
from jsonschema import Draft202012Validator
from mcp import types
from mcp.server.fastmcp.tools import Tool
from pydantic import ValidationError

from .config import ServerConfig
from .context import DataAccessPolicy, InvocationContext, TrustedCaller, TrustedCallerVerifier

log = logging.getLogger("mercury_mcp")


class ErrorCode(str, Enum):
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    ACCESS_DENIED = "ACCESS_DENIED"
    BUSINESS_ERROR = "BUSINESS_ERROR"
    DOWNSTREAM_ERROR = "DOWNSTREAM_ERROR"
    TIMEOUT = "TIMEOUT"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ToolFailure(Exception):
    """Explicit business errors. Input and permission errors are owned by the corresponding phase."""

    def __init__(self, code: ErrorCode = ErrorCode.BUSINESS_ERROR):
        code = ErrorCode(code)
        if code not in (ErrorCode.BUSINESS_ERROR, ErrorCode.DOWNSTREAM_ERROR, ErrorCode.TIMEOUT):
            raise ValueError("Unsupported business error category")
        self.code = code
        super().__init__(code.value)


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _metadata(ctx, executed=None):
    meta = {"requestId": ctx.request_id, "traceId": ctx.trace_id}
    if ctx.parent_request_id:
        meta["parentRequestId"] = ctx.parent_request_id
        if executed is not None:
            meta["mercury/executed"] = executed
    return meta


def _failure(code, ctx, executed=False):
    meta = _metadata(ctx)
    text = _json({"code": code.value, **meta})
    return types.CallToolResult(
        isError=True,
        content=[types.TextContent(type="text", text=text)],
        _meta=_metadata(ctx, executed),
    )


async def _resolve(value):
    return await value if inspect.isawaitable(value) else value


@dataclass(frozen=True)
class Binding:
    tool: Tool
    public: bool
    input_validator: Draft202012Validator
    output_validator: Draft202012Validator | None

    @classmethod
    def create(cls, fn, name, description, public):
        if type(public) is not bool:
            raise ValueError("public must be bool")
        signature = inspect.signature(fn, eval_str=True)
        if signature.return_annotation is inspect.Signature.empty:
            raise ValueError("Tool return type annotation is required")
        context_arg = None
        for param in signature.parameters.values():
            if param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
                raise ValueError("Tools require named parameters")
            if param.annotation is param.empty:
                raise ValueError("Tool parameters require type annotations")
            if param.annotation is InvocationContext:
                if context_arg is not None:
                    raise ValueError("Only one InvocationContext parameter is supported")
                context_arg = param.name
        tool = Tool.from_function(
            fn,
            name=name,
            description=description,
            context_kwarg=context_arg,
            structured_output=signature.return_annotation is not str,
        )
        if tool.context_kwarg != context_arg:
            raise ValueError("Use InvocationContext for trusted context")
        tool.parameters["additionalProperties"] = False
        Draft202012Validator.check_schema(tool.parameters)
        output = tool.output_schema
        if output is not None:
            Draft202012Validator.check_schema(output)
        return cls(
            tool,
            public,
            Draft202012Validator(tool.parameters),
            Draft202012Validator(output) if output is not None else None,
        )

    def definition(self):
        return types.Tool(
            name=self.tool.name,
            description=self.tool.description,
            inputSchema=self.tool.parameters,
            outputSchema=self.tool.output_schema,
        )

    def result(self, raw, ctx):
        data = None
        if self.output_validator is None:
            if not isinstance(raw, str):
                raise ValueError("Invalid text output")
            text = raw
        else:
            metadata = self.tool.fn_metadata
            value = {"result": raw} if metadata.wrap_output else raw
            model = metadata.output_model.model_validate(value, strict=True, extra="forbid")
            data = model.model_dump(mode="json", by_alias=True, warnings="error")
            self.output_validator.validate(data)
            text = _json(data)
        return types.CallToolResult(
            isError=False,
            structuredContent=data,
            content=[types.TextContent(type="text", text=text)],
            _meta=_metadata(ctx, True),
        )


@dataclass(frozen=True)
class Dispatcher:
    config: ServerConfig
    verifier: TrustedCallerVerifier | None
    policy: DataAccessPolicy | None

    async def _authenticate(self, request, name, request_id):
        if self.verifier is None:
            return None
        caller = await _resolve(self.verifier(request, name))
        if not isinstance(caller, TrustedCaller) or caller.service_id != self.config.gateway_service_id:
            return None
        trace = caller.trace_id
        if not isinstance(trace, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", trace):
            trace = request_id
        return InvocationContext(
            request_id=request_id,
            trace_id=trace,
            tool_name=name,
            service_id=caller.service_id,
            application_id=caller.application_id,
            user_id=caller.user_id,
            department_id=caller.department_id,
            roles=caller.roles,
            parent_request_id=caller.parent_request_id,
            policy_version=caller.policy_version,
        )

    async def invoke(self, binding: Binding, arguments: dict, request):
        started = time.monotonic_ns()
        tool = binding.tool
        rid = str(uuid4())
        ctx = InvocationContext(request_id=rid, trace_id=rid, tool_name=tool.name)
        phase = "authenticate"
        executed = False
        outcome = ErrorCode.INTERNAL_ERROR.value
        try:
            if not binding.public:
                trusted = await self._authenticate(request, tool.name, rid)
                if trusted is None:
                    outcome = ErrorCode.UNAUTHENTICATED.value
                    return _failure(ErrorCode.UNAUTHENTICATED, ctx)
                ctx = trusted
            elif (
                request is not None
                and request.meta
                and "mercury/identity" in (request.meta.model_extra or {})
            ):
                trusted = await self._authenticate(request, tool.name, rid)
                if trusted:
                    ctx = InvocationContext(
                        request_id=rid,
                        tool_name=tool.name,
                        trace_id=trusted.trace_id,
                        parent_request_id=trusted.parent_request_id,
                        policy_version=trusted.policy_version,
                    )

            phase = "input"
            if not binding.input_validator.is_valid(arguments):
                outcome = ErrorCode.INVALID_ARGUMENT.value
                return _failure(ErrorCode.INVALID_ARGUMENT, ctx)
            parsed = tool.fn_metadata.arg_model.model_validate(arguments, strict=True, extra="forbid")
            kwargs = parsed.model_dump_one_level()

            phase = "authorize"
            if not binding.public:
                # Give the policy an independent JSON view, never the mutable business arguments.
                data = parsed.model_dump(mode="json", by_alias=True, warnings="error")
                if self.policy is None or await _resolve(self.policy(ctx, data)) is not True:
                    outcome = ErrorCode.ACCESS_DENIED.value
                    return _failure(ErrorCode.ACCESS_DENIED, ctx)

            phase = "business"
            if tool.context_kwarg:
                kwargs[tool.context_kwarg] = ctx
            executed = True
            if tool.is_async:
                raw = await tool.fn(**kwargs)
            else:
                raw = await asyncio.to_thread(tool.fn, **kwargs)

            phase = "output"
            result = binding.result(raw, ctx)
            outcome = "OK"
            return result
        except asyncio.CancelledError:
            outcome = "CANCELLED"
            raise
        except Exception as exc:
            code = ErrorCode.INTERNAL_ERROR
            if phase == "authenticate":
                code = ErrorCode.UNAUTHENTICATED
            elif phase == "input" and isinstance(exc, (ValidationError, ValueError, TypeError)):
                code = ErrorCode.INVALID_ARGUMENT
            elif phase == "business":
                if isinstance(exc, ToolFailure):
                    code = exc.code
                elif isinstance(exc, (asyncio.TimeoutError, TimeoutError, TimeoutException)):
                    code = ErrorCode.TIMEOUT
            outcome = code.value
            return _failure(code, ctx, executed)
        finally:
            log.info(
                "mcp requestId=%s traceId=%s server=%s tool=%s serviceId=%s application=%s parentRequestId=%s policyVersion=%s "
                "phase=%s dispatched=%s result=%s elapsedUs=%d",
                rid,
                ctx.trace_id,
                self.config.name,
                tool.name,
                ctx.service_id,
                ctx.application_id,
                ctx.parent_request_id,
                ctx.policy_version,
                phase,
                executed,
                outcome,
                (time.monotonic_ns() - started) // 1000,
            )
