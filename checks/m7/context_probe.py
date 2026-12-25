"""C-T06 test tool. Uses the installed Starter with its standard verifier."""

import hashlib
import json
import os
import sys
from pathlib import Path

import jwt
from mercury_mcp import InvocationContext, MercuryMCP, ServerConfig
from mercury_mcp.identity import gateway_verifier


def observe(layer, fields):
    row = {}
    for k, v in fields.items():
        if k == "roles":
            v = ",".join(sorted(v))
        row[k] = v if type(v) is int else hashlib.sha256(v.encode()).hexdigest()[:16]
    print("OBS", layer, json.dumps(row), flush=True)


config = ServerConfig(name="c-python", port=18090)
key = Path(os.environ["MERCURY_GATEWAY_PUBLIC_KEY"])
verify = gateway_verifier(config, key)


def verified(request, name):
    caller = verify(request, name)
    if caller:
        token = request.meta.model_extra["mercury/identity"]
        claims = jwt.decode(
            token,
            key.read_bytes(),
            algorithms=["RS256"],
            audience=config.name,
            issuer=config.gateway_service_id,
        )
        observe("claims", claims)
        assert (caller.user_id, caller.department_id, caller.roles) == (
            claims.get("userId"),
            claims.get("departmentId"),
            frozenset(claims.get("roles", [])),
        )
    return caller


server = MercuryMCP(
    config.name,
    config.port,
    verifier=verified,
    data_access=lambda c, a: c.application_id in ("order-demo", "mercury-demo", "other-demo"),
)


@server.tool(name="observe", description="Confirm a synthetic call")
async def observeContext(ctx: InvocationContext) -> str:
    fields = dict(
        iss=ctx.service_id,
        applicationId=ctx.application_id,
        toolName=ctx.tool_name,
        roles=ctx.roles,
        traceId=ctx.trace_id,
        requestId=ctx.request_id,
        parentRequestId=ctx.parent_request_id,
        policyVersion=ctx.policy_version,
    )
    if ctx.user_id is not None:
        fields.update(userId=ctx.user_id, departmentId=ctx.department_id)
    else:
        assert ctx.department_id is None
    observe("context", fields)
    return "confirmed"


def register(index):
    @server.tool(name="page" + str(index), description="Synthetic directory entry")
    def page(value: str) -> str:
        return value


for index in range(128):
    register(index)
server.run(stop_file=Path(sys.argv[-1]))
