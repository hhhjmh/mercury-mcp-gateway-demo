"""D fixtures: separate manager secrets, live routing and controlled source interruptions."""

import asyncio
from contextlib import asynccontextmanager
import secrets
import time
from fnmatch import fnmatchcase

from aiohttp import web
from cases import PAIR, Q, definition, full, start, state, technical
from faults import gate, member
from host import A, G, J, N, P, jar, until
from joint import (
    USER,
    ROLE,
    DEPT,
    APPR,
    NO,
    OFF,
    OK,
    client,
    check,
    change,
    doc,
    ref,
    status,
)


@asynccontextmanager
async def bridge(lab):
    # Guard also routes the local browser here to delay real responses.
    async def forward(req):
        policy = req.path == "/internal/permissions/current"
        if req.path.endswith("permission-status") and getattr(lab, "slow", None):
            received, release = lab.slow
            lab.slow = None
            received.set()
            await asyncio.wait_for(release.wait(), 3)
        if policy and lab.hold and req.headers.get("If-None-Match") == lab.hold:
            return web.Response(status=304, headers={"ETag": lab.hold})
        if policy and lab.pause:
            return web.Response(status=503)
        if (
            not policy
            and req.path.endswith("permission-status")
            and lab.fault == "down"
        ):
            return web.Response(status=503)
        ui = lab.name in ("guard","ux") and req.path.startswith("/api/admin/")
        h = lab.delay if ui else None
        if h and fnmatchcase(req.path_qs, h.path):
            h.calls += 1
            if h.calls == 1:
                h.start = time.monotonic()
            else:
                h = None
        else:
            h = None
        port = 19090 if policy or ui else 19000
        headers = {
            k: v
            for k, v in req.headers.items()
            if k.lower()
            in (
                "authorization",
                "if-none-match",
                "x-mercury-catalog-key",
                "content-type",
            )
        }
        try:
            r = await lab.http.request(
                req.method,
                f"http://127.0.0.1:{port}" + req.path_qs,
                headers=headers,
                content=await req.read(),
            )
        except Exception:
            return web.Response(status=503)
        if (
            not policy
            and req.path.endswith("permission-status")
            and lab.fault
            and r.status_code == 200
        ):
            return web.json_response({**r.json(), **lab.fault})
        if h:
            h.code = r.status_code
            h.received.set()
            try:
                await asyncio.wait_for(h.release.wait(), 35)
            finally:
                h.done.set()
        return web.Response(
            status=r.status_code,
            body=r.content,
            headers={
                k: v
                for k, v in r.headers.items()
                if k.lower() in ("etag", "content-type")
            },
        )

    lab.delay = None
    lab.hold = None
    lab.pause = False
    lab.fault = None
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", forward)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 18105).start()
        yield
    finally:
        await runner.cleanup()


async def admin(lab):
    lab.spawn(
        "admin",
        19090,
        ["-jar", jar("admin-server")],
        [
            "MERCURY_ADMIN_TOKEN",
            "MERCURY_ADMIN_PULL_KEY",
            "MERCURY_CATALOG_KEY",
            "MERCURY_AUDIT_KEY_FILE",
            *lab.staff.values(),
        ],
        dict(MERCURY_ADMIN_GATEWAY_URL="http://127.0.0.1:18105"),
    )
    await lab.ready("admin")


async def gateway(lab, mode="ADMIN"):
    lab.mode = mode
    lab.spawn(
        "gateway",
        19000,
        ["-jar", jar("mcp-gateway"), "--mercury.mcp.catalog.refresh-ms=1000"],
        [
            "MERCURY_ADMIN_PULL_KEY",
            "MERCURY_INTERNAL_KEY",
            "MERCURY_CATALOG_KEY",
            "MERCURY_AUDIT_KEY_FILE",
            "MERCURY_GATEWAY_PRIVATE_KEY",
        ],
        dict(
            MERCURY_MCP_PERMISSION_MODE=mode,
            MERCURY_ADMIN_URL="http://127.0.0.1:18105",
            MERCURY_PERMISSIONS_FILE=str(lab.dir / "policy.yml"),
            MERCURY_POLICY_MAX_STALE_MS="16000",
            MERCURY_POLICY_REFRESH_MS="200",
        ),
    )
    await lab.ready("gateway")
    await lab.catalog()


def choose(lab, s):
    lab.server = s
    lab.tool = full(s)


async def effective(lab, v):
    async def ready():
        r = await lab.admin("/gateway/status")
        if r["state"] == "EFFECTIVE" and r["adminVersion"] == r["loadedVersion"] == v:
            return r

    r = await until(ready, 45, "effective " + str(v))
    s = await status(lab)
    resp = await lab.http.get(
        "http://127.0.0.1:19090/internal/permissions/current",
        headers={"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_PULL_KEY"]},
    )
    assert (
        r["mode"] == "ADMIN"
        and r["environment"] == r["targetEnvironment"] == "local"
        and r["namespace"] == r["targetNamespace"] == "public"
    )
    assert r["effective"] and r["confirmedAt"] and r["syncResult"] == "IN_SYNC"
    assert (
        resp.json()["version"] == v == s["loadedVersion"]
        and s["validator"] == resp.headers["etag"]
    )
    assert r["adminPublishedAt"] == s["publishedAt"]
    lab.version = v
    lab.event("effective", digestRef=ref(s["validator"]), **r)


async def call(lab, cl, case, expect=OK, args=None):
    await check(lab, cl, case, expect, args)
    # Independently fetch the persisted terminal event, never infer it from list visibility.
    event = next(
        x for x in reversed(lab.history) if x["event"] == "call" and x["caseId"] == case
    )

    async def stored():
        data = await lab.admin("/audits/calls", "POST", dict(traceId=event["traceId"]))
        rows = data["items"]
        if any(x["stage"] in ("COMPLETED", "DENIED") for x in rows):
            return rows

    rows = await until(stored, 12, "journal")
    assert {r["request_id"] for r in rows} == {event["requestId"]}
    assert len(rows) == (3 if event["dispatched"] else 1)
    (end,) = [x for x in rows if x["stage"] in ("COMPLETED", "DENIED")]
    assert (
        end["policy_version"] == lab.version
        and end["outcome"] == expect
        and end["dispatched"] == event["dispatched"]
    )
    if end["dispatched"]:
        assert end["downstream_id"] == event["public"]["requestId"]
        assert end["executed"] is (expect == OK)
    else:
        assert end.get("executed") is None
    lab.event("stored", caseId=case, record=end)
    return end


async def execute(lab):
    lab.matrix = []
    lab.history = []
    emit = lab.event

    def capture(kind, **data):
        lab.history.append(dict(event=kind, **data))
        emit(kind, **data)

    lab.event = capture
    lab.acceptance = "D-01" if lab.name in ("api", "window") else "D-02"
    lab.staff = {
        dep + "-" + role: "MERCURY_" + dep.upper() + "_" + role + "_TOKEN"
        for dep in ("research", "customer")
        for role in ("READER", "EDITOR", "REVIEWER")
    }
    lab.keys.update({k: secrets.token_urlsafe(32) for k in lab.staff.values()})
    lab.staff["platform"] = "MERCURY_ADMIN_TOKEN"
    choose(lab, J)
    await lab.nacos()
    async with bridge(lab):
        lab.spawn(
            "entrance",
            8080,
            ["-jar", jar("entrance-gateway")],
            ["MERCURY_INTERNAL_KEY"],
        )
        for s in PAIR:
            start(lab, s)
        await asyncio.gather(
            admin(lab),
            gateway(lab),
            lab.ready("entrance"),
            *(lab.ready(s) for s in PAIR),
        )
        for s, p in PAIR.items():
            await state(lab, s, [p])
        if lab.name == "api":
            await api(lab)
        elif lab.name == "window":
            from d_window import window

            await window(lab)
        else:
            from d_web import browser

            await browser(lab)
        for label in (P, J, "gateway", "entrance", "admin"):
            if label in lab.jobs:
                await lab.stop(label)


async def api(lab):
    async def request(role, method, path, body=None, code=200):
        r = await lab.http.request(
            method,
            A + path,
            json=body,
            headers={"Authorization": "Bearer " + lab.keys[lab.staff[role]]},
        )
        lab.event(
            "request",
            role=role,
            action=method,
            path=path,
            expected=code,
            http=r.status_code,
        )
        assert r.status_code == code, (path, r.status_code, code)
        return r.json() if r.content else None

    await lab.admin("/sync", "POST")
    for s, dep in ((J, "research"), (P, "customer")):
        await lab.admin(
            "/servers/" + s + "/owner", "PUT", dict(department=dep, owner="staff")
        )
        await request(
            dep + "-REVIEWER", "POST", f"/tools/{s}/{Q}/review", dict(approved=True)
        )
    await change(lab, "seed", [USER, DEPT, ROLE, APPR])
    await effective(lab, 1)
    for kind, key in {
        **{r: lab.keys[k] for r, k in lab.staff.items()},
        "pull": lab.keys["MERCURY_ADMIN_PULL_KEY"],
        "catalog": lab.keys["MERCURY_CATALOG_KEY"],
        "internal": lab.keys["MERCURY_INTERNAL_KEY"],
        "business": "order-user-token",
        "invalid": "invalid",
        "absent": "",
    }.items():
        h = {"Authorization": "Bearer " + key} if key else {}
        checks = [
            await lab.http.get(A + "/me", headers=h),
            await lab.http.get(
                "http://127.0.0.1:19090/internal/permissions/current", headers=h
            ),
            await lab.http.get(
                G + "/tools", headers={"X-Mercury-Catalog-Key": key} if key else {}
            ),
        ]
        codes = [r.status_code for r in checks]
        assert codes == [
            200 if kind in lab.staff else 401,
            200 if kind == "pull" else 401,
            200 if kind == "catalog" else 401,
        ], (kind, codes)
        if kind in lab.staff:
            assert checks[0].json()["role"] == kind.split("-")[-1].upper()
        for addr, headers in [
            (8080, h),
            (19000, {"X-Mercury-Key": key} if key else {}),
        ]:
            if addr == 8080 and kind == "business":
                continue
            r = await lab.http.post(
                f"http://127.0.0.1:{addr}/mcp",
                headers=headers,
                json=dict(jsonrpc="2.0", id=1, method="initialize"),
            )
            assert r.status_code == 401, (kind, addr, r.status_code)
            codes.append(r.status_code)
        lab.event("identity", role=kind, codes=codes)
    r = await lab.http.post(G + "/tools/" + full(J) + "/disable", headers=lab.gheaders)
    assert r.status_code == 405 and r.json()["error"] == "USE_ADMIN_OR_LOCAL_POLICY"
    r = await lab.http.get(
        "http://127.0.0.1:8080/admin/mcp/tools",
        headers={"Authorization": "Bearer admin-token"},
    )
    assert r.status_code in (403, 404), r.status_code
    lab.event("old-routes", gateway=405, entrance=r.status_code)
    for role in lab.staff:
        if role == "platform":
            continue
        dep, level = role.split("-")
        s = J if dep == "research" else P
        assert [x["name"] for x in await request(role, "GET", "/servers")] == [s]
        other = P if s == J else J
        await request(role, "GET", "/tools?server=" + other, code=403)
        await request(role, "POST", "/sync", code=403)
        if level != "EDITOR":
            await request(
                role, "PUT", "/policy/tool?expectedRevision=1", doc(lab, [USER]), 403
            )
        if level != "REVIEWER":
            await request(
                role,
                "POST",
                "/policy/review?draftRevision=1",
                dict(approved=True, note="审核"),
                403,
            )
            await request(role, "POST", "/policy/publish?draftRevision=1", code=403)
    ed = "research-EDITOR"
    path = "/policy/tool?expectedRevision=1"
    options = [doc(lab, [USER, ROLE]), doc(lab, [USER, DEPT])]

    async def concurrent(body):
        return await lab.http.put(
            A + path,
            headers={"Authorization": "Bearer " + lab.keys[lab.staff[ed]]},
            json=body,
        )

    responses = await asyncio.gather(*(concurrent(b) for b in options))
    codes = [r.status_code for r in responses]
    assert sorted(codes) == [200, 409]
    saved = await lab.admin("/policy/draft")
    assert (
        saved["revision"] == 2
        and saved["config"]["grants"] == options[codes.index(200)]["grants"]
    )
    lab.event(
        "race",
        http=codes,
        revision=2,
        reason=responses[codes.index(409)].json()["error"],
    )
    servers = await lab.admin("/servers")
    code = next(r["id"] for r in servers if r["name"] == J)
    for revision, enabled in [(2, False), (3, True)]:
        r = await request(
            "platform",
            "PUT",
            f"/servers/{code}/tools/{Q}/lifecycle?expectedRevision={revision}",
            dict(enabled=enabled),
        )
        assert r["revision"] == revision + 1
    assert (await lab.admin("/policy/current"))["version"] == 1
    await api_calls(lab)


async def api_calls(lab):
    before = await technical(lab, J)
    async with client(lab) as cl:
        await call(lab, cl, "v1")
        async with client(lab, "order-other") as other:
            await call(lab, other, "other", NO)
        async with client(lab, "order-app") as app:
            await call(lab, app, "application")
        async with (
            gate(lab, 18103, None, "127.0.0.2") as (seen, _),
            member(lab, J, 18103, "127.0.0.2"),
        ):

            async def mixed():
                return next(
                    (
                        t
                        for t in await lab.catalog()
                        if t["gatewayToolName"] == full(J)
                        and {i["ip"] for i in t["instances"]}
                        == {"127.0.0.2", "127.0.0.1"}
                        and t["routable"]
                    ),
                    None,
                )

            entry = await until(mixed, 35, "mixed")
            await call(lab, cl, "mixed")
            assert not seen
            lab.event("mixed", instances=entry["instances"], wrongRequests=len(seen))
        await state(lab, J, [PAIR[J]])
        for rules, result in [([DEPT, ROLE], OK), ([ROLE], OK), ([], NO), ([USER], OK)]:
            await change(lab, "rules", rules)
            await call(lab, cl, "rules" + str(lab.version), result)
        assert before == await technical(lab, J)
        lab.event("independent", before=before, after=await technical(lab, J))
        await lab.stop(J)
        await state(lab, J, [])
        await call(lab, cl, "stopped", OFF)
        info = await definition(lab, J)
        r = await lab.http.delete(
            N + "/ai/mcp",
            params=dict(namespaceId="public", mcpId=info["id"], mcpName=J),
        )
        assert r.status_code == 200 and r.json()["code"] == 0

        async def absent():
            if await definition(lab, J):
                return
            await lab.admin("/sync", "POST")
            return next(
                (
                    x
                    for x in await lab.admin("/servers")
                    if x["name"] == J and not x["discovered"]
                ),
                None,
            )

        assert (await until(absent))["department"] == "research"
        start(lab, J)
        await lab.ready(J)
        await state(lab, J, [PAIR[J]])
        await lab.admin("/sync", "POST")
        row = next(
            x for x in await lab.admin("/tools") if x["gatewayToolName"] == full(J)
        )
        assert (
            row["discovered"]
            and row["review"] == "APPROVED"
            and row["department"] == "research"
        )
        lab.event("rediscovered", review=row["review"], department=row["department"])
        await call(lab, cl, "recovered")
        await change(
            lab, "disabled", [USER], enabled=False, published=False, exposure=False
        )
        await transfer(lab, 409, "REVOKE_HIDE_AND_UNPUBLISH_FIRST")
        await change(lab, "closed", [], published=False, exposure=False)
        await effective(lab, lab.version)
        await call(lab, cl, "closed", NO)
        for key, fault, result in FAULTS:
            lab.fault = fault
            await transfer(
                lab, 503 if fault == "down" else 409, "REVOCATION_" + result, key
            )
        lab.fault = None
        await transfer(lab, 200)
        await call(lab, cl, "transferred", NO)
        await lab.admin(f"/tools/{J}/{Q}/review", "POST", dict(approved=True))
        await change(lab, "new-owner", [("order-demo", "USER", "peer")])
        await call(lab, cl, "old-user", NO)
        async with client(lab, "order-peer") as peer:
            await call(lab, peer, "new-user")


FAULTS = [
    ("status-error", "down", "GATEWAY_DOWN"),
    ("old", dict(loadedVersion=1), "WAITING"),
    ("digest", dict(validator="mismatch"), "FAILED"),
    ("environment", dict(environment="other"), "FAILED"),
    ("namespace", dict(namespace="other"), "FAILED"),
    ("expired", dict(validUntil="2000-01-01T00:00:00Z"), "EXPIRED"),
    ("confirmation", dict(confirmedAt=None), "FAILED"),
    ("published", dict(publishedAt="2000-01-01T00:00:00Z"), "FAILED"),
    ("source", dict(syncResult="ADMIN_UNAVAILABLE"), "UNAVAILABLE"),
    ("mode", dict(mode="XINGYUN"), "NOT_APPLICABLE"),
]


async def transfer(lab, code, reason=None, key="real"):
    r = await lab.http.put(
        A + f"/servers/{J}/owner",
        json=dict(department="customer", owner="fixture"),
        headers={"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_TOKEN"]},
    )
    actual = r.json().get("error") if r.content else None
    lab.event(
        "transfer", caseId=key, http=r.status_code, reason=actual, expected=reason
    )
    assert r.status_code == code and actual == reason, (r.status_code, actual)
