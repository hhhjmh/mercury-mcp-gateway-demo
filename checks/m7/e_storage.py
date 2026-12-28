"""M6 old schemas, real transaction failure, isolated key generations and storage interruption."""

import asyncio
import base64
import hashlib
import hmac
import secrets
from pathlib import Path
from e_db import db, inspect, copy, digest
from e_cases import entrance, management, rows
from cases import approve, PAIR, start, state, Q
from d_platform import choose, effective, call
from host import A, J, until, text
from joint import gateway, client, USER, ROLE, DEPT, APPR, change, doc


def proof(key, subject):
    return hmac.new(key, subject.encode(), hashlib.sha256).hexdigest()[:32]


async def request(lab, path, status, method="GET", role="platform", body=None):
    headers = {"Authorization": "Bearer " + lab.keys[lab.staff[role]]} if role else {}
    r = await lab.http.request(method, A + path, headers=headers, json=body)
    lab.event("management", path=path, role=role, http=r.status_code, expected=status)
    assert r.status_code == status, (path, r.status_code)
    return r


async def pages(lab, kind="management", role="platform", **filters):
    page = 1
    result = []
    while True:
        r = await request(
            lab, "/audits/" + kind, 200, "POST", role, dict(**filters, page=page)
        )
        v = r.json()
        assert v["page"] == page and len(v["items"]) <= 20
        result += v["items"]
        if not v["more"]:
            break
        page += 1
        assert page < 100
    keys = [
        x["event_id"] if kind == "management" else (x["request_id"], x["stage"])
        for x in result
    ]
    assert len(set(keys)) == len(keys)
    lab.event(
        "pages", journalType=kind, role=role, filters=filters, pages=page, keys=keys
    )
    return result


async def start_admin(lab):
    management(lab)
    await lab.ready("admin")


async def health(lab, phase):
    value = await lab.admin("/audits/status")
    lab.event("journal", phase=phase, status=value)
    return value


async def shutdown(lab, phase):
    prior = await health(lab, phase)
    log = lab.jobs["gateway"][3]
    pid = lab.jobs["gateway"][0].pid
    await lab.stop("gateway")
    data = text(log)
    lab.event(
        "stop-observation",
        phase=phase,
        pid=pid,
        sessions="closed",
        requests="idle",
        writer=prior["queued"],
        graceful="Graceful shutdown complete" in data,
        timeout="Graceful shutdown aborted" in data,
        undrained="shutdown before drain completed" in data,
        accounting=[line.split("MCP audit shutdown ")[-1] for line in data.splitlines() if "MCP audit shutdown queued=" in line],
    )
    if lab.name=="stall":
        assert "Graceful shutdown complete" in data and "Graceful shutdown aborted" not in data
        expected=3 if phase=="backlog" else 0
        assert f"MCP audit shutdown queued={expected} inFlight=false overflow=0 rejectedClosing=0" in data
        assert "writerAlive=false" in data


async def storage(lab):
    if lab.name in ("migrate", "xmigrate"):
        from e_migrate import migrate

        return await migrate(lab)
    if lab.name == "pages":
        from e_pages import replay

        return await replay(lab)
    if lab.name == "stall":
        return await stall(lab)
    assert lab.name == "storage"
    lab.acceptance = "E-02"
    root = lab.dir
    old = root.parent / "schema"
    controls = root / "admin/data/mercury-admin-m6"
    calls = root / "gateway/data/mercury-calls-m6"
    for path in [controls, calls]:
        path.parent.mkdir(parents=True)
    for tag, path, table, insert in [
        (
            "control",
            controls,
            "management_audit",
            "INSERT INTO management_audit(request_id,actor,operation,scope_id,outcome) VALUES('old-owner','platform','SYNC','*','SUCCESS');",
        ),
        (
            "calls",
            calls,
            "call_audit",
            "INSERT INTO call_audit(recorded_at,environment,ns,server_id,tool_name,request_id,trace_id,downstream_id,stage,outcome) VALUES(CURRENT_TIMESTAMP,'local','public','mercury-orders','queryOrder','old-call','old-trace','"
            + "a" * 64
            + "','COMPLETED','SUCCESS');",
        ),
    ]:
        schema = old / (tag + ".sql")
        await db(
            root, root / tag, tag, sql=schema.read_text("utf-8-sig") + "\n" + insert
        )
        src = root / (tag + ".mv.db")
        copy(root, src, str(path))
        before = await db(root, root / tag, tag + "0", [table])
        lab.event(
            "fixture",
            schema=digest(schema),
            backup=digest(src),
            table=table,
            before=before,
        )
        assert len(before[table]) == 1
    keyfile = root / "audit.key"
    k1 = base64.b64decode(keyfile.read_bytes())
    k2 = secrets.token_bytes(32)

    def kid(k):
        return proof(k, "mercury/audit/key-id/v1")

    choose(lab, J)
    entrance(lab)
    start(lab, J)
    await asyncio.gather(
        lab.ready(J), lab.ready("entrance"), start_admin(lab), gateway(lab)
    )
    await state(lab, J, [PAIR[J]])
    await approve(lab)
    assert (await health(lab, "upgraded"))["keyId"] == kid(k1)

    async def history():
        assert (await pages(lab, requestId="old-owner"))[0]["event_kind"] == "ACTION"
        assert (await pages(lab, "calls", traceId="old-trace"))[0][
            "downstream_id"
        ] == "a" * 64

    await history()
    await request(lab, "/policy/current", 404)
    await request(lab, "/policy/current", 401, role=None)
    await change(lab, "K1", [USER, DEPT, ROLE, APPR])
    await effective(lab, 1)
    await request(lab, "/policy/current", 200)
    await request(lab, "/sync", 403, "POST", "research")

    async def identity(case, key):
        for who, domain in [
            ("order-user", "user/order-demo/buyer"),
            ("order-app", "app/order-demo/"),
        ]:
            async with client(lab, who) as cl:
                r = await call(lab, cl, case + who)
                assert r["subject_ref"] == proof(key, "v1/" + domain) and r[
                    "key_id"
                ] == kid(key)

    await identity("first", k1)
    initial = await pages(lab, version=1, eventKind="RELEASE", operation="GRANT_ADD")
    assert {r["subject_ref"] for r in initial} == {
        proof(k1, "v1/" + v)
        for v in [
            "user/order-demo/buyer",
            "app/order-demo/",
            "DEPARTMENT/order-demo/orders",
            "ROLE/order-demo/reader",
        ]
    }
    assert all(r["key_id"] == kid(k1) for r in initial)
    await lab.stop("admin")
    await start_admin(lab)
    await effective(lab, 1)
    await identity("admin-restart", k1)
    await shutdown(lab, "idle")
    await request(lab, "/audits/status", 503)
    await gateway(lab)
    await state(lab, J, [PAIR[J]])
    await effective(lab, 1)
    await identity("gateway-restart", k1)
    await history()
    await change(lab, "K1-restart", [USER])
    draft = await lab.admin(
        "/policy/draft?expectedRevision=2", "PUT", doc(lab, [USER, ROLE])
    )
    assert draft["revision"] == 3
    q = "?draftRevision=3"
    await lab.admin("/policy/submit" + q, "POST")
    await lab.admin("/policy/review" + q, "POST", dict(approved=True, note="reviewed"))
    await lab.stop("admin")
    await db(
        root,
        controls,
        "guard",
        sql="ALTER TABLE management_audit ADD CONSTRAINT fixture_block CHECK (operation <> 'PUBLISHED' OR policy_version<>3);",
    )
    await start_admin(lab)
    await request(lab, "/policy/publish" + q, 500, "POST")
    assert (await lab.admin("/policy/current"))["version"] == 2
    assert (await lab.admin("/policy/draft"))["workflow"] == "APPROVED"
    assert not await pages(lab, version=3, eventKind="RELEASE")
    await effective(lab, 2)
    lab.event("rollback", revision=3, published=2, workflow="APPROVED")
    await lab.stop("admin")
    await db(
        root,
        controls,
        "unblock",
        sql="ALTER TABLE management_audit DROP CONSTRAINT fixture_block;",
    )
    keyfile.write_bytes(base64.b64encode(k2))
    await start_admin(lab)
    for _ in range(2):
        assert (await lab.admin("/policy/publish" + q, "POST"))["version"] == 3
    await effective(lab, 3)
    added = await pages(lab, version=3, eventKind="RELEASE")
    assert len(added) == 1 and added[0]["key_id"] == kid(k2)
    assert (await health(lab, "mismatch"))["keyId"] == kid(k1) != kid(k2)
    async with client(lab) as cl:
        a = await call(lab, cl, "still-K1")
        assert a["key_id"] == kid(k1)
    await shutdown(lab, "rotation")
    await lab.stop("admin")
    await asyncio.gather(start_admin(lab), gateway(lab))
    await state(lab, J, [PAIR[J]])
    await effective(lab, 3)
    from joint import NO

    async with client(lab, "order-user") as cl:
        r = await call(lab, cl, "K2-user")
        assert r["key_id"] == kid(k2) and r["subject_ref"] == proof(
            k2, "v1/user/order-demo/buyer"
        )
    # V3 restores ROLE only. An application cannot inherit a user's or a role's access.
    async with client(lab, "order-app") as cl:
        r = await call(lab, cl, "K2-app-without-grant", NO)
        assert r["key_id"] == kid(k2) and r["subject_ref"] == proof(
            k2, "v1/app/order-demo/"
        )
    await change(lab, "K2", [USER, ROLE, DEPT, APPR])
    await identity("K2-app", k2)
    assert (await health(lab, "rotated"))["keyId"] == kid(k2)
    for key in (k1, k2):
        ref = proof(key, "v1/app/order-demo/")
        for kind in ["calls", "management"]:
            found = await pages(
                lab, kind, subjectRef=ref, application="order-demo", server=J, tool=Q
            )
            assert found and {v["key_id"] for v in found} == {kid(key)}
    await history()
    await pages(lab, "calls", "research", server=J)
    await request(lab, "/audits/calls", 403, "POST", "customer", {"server": J})
    await pages(lab)
    await pages(lab, "calls")
    await shutdown(lab, "recovered")
    await lab.stop("admin")
    for tag, path, table in [
        ("control", controls, "management_audit"),
        ("calls", calls, "call_audit"),
    ]:
        after = await inspect(root, Path(str(path) + ".mv.db"), tag + "After", [table])
        prior = await db(root, root / tag, tag + "Before", [table])
        row = prior[table][0]
        assert any(
            all(v.get(k) == value for k, value in row.items()) for v in after[table]
        )
        widths = after["schema-" + table][0]
        types = after["types-" + table][0]
        assert all(types[k] == v for k, v in prior["types-" + table][0].items())
        if tag == "calls":
            assert (
                widths["downstream_id"] == 128
                and prior["schema-" + table][0]["downstream_id"] == 64
            )
        else:
            assert "key_id" in widths and "key_id" not in prior["schema-" + table][0]
        lab.event(
            "upgrade",
            table=table,
            widths=widths,
            types=types,
            count=len(after[table]),
            oldPreserved=True,
        )


async def stall(lab):
    from e_cases import probe, counted
    from cases import session
    from host import now

    lab.acceptance = "E-02"
    blocker = lab.dir / "gateway/data"
    blocker.parent.mkdir()
    blocker.write_text("storage blocked", "ascii")
    entrance(lab)
    management(lab)
    await asyncio.gather(gateway(lab), lab.ready("entrance"), lab.ready("admin"))
    await probe(lab, "python")
    await change(lab, "enabled", [USER])
    await effective(lab, 1)
    async with client(lab) as cl:
        trace = await counted(lab, cl, "blocked")
    stat = await health(lab, "unavailable")
    assert not stat["ready"] and stat["queued"] == 3 and stat["failures"] > 0
    blocker.unlink()

    async def drained():
        value = await lab.admin("/audits/status")
        return value["ready"] and value["queued"] == 0

    await until(drained, 25)
    assert len(await rows(lab, trace, 3)) == 3
    async with client(lab) as cl:
        await counted(lab, cl, "restored")
    await shutdown(lab, "restored")
    await gateway(lab)
    await state(lab, lab.server, [18088])
    await effective(lab, 1)
    assert len(await rows(lab, trace, 3)) == 3
    from joint import headers, URL, ClientSession, streamable_http_client, ref, U
    import httpx
    import json
    from e_cases import counter

    wire = []

    async def observe(response):
        request = response.request
        method = (
            json.loads(request.content)["method"]
            if request.method == "POST"
            else request.method
        )
        wire.append(
            (method, response.status_code, response.headers.get("X-Mercury-Trace-Id"))
        )

    closing = None
    log = lab.jobs["gateway"][3]
    try:
        async with httpx.AsyncClient(
            headers=headers(U),
            trust_env=False,
            timeout=50,
            event_hooks={"response": [observe]},
        ) as http:
            async with streamable_http_client(URL, http_client=http) as (
                rx,
                tx,
                get_id,
            ):
                async with ClientSession(rx, tx) as sdk:
                    await sdk.initialize()
                    # Cache the schema before the fault. The SDK otherwise issues a second
                    # POST (tools/list) after the successful call, when the port is closed.
                    assert lab.tool in [t.name for t in (await sdk.list_tools()).tools]
                    session = ref(get_id())
                    task = asyncio.create_task(
                        sdk.call_tool(
                            lab.tool,
                            {"action": "hold", "marker": lab.canary["argument"]},
                        )
                    )

                    async def entered():
                        lines = text(lab.dir / lab.server / "counter").splitlines()
                        if len(lines) == 5:
                            return lines[-1].split()[0]

                    try:
                        long = await until(entered, 6)
                        assert {v["stage"] for v in await rows(lab, long, 2)} == {
                            "ADMITTED",
                            "DISPATCHED",
                        }
                        await health(lab, "long")
                        lab.event(
                            "shutdown-request",
                            traceId=long,
                            phase="business",
                            sessionRef=session,
                            pid=lab.jobs["gateway"][0].pid,
                        )
                        closing = asyncio.create_task(lab.stop("gateway"))

                        async def waiting():
                            return "Commencing graceful shutdown" in text(log)

                        await until(waiting, 8)
                    finally:
                        (lab.dir / lab.server / "release").touch()
                    result = await task
                    ((_, status, tr),) = [x for x in wire if x[0] == "tools/call"]
                    assert (
                        not result.isError
                        and result.meta["traceId"] == tr == long
                        and status == 200
                    )
                    ticks = counter(lab, long)
                    assert [x[-1] for x in ticks] == ["entered", "completed"]
                    lab.event(
                        "long-reply",
                        sessionRef=session,
                        traceId=long,
                        at=now(),
                        outcome="SUCCESS",
                        http=status,
                        counter=ticks,
                    )
                    # Observe Tomcat with the owning SDK still connected.
                    await closing
    finally:
        if closing is not None:
            await closing
        lab.event(
            "stop-observation",
            phase="long",
            graceful="Graceful shutdown complete" in text(log),
            timeout="Graceful shutdown aborted" in text(log),
            sessions="server stop before client teardown",
            wire=wire,
        )
    assert "Graceful shutdown complete" in text(log) and "Graceful shutdown aborted" not in text(log)
    assert all(code in (200,202,503) for _,code,_ in wire)
    await gateway(lab)
    await state(lab, lab.server, [18088])
    await effective(lab, 1)
    assert len(await rows(lab, long, 3)) == 3
    async with client(lab) as cl:
        await counted(lab, cl, "after-long")
    await shutdown(lab, "after-long")
    # Use another owned path for an unflushed queue. No modifications to the live H2 files.
    from joint import gateway as restart

    no_store = lab.dir / "unavailable"
    no_store.write_text("storage blocked", "ascii")
    original = lab.spawn

    def spawn(label, port, args, *rest, **kwargs):
        assert label == "gateway"
        return original(
            label,
            port,
            ["-DMERCURY_AUDIT_DB=" + str(no_store / "calls"), *args],
            *rest,
            **kwargs,
        )

    lab.spawn = spawn
    try:
        await restart(lab)
    finally:
        lab.spawn = original
    await state(lab, lab.server, [18088])
    await effective(lab, 1)
    async with client(lab) as cl:
        lost = await counted(lab, cl, "undrained")
    stat = await health(lab, "queued")
    assert stat["queued"] == 3 and not stat["ready"]
    await shutdown(lab, "backlog")
    no_store.unlink()
    await gateway(lab)
    await state(lab, lab.server, [18088])
    await effective(lab, 1)
    assert not await pages(lab, "calls", traceId=lost)
    async with client(lab) as cl:
        fresh = await counted(lab, cl, "restart")
    await rows(lab, fresh, 3)
    await health(lab, "restart")
