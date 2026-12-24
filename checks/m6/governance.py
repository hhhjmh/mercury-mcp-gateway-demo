"""M7 only. Real local services on an empty dedicated Nacos, synthetic data only."""

import asyncio
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import httpx

from access import permissions
from workflow import ok, publish, scope_and_revision

M5 = Path(__file__).resolve().parents[1] / "m5"
sys.path.insert(0, str(M5))
from live import ROOT, child, occupied, jar  # noqa: E402
from identity_matrix import CANARY, ORDER, TOOLS, denied, session, wait_list  # noqa: E402

API = "/api/admin"
POLICY = API + "/policy"
JAVA = "mercury-orders"
PY = JAVA + "-python"


def eventually(read):
    for _ in range(90):
        if result := read():
            return result
        time.sleep(0.25)
    raise AssertionError("state did not converge")


async def run():
    assert __debug__ and os.getenv("MERCURY_M6_LIVE") == "isolated"
    assert occupied(8848) and occupied(9848)
    assert all(not occupied(p) for p in (18086, 18088, 19090, 19000, 8080))
    with httpx.Client(trust_env=False) as client:
        result = ok(
            client.get(
                "http://127.0.0.1:8848/nacos/v3/admin/ai/mcp/list",
                params={"namespaceId": "public", "pageNo": 1, "pageSize": 100},
            )
        )
        assert result["code"] == 0 and result["data"]["pageItems"] == []
    work = Path(tempfile.mkdtemp(dir=ROOT / ".demo-runtime", prefix="m6-"))
    print("Synthetic evidence", work)
    admin, pull, catalog, internal, editor, reviewer, reader, other = [
        secrets.token_urlsafe(32) for _ in range(8)
    ]
    audit = base64.b64encode(os.urandom(32)).decode()
    with tempfile.TemporaryDirectory() as vault, ExitStack() as stack:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem, pub, secret = [Path(vault) / name for name in ("private", "public", "audit")]
        secret.write_text(audit, encoding="ascii")
        pem.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        pub.write_bytes(
            key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )

        def manager(value):
            return stack.enter_context(
                httpx.Client(
                    base_url="http://127.0.0.1:19090",
                    trust_env=False,
                    timeout=20,
                    headers={"Authorization": "Bearer " + value},
                )
            )

        platform, ed, rev, ro, foreign = map(manager, [admin, editor, reviewer, reader, other])

        def start_admin(label):
            sub = stack.enter_context(ExitStack())
            sub.enter_context(
                child(
                    work,
                    label,
                    19090,
                    jar("admin-server"),
                    dict(
                        MERCURY_ADMIN_TOKEN=admin,
                        MERCURY_ADMIN_PULL_KEY=pull,
                        MERCURY_CATALOG_KEY=catalog,
                        MERCURY_RESEARCH_EDITOR_TOKEN=editor,
                        MERCURY_RESEARCH_REVIEWER_TOKEN=reviewer,
                        MERCURY_RESEARCH_READER_TOKEN=reader,
                        MERCURY_CUSTOMER_REVIEWER_TOKEN=other,
                        MERCURY_ADMIN_DB_URL="jdbc:h2:file:./admin;DB_CLOSE_ON_EXIT=FALSE;WRITE_DELAY=0",
                    ),
                )
            )
            return sub

        def start_gateway(label):
            sub = stack.enter_context(ExitStack())
            sub.enter_context(
                child(
                    work,
                    label,
                    19000,
                    jar("mcp-gateway"),
                    dict(
                        MERCURY_ADMIN_PULL_KEY=pull,
                        MERCURY_CATALOG_KEY=catalog,
                        MERCURY_INTERNAL_KEY=internal,
                        MERCURY_GATEWAY_PRIVATE_KEY=str(pem),
                        MERCURY_AUDIT_KEY_FILE=str(secret),
                        MERCURY_MCP_PERMISSION_MODE="ADMIN",
                        MERCURY_POLICY_MAX_STALE_MS="60000",
                    ),
                )
            )
            return sub

        server_env = dict(MERCURY_GATEWAY_PUBLIC_KEY=str(pub))
        java = stack.enter_context(ExitStack())
        java.enter_context(child(work, "java", 18086, jar("examples/order-mcp-server"), server_env))
        stack.enter_context(
            child(
                work,
                "python",
                18088,
                [sys.executable, "-I", "-m", "order_server", "--stop-file"],
                server_env,
            )
        )
        stack.enter_context(
            child(work, "entrance", 8080, jar("entrance-gateway"), dict(MERCURY_INTERNAL_KEY=internal))
        )
        backend = start_admin("admin1")
        gateway = start_gateway("gateway1")
        permissions(platform, ed, ro, manager(pull), manager("admin-token"))
        assert manager(admin).get("http://127.0.0.1:19000/admin/mcp/tools").status_code == 401
        assert manager("admin-token").get("http://127.0.0.1:8080/admin/mcp/tools").status_code != 200

        def servers():
            return ok(platform.get(API + "/servers"))

        def tools():
            return ok(platform.get(API + "/tools"))

        def sync():
            ok(platform.post(API + "/sync"))
            return {s["name"] for s in servers()} == {JAVA, PY}

        eventually(sync)
        initial = tools()
        assert (
            sync()
            and len(servers()) == 2
            and len(initial) == len(tools()) == len({t["gatewayToolName"] for t in initial})
        )
        assert all(t["review"] == "PENDING" for t in initial)
        assert ok(platform.get(POLICY + "/draft"))["config"]["assets"] == []
        for name, dept in [(JAVA, "research"), (PY, "customer")]:
            ok(
                platform.put(
                    API + "/servers/" + name + "/owner", json={"department": dept, "owner": "fixture"}
                )
            )
        assert [s["name"] for s in ok(ro.get(API + "/servers"))] == [JAVA]
        doc = json.loads((M5 / "orders.yml").read_text("utf8"))
        path = POLICY + "/draft?expectedRevision=0"
        assert platform.put(path, json=doc).status_code == 422
        for name in (JAVA, PY):
            ok(platform.post(API + "/tools/" + name + "/queryOrder/review", json={"approved": True}))
        r = ok(platform.put(path, json=doc))["revision"]
        assert publish(platform, platform, r) == 1

        def effective():
            return ok(platform.get(API + "/gateway/status"))["state"] == "EFFECTIVE"

        eventually(effective)

        def events(**query):
            return ok(platform.post(API + "/audits/calls", json=query))["items"]

        def trace_events(trace):
            rows = events(traceId=trace)
            assert len({row["request_id"] for row in rows}) <= 1
            return (
                rows
                if {row["stage"] for row in rows} == {"ADMITTED", "DISPATCHED", "COMPLETED"}
                else None
            )

        name = JAVA + "_tools_queryOrder"

        async def call(sdk):
            result = await sdk.call_tool(name, ORDER)
            assert not result.isError
            return result.meta["traceId"]

        async with session("order-user-token") as (sdk, _, _):
            await wait_list(sdk, TOOLS)
            first = await call(sdk)
            rows = eventually(lambda: trace_events(first))
            subject = rows[0]["subject_ref"]
            assert subject and any(
                row["outcome"] == "SUCCESS" and row["executed"] is True
                for row in rows
                if row["stage"] == "COMPLETED"
            )
            backend.close()
            offline = await call(sdk)
            start_admin("admin2")
            assert eventually(lambda: trace_events(offline))
        assert ok(platform.get(POLICY + "/current"))["version"] == 1
        assert {s["department"] for s in servers()} == {"research", "customer"}
        gateway.close()
        assert ok(platform.get(API + "/gateway/status"))["state"] == "GATEWAY_DOWN"
        start_gateway("gateway2")
        eventually(effective)
        assert eventually(lambda: trace_events(first))
        async with session("order-user-token") as (sdk, _, traces):
            await wait_list(sdk, TOOLS)
            trace = await call(sdk)
            assert all(row["subject_ref"] == subject for row in eventually(lambda: trace_events(trace)))
            patch = {
                **doc,
                "assets": [a for a in doc["assets"] if a["asset"]["serverId"] == JAVA],
                "grants": [],
            }
            assert scope_and_revision(platform, ed, rev, foreign, patch) == 2
            await wait_list(sdk, TOOLS - {name})
            evidence = []
            await denied(sdk, name, traces, -32001, evidence)
            rejection = eventually(
                lambda: events(traceId=evidence[0][0], subjectRef=subject, version=2)
            )
            assert (
                len(rejection) == 1
                and rejection[0]["outcome"] == "NOT_AUTHORIZED"
                and not rejection[0]["dispatched"]
            )
        for op in ("APPROVED", "GRANT_REVOKE", "PUBLISHED"):
            assert ok(platform.post(API + "/audits/management", json={"operation": op}))["items"]
        assert ok(platform.post(API + "/audits/management", json={"outcome": "DENIED"}))["items"]
        java.close()
        eventually(
            lambda: not any(
                t.get("gateway", {}).get("routable") for t in tools() if t["asset"]["serverId"] == JAVA
            )
        )
        ok(platform.post(API + "/sync"))
        assert any(s["name"] == JAVA and s["department"] == "research" for s in servers())
    for path in [*work.rglob("*.log"), *work.rglob("*.mv.db")]:
        data = path.read_bytes()
        for marker in [
            admin,
            pull,
            catalog,
            internal,
            editor,
            reviewer,
            reader,
            other,
            audit,
            CANARY,
            "order-user-token",
            "DEMO-1",
            "BEGIN PRIVATE KEY",
            "Bearer ",
            '"status":"SHIPPED"',
        ]:
            assert marker.encode() not in data, path


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use normal Python with assertions enabled")
    asyncio.run(run())
