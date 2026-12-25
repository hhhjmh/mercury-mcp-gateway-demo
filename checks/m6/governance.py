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

from access import permissions, isolated_history
from workflow import ok, publish, scope_and_revision, release, management, transient_grant

M5 = Path(__file__).resolve().parents[1] / "m5"
sys.path.insert(0, str(M5))
from live import ROOT, child, occupied, jar, fields  # noqa: E402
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
                        MERCURY_AUDIT_KEY_FILE=str(secret),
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

        def start_gateway(label, refresh_ms="100"):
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
                        MERCURY_POLICY_REFRESH_MS=refresh_ms,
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
        java_asset = next(row["asset"] for row in doc["assets"] if row["asset"]["serverId"] == JAVA)
        transient_grant(platform, java_asset)
        # Keep all fixture grants except the department path that could mask a missing user grant.
        for grant in doc["grants"]:
            if grant["asset"] == java_asset and grant["subjectType"] == "DEPARTMENT":
                grant.update(subjectType="USER", subjectId="buyer")
        r = ok(platform.put(POLICY + "/draft?expectedRevision=3", json=doc))["revision"]
        assert r == 4
        assert not management(platform, eventKind="RELEASE")

        def transfer(dept="customer"):
            return platform.put(
                API + "/servers/" + JAVA + "/owner", json={"department": dept, "owner": "next"}
            )

        def reject():
            return platform.post(
                API + "/tools/" + JAVA + "/queryOrder/review", json={"approved": False}
            )

        def loaded(version):
            status = ok(platform.get(API + "/gateway/status"))
            return (
                status["state"] == "EFFECTIVE"
                and status["effective"]
                and status["adminVersion"] == status["loadedVersion"] == version
            )

        name = JAVA + "_tools_queryOrder"
        async with session("order-user-token") as (initial_sdk, _, _):
            await wait_list(initial_sdk, set())
            assert publish(platform, platform, r) == 1
            eventually(lambda: loaded(1))
            assert not management(platform, eventKind="RELEASE", version=1, application="temporary")
            await wait_list(initial_sdk, TOOLS)
            initial_call = await initial_sdk.call_tool(name, ORDER)
            assert not initial_call.isError and initial_call.structuredContent["source"] == JAVA
            initial_trace = initial_call.meta["traceId"]
        assert transfer().status_code == 409
        assert reject().status_code == 409
        ok(transfer("research"))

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

        def executed(trace, version):
            rows = eventually(lambda: trace_events(trace))
            assert len(rows) == 3
            assert all(
                row["policy_version"] == version
                and row["server_id"] == JAVA
                and row["tool_name"] == "queryOrder"
                and row["application"] == "order-demo"
                and row["kind"] == "USER"
                for row in rows
            )
            final = next(row for row in rows if row["stage"] == "COMPLETED")
            assert final["executed"] is True and final["dispatched"] and final["outcome"] == "SUCCESS"
            assert final["downstream_id"] and final["trace_id"] == trace
            return final

        approved = executed(initial_trace, 1)
        addition = release(
            platform, 1, r, "GRANT_ADD", "order-demo", approved["subject_ref"], "platform", JAVA
        )
        assert addition["key_id"] == approved["key_id"]
        isolated_history(foreign, JAVA, approved["subject_ref"])
        assert (
            len(management(ro, eventKind="RELEASE", subjectRef=approved["subject_ref"], version=1)) == 1
        )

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
            assert subject == approved["subject_ref"]
            backend.close()
            offline = await call(sdk)
            start_admin("admin2")
            assert eventually(lambda: trace_events(offline))
        assert ok(platform.get(POLICY + "/current"))["version"] == 1
        assert {s["department"] for s in servers()} == {"research", "customer"}
        gateway.close()
        assert ok(platform.get(API + "/gateway/status"))["state"] == "GATEWAY_DOWN"
        gateway = start_gateway("gateway2")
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
            eventually(lambda: loaded(2))
            revision = ok(platform.get(POLICY + "/draft"))["revision"]
            assert revision == r + 3
            withdrawal = release(
                platform, 2, revision, "GRANT_REVOKE", "order-demo", subject, "research-REVIEWER", JAVA
            )
            assert (
                withdrawal["subject_ref"] == addition["subject_ref"]
                and withdrawal["key_id"] == addition["key_id"]
            )
            assert (
                len(management(platform, eventKind="DRAFT", operation="GRANT_REVOKE", revision=r + 1))
                == 1
            )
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
                and rejection[0]["stage"] == "DENIED"
                and rejection[0].get("executed") is None
                and rejection[0]["server_id"] == JAVA
                and rejection[0]["tool_name"] == "queryOrder"
                and rejection[0]["application"] == "order-demo"
                and rejection[0]["policy_version"] == withdrawal["policy_version"]
            )
        for op in ("APPROVED", "GRANT_REVOKE", "PUBLISHED"):
            assert ok(platform.post(API + "/audits/management", json={"operation": op}))["items"]
        assert ok(platform.post(API + "/audits/management", json={"outcome": "DENIED"}))["items"]
        assert release(platform, 1, r, "GRANT_ADD", "order-demo", subject, "platform", JAVA) == addition
        # Prepare a long interval after initial V2 confirmation, independently of client timing.
        gateway.close()
        gateway = start_gateway("gateway-slow", "120000")
        eventually(lambda: loaded(2))
        assert transfer().status_code == 409  # still listed and exposed
        patch["assets"][0].update(published=False, exposure=False)
        down = ok(ed.put(POLICY + "/tool", params={"expectedRevision": revision}, json=patch))
        assert transfer().status_code == 409
        assert publish(ed, rev, down["revision"]) == 3
        pending = ok(platform.get(API + "/gateway/status"))
        assert (
            pending["state"] == "WAITING"
            and pending["loadedVersion"] == 2
            and pending["adminVersion"] == 3
        )
        stale = transfer()
        assert stale.status_code == 409 and stale.json()["error"] == "REVOCATION_WAITING"
        assert reject().status_code == 409
        gateway.close()
        unavailable = transfer()
        assert (
            unavailable.status_code == 503 and unavailable.json()["error"] == "REVOCATION_GATEWAY_DOWN"
        )
        assert reject().status_code == 503
        ok(transfer("research"))
        start_gateway("gateway3")
        eventually(lambda: loaded(3))
        assert (
            len(management(platform, operation="HIDE", version=3, eventKind="RELEASE", server=JAVA))
            == 1
        )
        assert (
            len(management(platform, operation="DELIST", version=3, eventKind="RELEASE", server=JAVA))
            == 1
        )
        ok(reject())
        ok(transfer())
        assert all(t["review"] == "PENDING" for t in tools() if t["asset"]["serverId"] == JAVA)
        assert not any(
            g["asset"] == java_asset for g in ok(platform.get(POLICY + "/current"))["grants"]
        )
        assert not management(foreign, eventKind="RELEASE", server=JAVA, subjectRef=subject)
        assert (
            ok(foreign.post(API + "/audits/calls", json={"server": JAVA, "subjectRef": subject}))[
                "items"
            ]
            == []
        )
        assert ro.post(API + "/audits/calls", json={"server": JAVA}).status_code == 403
        assert not any(
            g["asset"] == java_asset for g in ok(foreign.get(POLICY + "/versions/1"))["grants"]
        )
        assert (
            rev.post(API + "/tools/" + JAVA + "/queryOrder/review", json={"approved": True}).status_code
            == 403
        )
        ok(foreign.post(API + "/tools/" + JAVA + "/queryOrder/review", json={"approved": True}))
        async with session("order-user-token") as (sdk, _, _):
            await wait_list(sdk, TOOLS - {name})
        # Change only a role grant and audit enabled/interval separately from user execution.
        update = ok(platform.get(POLICY + "/current"))
        role = next(
            g
            for g in update["grants"]
            if g["asset"]["serverId"] == PY
            and g["subjectType"] == "ROLE"
            and g["application"] == "order-demo"
        )
        for v, enabled in [(4, False), (5, True)]:
            role.update(enabled=enabled, validUntil="2099-01-01T00:00:00Z")
            prior = ok(platform.get(POLICY + "/draft"))["revision"]
            saved = ok(platform.put(POLICY + "/draft", params={"expectedRevision": prior}, json=update))
            assert publish(platform, platform, saved["revision"]) == v
            eventually(lambda: loaded(v))
            rows = management(
                platform,
                server=PY,
                subjectType="ROLE",
                application="order-demo",
                eventKind="RELEASE",
                version=v,
            )
            assert {row["operation"] for row in rows} == (
                {"GRANT_DISABLE", "GRANT_INTERVAL"} if v == 4 else {"GRANT_ENABLE"}
            )
            assert all(row["subject_ref"] and row["subject_ref"] != subject for row in rows)
        ok(transfer("research"))
        java.close()
        logs = [
            fields(line)
            for line in (work / "java.log").read_text(encoding="utf8", errors="replace").splitlines()
            if "mcp requestId=" in line
        ]
        for allowed in [initial_trace, first, offline, trace]:
            matches = [row for row in logs if row["traceId"] == allowed]
            assert (
                len(matches) == 1
                and matches[0]["dispatched"] == "true"
                and matches[0]["result"] == "OK"
            )
            confirmed = executed(allowed, 1)
            assert (
                matches[0]["requestId"] == confirmed["downstream_id"]
                and matches[0]["parentRequestId"] == confirmed["request_id"]
            )
        assert not any(row["traceId"] == evidence[0][0] for row in logs)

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
