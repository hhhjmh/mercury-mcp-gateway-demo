"""Only the verifier creates trusted callers. InvocationContext is passed explicitly."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from mcp.shared.context import RequestContext

from .config import identifier


@dataclass(frozen=True, kw_only=True)
class TrustedCaller:
    service_id: str
    application_id: str
    user_id: str | None = None
    department_id: str | None = None
    roles: frozenset[str] = frozenset()
    parent_request_id: str | None = None
    policy_version: int = 0
    trace_id: str | None = None

    def __post_init__(self):
        identifier(self.service_id, "service_id")
        identifier(self.application_id, "application_id")
        if not isinstance(self.roles, (set, frozenset)):
            raise ValueError("Expected a set of roles")
        object.__setattr__(self, "roles", frozenset(self.roles))
        if self.user_id is None:
            if self.department_id is not None or self.roles:
                raise ValueError("An application-only identity cannot have a department or roles")
        else:
            identifier(self.user_id, "user_id")
            identifier(self.department_id, "department_id")
        for role in self.roles:
            identifier(role, "role")


@dataclass(frozen=True, kw_only=True)
class InvocationContext:
    request_id: str
    trace_id: str
    tool_name: str
    service_id: str | None = None
    application_id: str | None = None
    user_id: str | None = None
    department_id: str | None = None
    roles: frozenset[str] = frozenset()
    parent_request_id: str | None = None
    policy_version: int = 0


TrustedCallerVerifier = Callable[
    [RequestContext | None, str], TrustedCaller | None | Awaitable[TrustedCaller | None]
]
DataAccessPolicy = Callable[[InvocationContext, Mapping[str, Any]], bool | Awaitable[bool]]
