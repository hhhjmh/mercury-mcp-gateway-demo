"""C-01..03 real order deployments and policy transitions. No retries of business calls."""

import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import uuid4

import httpx
import psutil
from cases import ORDER, PAIR, Q, approve, full, logs, members, start, state
from host import A, G, J, P, elapsed, jar, listeners, now, text, until
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

U = "order-user"
APP = "order-app"
PEER = "order-peer"
OTHER = "order-other"
PURE = "order-ungranted"
USER = ("order-demo", "USER", "buyer")
DEPT = ("order-demo", "DEPARTMENT", "orders")
ROLE = ("order-demo", "ROLE", "reader")
APPR = ("order-demo", "APPLICATION", "order-demo")
ALL = [USER, DEPT, ROLE, APPR, ("order-demo", "ROLE", "reviewer"), ("mercury-demo", "ROLE", "mcp-admin")]
NO = "NOT_AUTHORIZED"
OFF = "TOOL_OFFLINE"
OK = "SUCCESS"
DATA = "ACCESS_DENIED"
INVALID = "INVALID_ARGUMENT"
URL = "http://127.0.0.1:8080/mcp"
NA = "NOT_APPLICABLE"


def ref(s):
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def headers(who):
    return {
        "Authorization": "Bearer " + who + "-token",
        "X-Mercury-Identity": "admin",
        "X-Mercury-Key": "untrusted",
        "X-Mercury-Application": "mercury-demo",
        "X-Mercury-Roles": "mcp-admin",
        "X-Mercury-Department": "orders",
    }


async def replay(lab, sid, who, status, methods=("call",)):
    for m in methods:
        h = {**headers(who), "Accept": "application/json, text/event-stream", "Mcp-Session-Id": sid}
        obj = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        if m == "call":
            obj.update(id=389, method="tools/call", params={"name": lab.tool, "arguments": ORDER})
        method = m if m in ("GET", "DELETE") else "POST"
        async with lab.http.stream(method, URL, headers=h, json=obj if method == "POST" else None) as r:
            lab.event(
                "replay",
                sessionRef=ref(sid),
                syntheticSubjectRef=who,
                method=m,
                httpStatus=r.status_code,
                expected=status,
            )
            assert r.status_code == status, (m, r.status_code)
            assert not logs(lab, r.headers["X-Mercury-Trace-Id"])[0]


@asynccontextmanager
async def client(lab, who=U):
    wire = []

    async def capture(r):
        req = r.request
        method = json.loads(req.content)["method"] if req.method == "POST" else req.method
        wire.append(
            (
                method,
                r.status_code,
                r.headers.get("X-Mercury-Trace-Id"),
                req.headers.get("mcp-session-id"),
            )
        )

    async with httpx.AsyncClient(
        headers=headers(who), trust_env=False, timeout=40, event_hooks={"response": [capture]}
    ) as http:
        async with streamable_http_client(URL, http_client=http) as (rx, tx, id_fn):
            async with ClientSession(rx, tx) as sdk:
                init = await sdk.initialize()
                sid = id_fn()
                assert sid
                lab.event(
                    "init",
                    mode=lab.mode,
                    syntheticSubjectRef=who,
                    sessionRef=ref(sid),
                    protocol=init.protocolVersion,
                )
                yield sdk, wire, sid, who
                assert id_fn() == sid
    assert all(item[3] == sid for item in wire if item[0] != "initialize")
    assert sum(k == "initialize" for k, *_ in wire) == 1
    assert any(k == "notifications/initialized" and s in (200, 202) for k, s, *_ in wire)
    (close,) = [s for k, s, *_ in wire if k == "DELETE"]
    assert 200 <= close < 300
    await replay(lab, sid, who, 404, ("call", "notify", "GET", "DELETE"))
    lab.event(
        "closed",
        sessionRef=ref(sid),
        sessionCloseResult=close,
        clientExit="normal",
        oldCall=404,
        methods=[[k, s] for k, s, *_ in wire],
    )


async def status(lab):
    r = (await lab.http.get(G + "/permission-status", headers=lab.gheaders)).raise_for_status().json()
    assert r["mode"] == lab.mode
    return r


async def wait_status(lab, case, predicate, sec=30):
    async def read():
        s = await status(lab)
        return s if predicate(s) else None

    s = await until(read, sec, case)
    lab.event("source", caseId=case, **s)
    return s


def doc(lab, rules, **opts):
    asset = dict(environment="local", namespace="public", serverId=lab.server, originalToolName=Q)
    return dict(
        schemaVersion=2,
        version=lab.version + 1,
        assets=[
            dict(asset=asset, published=opts.pop("published", True), exposure=opts.pop("exposure", True))
        ],
        grants=[
            dict(
                asset=asset,
                application=a,
                subjectType=k,
                subjectId=i,
                enabled=opts.get("enabled", True),
                **{p: v for p, v in opts.items() if p.startswith("valid")},
            )
            for a, k, i in rules
        ],
    )


def replace(lab, data):
    tmp = lab.dir / "next.tmp"
    tmp.write_bytes(data)
    # Windows can deny an atomic rename briefly while SnakeYAML holds a read handle.
    deadline = time.monotonic() + 3
    while True:
        try:
            tmp.replace(lab.dir / "policy.yml")
            return
        except PermissionError as e:
            if getattr(e, "winerror", None) not in (5, 32) or time.monotonic() >= deadline:
                raise
            lab.event("rename-busy", winerror=e.winerror)
            time.sleep(0.035)


async def change(lab, case, rules, *, draft=None, document=None, **opts):
    data = doc(lab, rules, **opts) if document is None else document
    if lab.mode == "ADMIN":
        revision = (await lab.admin("/policy/draft"))["revision"]
        saved = await lab.admin(f"/policy/draft?expectedRevision={revision}", "PUT", data)
        if draft:
            await draft()
        q = "?draftRevision=" + str(saved["revision"])
        await lab.admin("/policy/submit" + q, "POST")
        await lab.admin("/policy/review" + q, "POST", dict(approved=True, note="fixture"))
        t = time.monotonic()
        online = await lab.admin("/policy/publish" + q, "POST")
        for key in ("assets", "grants", "version"):
            assert online[key] == data[key], key
        published = online["publishedAt"]
    else:
        assert 19090 not in listeners()
        t = time.monotonic()
        published = now()
        replace(lab, json.dumps(data).encode())
    lab.version = data["version"]
    s = await wait_status(
        lab,
        case,
        lambda s: s["effective"] and s["loadedVersion"] == lab.version and s["syncResult"] == "IN_SYNC",
    )
    lab.event(
        "change",
        caseId=case,
        policyVersion=lab.version,
        published=published,
        loaded=s["loadedAt"],
        observedMs=elapsed(t),
    )
    return s


async def check(lab, cl, case, expected=OK, args=None, *, visible=None):
    sdk, wire, sid, who = cl
    s = await status(lab)
    assert s["loadedVersion"] == lab.version
    before = s["sourceReads"]
    tools = []
    cursors = []
    page = await sdk.list_tools()
    while True:
        tools.extend(tool.name for tool in page.tools)
        if not page.nextCursor:
            break
        assert page.nextCursor not in cursors
        cursors.append(page.nextCursor)
        page = await sdk.list_tools(cursor=page.nextCursor)
    denied = expected in (NO, OFF)
    wanted = ([] if denied else [lab.tool]) if visible is None else visible
    assert tools == wanted, (case, tools, expected)
    t = now()
    error = NA
    is_error = NA
    error_obj = None
    offset = len(wire)
    try:
        r = await sdk.call_tool(
            lab.tool, args if args is not None else ORDER, meta={"mercury/identity": "untrusted"}
        )
    except McpError as e:
        assert denied
        error = e.error.code
        actual = {-32001: NO, -32002: OFF}[error]
        assert e.error.message == {NO: "Tool access denied", OFF: "Tool is offline"}[expected]
        meta = e.error.data
        assert set(meta) == {"traceId", "requestId"}
        error_obj = dict(message=e.error.message, code=error)
    else:
        meta = r.meta
        assert not denied and set(meta) == {"traceId", "requestId", "parentRequestId"}
        is_error = r.isError
        assert is_error is (expected != OK)
        assert len(r.content) == 1 and not r.content[0].meta
        body = json.loads(r.content[0].text)
        if is_error:
            error_obj = body
            actual = body["code"]
            expected_body = dict(code=expected, traceId=meta["traceId"], requestId=meta["requestId"])
            if lab.server == P:
                expected_body["parentRequestId"] = meta["parentRequestId"]
            assert body == expected_body and r.structuredContent is None
        else:
            actual = OK
            assert body == r.structuredContent == dict(**ORDER, status="SHIPPED", source=lab.server)
    ((method, code, trace, observed_sid),) = [row for row in wire[offset:] if row[0] == "tools/call"]
    assert observed_sid == sid
    assert (method, code, trace) == ("tools/call", 200, meta["traceId"]) and actual == expected

    async def finished():
        a, b = logs(lab, trace)
        if a and a[-1]["stage"] in ("DENIED", "COMPLETED"):
            return a, b

    a, b = await until(finished, 5, case)
    final = a[-1]
    assert [v["stage"] for v in a] == (["DENIED"] if denied else ["ADMITTED", "DISPATCHED", "COMPLETED"])
    assert final["outcome"] == actual and final["dispatched"] == str(not denied).lower()
    assert final["executed"] == ("null" if denied else str(actual == OK).lower())
    assert all(
        v["requestId"] == final["requestId"] and int(v["policyVersion"]) == lab.version for v in a
    )
    assert (final["server"], final["tool"]) == (lab.server, Q)
    assert f"traceId={trace} requestId={final['parentRequestId']} stage=RECEIVED" in text(
        lab.jobs["entrance"][3]
    )
    assert len(b) == int(not denied)
    count = sum(x["dispatched"].lower() == "true" for x in b)
    assert count == int(actual == OK)
    if denied:
        assert meta["requestId"] == final["requestId"]
    else:
        assert meta["requestId"] == final["downstreamRequestId"] == b[0]["requestId"]
        assert meta["parentRequestId"] == final["requestId"] == b[0]["parentRequestId"]
        assert b[0]["policyVersion"] == final["policyVersion"] and b[0]["result"] == (
            "OK" if actual == OK else actual
        )
        assert len({trace, meta["requestId"], final["requestId"], final["parentRequestId"]}) == 4
    after = (await status(lab))["sourceReads"]
    lab.event(
        "call",
        caseId=case,
        OriginalAcceptanceId=getattr(lab, "acceptance", "C-02/C-03"),
        mode=lab.mode,
        serverLanguage="Java" if lab.server == J else "Python",
        clientLanguage="Python",
        sessionRef=ref(sid),
        syntheticSubjectRef=who,
        applicationRef=ref(final["application"]),
        identityType=final["principalKind"],
        toolAsset=["local", "public", lab.server, Q],
        policyVersion=lab.version,
        effectiveVersion=lab.version if s["effective"] else None,
        tools=tools,
        callAt=t,
        traceId=trace,
        requestId=final["requestId"],
        parentRequestId=final["parentRequestId"],
        expectedResult=expected,
        actualResult=actual,
        isError=is_error,
        mcpErrorCode=error,
        error=error_obj,
        public=meta,
        httpStatus=code,
        dispatched=not denied,
        executed="UNKNOWN" if denied else count == 1,
        downstreamExecutionCount=count,
        auditOutcome=final["outcome"],
        sourceReads=[before, after],
        testStatus="PASS",
    )
    lab.matrix.append([case, who, tools, actual, is_error, error, count])
    return before == after


def admin(lab):
    lab.spawn(
        "admin",
        19090,
        ["-jar", jar("admin-server")],
        [
            "MERCURY_ADMIN_TOKEN",
            "MERCURY_ADMIN_PULL_KEY",
            "MERCURY_CATALOG_KEY",
            "MERCURY_INTERNAL_KEY",
            "MERCURY_AUDIT_KEY_FILE",
        ],
    )


async def gateway(lab, floor=1, refresh=150):
    lab.spawn(
        "gateway",
        19000,
        ["-jar", jar("mcp-gateway"), "--mercury.mcp.catalog.refresh-ms=1000"],
        [
            "MERCURY_GATEWAY_PRIVATE_KEY",
            "MERCURY_AUDIT_KEY_FILE",
            "MERCURY_ADMIN_PULL_KEY",
            "MERCURY_INTERNAL_KEY",
            "MERCURY_CATALOG_KEY",
        ],
        dict(
            MERCURY_MCP_PERMISSION_MODE=lab.mode,
            MERCURY_PERMISSIONS_FILE=str(lab.dir / "policy.yml"),
            MERCURY_POLICY_MAX_STALE_MS="12000",
            MERCURY_POLICY_MIN_VERSION=str(floor),
            MERCURY_POLICY_REFRESH_MS=str(refresh),
        ),
    )
    await lab.ready("gateway")
    await lab.catalog()


async def online(lab):
    await lab.ready(lab.server)
    await state(lab, lab.server, [PAIR[lab.server]])
    rows = await members(lab, lab.server)
    assert len(rows) == 1 and rows[0]["ip"] == "127.0.0.1"
    bound = [
        c.laddr.ip
        for c in psutil.net_connections("tcp")
        if c.status == "LISTEN" and c.laddr.port == PAIR[lab.server]
    ]
    assert bound == ["127.0.0.1"], bound
    lab.event("addresses", listeners=bound, registered=rows)


async def platform(lab):
    if lab.mode == "ADMIN":
        # Supply a conflicting local source from the beginning, including while Admin is down.
        replace(lab, json.dumps(dict(doc(lab, [USER]), version=900)).encode())
        admin(lab)
    else:
        assert 19090 not in listeners()
    lab.spawn("entrance", 8080, ["-jar", jar("entrance-gateway")], ["MERCURY_INTERNAL_KEY"])
    start(lab, lab.server)
    await asyncio.gather(lab.ready("entrance"), gateway(lab))
    await online(lab)
    if lab.mode == "ADMIN":
        await lab.ready("admin")
        await approve(lab)
    if lab.version:
        await wait_status(lab, "restart", lambda s: s["loadedVersion"] == lab.version and s["effective"])
    else:
        await wait_status(
            lab,
            "cold",
            lambda s: s["lastFailure"] in ("SOURCE_UNAVAILABLE", "ADMIN_POLICY_NOT_PUBLISHED")
            and not s["effective"],
        )


async def dynamic(lab, n):
    async with client(lab) as cl:

        async def draft():
            await check(lab, cl, "draft-still-denied", NO)

        if n == 2:
            await change(lab, "clear", [])
        await check(lab, cl, "cold-or-empty", NO)
        await change(lab, "first", [USER], draft=draft)
        await check(lab, cl, "allowed")
        for case, rules, opts, expected in [
            ("revoke", [], {}, NO),
            ("renew", [USER], {}, OK),
            ("unpublish", [USER], dict(published=False), OFF),
            ("republish", [USER], {}, OK),
            ("hide", [USER], dict(exposure=False), NO),
            ("expose", [USER], {}, OK),
        ]:
            await change(lab, case, rules, **opts)
            await check(lab, cl, case, expected)
        await lab.stop(lab.server)
        await state(lab, lab.server, [])
        await check(lab, cl, "unhealthy", OFF)
        start(lab, lab.server)
        await online(lab)
        await check(lab, cl, "back")
    lab.event("cycle", cycle=n, testStatus="PASS")


async def deploy(lab):
    lab.mode = "ADMIN" if lab.name.startswith("a") else "XINGYUN"
    lab.server = J if lab.name.endswith("java") else P
    lab.tool = full(lab.server)
    lab.matrix = []
    await lab.nacos()
    for n in (1, 2):
        await platform(lab)
        await dynamic(lab, n)
        for label in (lab.server, "gateway", "entrance", "admin"):
            if label in lab.jobs:
                await lab.stop(label)
        assert listeners()[8848] == lab.jobs["nacos"][0].pid
    lab.event("matrix", rows=lab.matrix)
    return lab.matrix


async def execute(group, base, release, name):
    if name in ("ajava", "apython", "xjava", "xpython"):
        await group(base, release, name, deploy)
    elif name == "identity":
        from identity import run

        await group(base, release, name, run)
    elif name == "launcher":
        from windows import run

        await group(base, release, name, run)
    elif name == "dual":
        a = await group(base, release, "adual", dual)
        x = await group(base, release, "xdual", dual)
        from review import equivalent

        print("dual equivalent", equivalent(a, x))
    elif name in ("adual", "xdual"):
        await group(base, release, name, dual)
    else:
        raise ValueError(name)


async def auth(lab):
    methods = ("GET", "call", "notify", "DELETE")
    for i, h in enumerate(({}, {"Authorization": "Basic invalid"}, headers("unknown"))):
        r = await lab.http.post(URL, headers=h, json={"jsonrpc": "2.0", "method": "initialize", "id": 1})
        trace = r.headers["X-Mercury-Trace-Id"]
        assert r.status_code == 401 and not any(logs(lab, trace))
        assert trace not in text(lab.jobs["gateway"][3])
        lab.event(
            "auth", caseId=["missing", "invalid", "unknown"][i], traceId=trace, httpStatus=r.status_code
        )
    r = await lab.http.post(
        "http://127.0.0.1:19000/mcp",
        headers=headers(U),
        json={"jsonrpc": "2.0", "method": "initialize", "id": 1},
    )
    assert r.status_code == 401
    lab.event("auth", caseId="untrusted-internal", httpStatus=r.status_code)
    await change(lab, "seed", ALL)
    async with client(lab) as cl:
        for who in (PEER, OTHER, APP, "unknown"):
            await replay(lab, cl[2], who, 401 if who == "unknown" else 404, methods)
        await replay(lab, str(uuid4()), U, 404, methods)
        await check(lab, cl, "owner")
        await check(lab, cl, "range", DATA, {"orderId": "DEMO-2"})
        await check(lab, cl, "missing-input", INVALID, {})
        await check(lab, cl, "invalid-input", INVALID, {"orderId": 42})
    for who, expected in ((APP, OK), (PEER, OK), (OTHER, NO), (PURE, NO), ("admin", DATA)):
        async with client(lab, who) as cl:
            if who == APP:
                for foreign in (U, PURE):
                    await replay(lab, cl[2], foreign, 404, methods)
            await check(lab, cl, "scope", expected)
    for rule in (USER, DEPT, ROLE, APPR):
        async with client(lab, APP if rule == APPR else U) as cl:
            for case, opts in [
                ("absent", {}),
                ("disabled", dict(enabled=False)),
                ("future", dict(validFrom="2099-01-01T00:00:00Z")),
                ("expired", dict(validUntil="2020-01-01T00:00:00Z")),
                ("active", {}),
                ("revoked", {}),
                ("again", {}),
            ]:
                key = rule[1] + "-" + case
                await change(lab, key, [] if case in ("absent", "revoked") else [rule], **opts)
                await check(lab, cl, key, OK if case in ("active", "again") else NO)
            for foreign in (U, PURE) if rule == APPR else (OTHER, APP, PEER):
                async with client(lab, foreign) as other:
                    await check(lab, other, rule[1] + "-isolated", NO)
    async with client(lab) as cl:
        for rules in ([USER, DEPT, ROLE], [DEPT, ROLE], [ROLE], []):
            case = "remaining-" + str(len(rules))
            await change(lab, case, rules)
            await check(lab, cl, case, OK if rules else NO)
    # B's second department is represented by the existing customer/research demo users.
    await change(lab, "paired", [DEPT, ("mercury-demo", "DEPARTMENT", "research")])
    for who, outcome in ((U, OK), (PEER, NO), ("research", DATA), ("customer", NO)):
        async with client(lab, who) as cl:
            await check(lab, cl, "department", outcome)


async def recover(lab):
    await change(lab, "before-outage", [USER])
    async with client(lab) as cl:
        await check(lab, cl, "before-outage")
        prior = await status(lab)
        if lab.mode == "ADMIN":
            h = {"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_PULL_KEY"]}
            url = "http://127.0.0.1:19090/internal/permissions/current"
            wrong = await lab.http.get(
                url, headers={"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_TOKEN"]}
            )
            first = await lab.http.get(url, headers=h)
            again = await lab.http.get(url, headers={**h, "If-None-Match": first.headers["etag"]})
            assert (wrong.status_code, first.status_code, again.status_code) == (401, 200, 304)
            assert first.headers["etag"] == again.headers["etag"] == prior["validator"]
            lab.event(
                "pull", wrong=wrong.status_code, initial=first.status_code, conditional=again.status_code
            )
            await lab.stop("admin")
        else:
            f = lab.dir / "policy.yml"
            data = f.read_bytes()
            f.unlink()
        reason = "ADMIN_UNAVAILABLE" if lab.mode == "ADMIN" else "SOURCE_UNAVAILABLE"
        s = await wait_status(lab, "interrupted", lambda x: x["lastFailure"] == reason)
        assert s["effective"]
        await check(lab, cl, "within-lease")
        changes = []
        while True:
            r = await status(lab)
            if not changes or r["sourceReads"] != changes[-1][1]:
                changes.append([now(), r["sourceReads"]])
            assert r["confirmedAt"] == s["confirmedAt"] and r["loadedVersion"] == lab.version
            if not r["effective"]:
                break
            assert time.time() < datetime.fromisoformat(s["validUntil"][:19] + "+00:00").timestamp() + 5
            await asyncio.sleep(0.09)
        assert r["syncResult"] == "EXPIRED"
        lab.event(
            "expired",
            sessionRef=ref(cl[2]),
            lastConfirmed=s["confirmedAt"],
            deadline=s["validUntil"],
            readsBefore=prior["sourceReads"],
            pollSamples=changes,
            readsEnd=r["sourceReads"],
            maxStaleMs=12000,
        )
        await check(lab, cl, "expired", NO)
        if lab.mode == "ADMIN":
            admin(lab)
            await lab.ready("admin")
        else:
            replace(lab, data)
        t = time.monotonic()
        await wait_status(
            lab,
            "restored",
            lambda x: x["syncResult"] == "IN_SYNC"
            and x["effective"]
            and x["loadedVersion"] == lab.version,
        )
        await check(lab, cl, "restored")
        lab.event("recovery", sessionRef=ref(cl[2]), ms=elapsed(t))
        await change(lab, "revoke-again", [])
        await check(lab, cl, "revoke-again", NO)


async def dual(lab):
    lab.mode = "ADMIN" if lab.name.startswith("a") else "XINGYUN"
    lab.server = P
    lab.tool = full(P)
    lab.matrix = []
    await lab.nacos()
    await platform(lab)
    await auth(lab)
    await recover(lab)
    await sizes(lab)
    if lab.mode == "XINGYUN":
        await versions(lab)
        await lost_response(lab)
        await lab.stop(P)
        lab.server, lab.tool = J, full(J)
        start(lab, J)
        await online(lab)
        await change(lab, "java-scope", ALL)
        async with client(lab) as cl:
            await check(lab, cl, "java-required", INVALID, {})
            await check(lab, cl, "java-type", INVALID, {"orderId": 42})
            await check(lab, cl, "java-outside", DATA, {"orderId": "DEMO-2"})
            await check(lab, cl, "java-after-errors")
    else:
        await lab.stop("gateway")
        await gateway(lab, lab.version, 60000)
        await state(lab, lab.server, [PAIR[lab.server]])
        await wait_status(
            lab, "controlled", lambda x: x["effective"] and x["loadedVersion"] == lab.version
        )
        async with client(lab) as cl:
            assert await check(lab, cl, "no-inline-read")
        await lab.stop("gateway")
        await gateway(lab, lab.version + 1)
        await state(lab, lab.server, [PAIR[lab.server]])
        await wait_status(
            lab,
            "admin-floor",
            lambda x: x["lastFailure"] == "BELOW_MINIMUM_VERSION" and not x["effective"],
        )
        lab.version = 0
        async with client(lab) as cl:
            await check(lab, cl, "admin-floor", NO)
    lab.event("matrix", rows=lab.matrix)
    return lab.matrix


async def sizes(lab):
    data = json.dumps(doc(lab, [USER])).encode()
    async with client(lab) as cl:
        for size in (17000, 1048576, 1048577):
            raw = data.ljust(size)
            if lab.mode == "ADMIN":
                rev = (await lab.admin("/policy/draft"))["revision"]
                r = await lab.http.put(
                    A + f"/policy/draft?expectedRevision={rev}",
                    content=raw,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_TOKEN"],
                    },
                )
                assert r.status_code == (422 if size > 1048576 else 200), (size, r.status_code)
                if size > 1048576:
                    assert r.json() == {"error": "INVALID_INPUT"}
                assert (await lab.admin("/policy/draft"))["revision"] == rev + int(size <= 1048576)
                lab.event("upload", size=size, httpStatus=r.status_code)
                await check(lab, cl, "draft-" + str(size), NO)
            else:
                before = await status(lab)
                replace(lab, raw)
                if size <= 1048576:
                    lab.version = json.loads(data)["version"]
                result = "POLICY_TOO_LARGE" if size > 1048576 else "IN_SYNC"
                await wait_status(
                    lab,
                    "size-" + str(size),
                    lambda s: s["syncResult"] == result
                    and s["loadedVersion"] == lab.version
                    and s["sourceReads"] >= before["sourceReads"] + 2,
                )
                await check(lab, cl, "size-" + str(size))
        await change(lab, "size-recovery", [USER])
        await check(lab, cl, "size-recovery")


async def versions(lab):
    f = lab.dir / "policy.yml"
    data = f.read_bytes()
    good = json.loads(data)
    s = await status(lab)
    async with client(lab) as cl:
        invalid = [
            ("incomplete", b"schemaVersion: 2", "INVALID_POLICY_FIELDS"),
            ("format", b"{", "INVALID_YAML"),
            ("old", json.dumps(dict(good, version=lab.version - 1)).encode(), "NON_ADVANCING_VERSION"),
            ("conflict", json.dumps(dict(good, grants=[])).encode(), "VERSION_CONTENT_CONFLICT"),
            ("illegal-ref", data.replace(b"queryOrder", b"invalid", 1), "UNKNOWN_ASSET"),
            ("illegal-subject", data.replace(b'"USER"', b'"INVALID"'), "INVALID_SUBJECT_TYPE"),
            (
                "absolute-expiry",
                json.dumps(
                    dict(good, version=lab.version + 1, expiresAt="2020-01-01T00:00:00Z")
                ).encode(),
                "POLICY_EXPIRED",
            ),
        ]
        for case, raw, reason in invalid:
            replace(lab, raw)
            r = await wait_status(lab, case, lambda x: x["lastFailure"] == reason)
            assert r["loadedAt"] == s["loadedAt"] and r["effective"]
            await check(lab, cl, case)
        replace(lab, data)
        same = await wait_status(lab, "same", lambda x: x["syncResult"] == "IN_SYNC")
        assert same["loadedAt"] == s["loadedAt"] and same["confirmedAt"] != s["confirmedAt"]
        await check(lab, cl, "same")
        await change(lab, "higher", [])
        await check(lab, cl, "higher", NO)
        await change(lab, "controlled-rollback", [USER])
        await check(lab, cl, "rollback-reissued")
    floor = lab.version
    current = f.read_bytes()
    for case, body, minimum, reason, version in [
        ("restart-low", data, floor, "BELOW_MINIMUM_VERSION", 0),
        (
            "restart-expired",
            json.dumps(dict(good, version=floor, expiresAt="2020-01-01T00:00:00Z")).encode(),
            floor,
            "POLICY_EXPIRED",
            0,
        ),
        ("restart-at-floor", current, floor, "IN_SYNC", floor),
        ("backup-and-floor-regressed", data, 1, "IN_SYNC", good["version"]),
    ]:
        await lab.stop("gateway")
        replace(lab, body)
        await gateway(lab, minimum)
        await state(lab, lab.server, [PAIR[lab.server]])
        r = await wait_status(lab, case, lambda x: x["syncResult"] == reason)
        lab.version = version
        assert r["minimumVersion"] == minimum and r["effective"] == bool(version)
        async with client(lab) as cl:
            await check(lab, cl, case, OK if version else NO)
    # Old flat fixture maps only explicitly known research/customer tool names.
    old = dict(
        version=floor + 1,
        publishedAt="2020-01-01T00:00:00Z",
        applicationGrants=["queryResult"],
        grants=dict(admin=[], customer=[], research=["queryResult"]),
    )
    replace(lab, json.dumps(old).encode())
    lab.version = old["version"]
    await wait_status(lab, "legacy", lambda x: x["loadedVersion"] == lab.version and x["effective"])
    async with client(lab) as cl:
        await check(lab, cl, "legacy-no-expansion", NO)


async def lost_response(lab):
    """C-T07. Observe exactly one downstream result then close the test relay before responding."""
    from faults import gate, member
    from host import until

    await change(lab, "signed-unknown", [USER])
    await lab.stop(P)
    await state(lab, P, [])
    lab.spawn(
        P, PAIR[P], ["-m", "order_server", "--no-nacos"], ["MERCURY_GATEWAY_PUBLIC_KEY"], python=True
    )
    await lab.ready(P)
    async with client(lab) as cl:
        async with gate(lab, 18103, None, "127.0.0.2") as (trap, _), member(lab, P, 18103, "127.0.0.2"):

            async def blocked():
                rows = [r for r in await lab.catalog() if r["gatewayToolName"] == lab.tool]
                return (
                    rows
                    and not rows[0]["routable"]
                    and any(i["ip"] == "127.0.0.2" for i in rows[0]["instances"])
                )

            await until(blocked, 30, "address")
            await check(lab, cl, "wrong-loopback", OFF)
            assert not trap
        await state(lab, P, [])
        async with gate(lab, 18104, PAIR[P]) as (seen, hooks), member(lab, P, 18104):
            await state(lab, P, [18104])

            async def lose(req):
                req.transport.abort()

            hooks["tools/call"] = lose
            offset = len(cl[1])
            result = await cl[0].call_tool(lab.tool, ORDER)
            ((_, code, trace, sid),) = [w for w in cl[1][offset:] if w[0] == "tools/call"]
            assert code == 200 and sid == cl[2]
            assert result.isError and set(result.meta) == {"traceId", "requestId"}
            assert json.loads(result.content[0].text) == dict(code="RESULT_UNKNOWN", **result.meta)
            assert result.structuredContent is None and trace == result.meta["traceId"]

            async def end():
                a, b = logs(lab, trace)
                if a and a[-1]["stage"] == "COMPLETED":
                    return a, b

            a, b = await until(end, 5)
            assert [r["stage"] for r in a] == ["ADMITTED", "DISPATCHED", "COMPLETED"]
            row = a[-1]
            assert (
                row["executed"] == "null"
                and row["outcome"] == "RESULT_UNKNOWN"
                and row["dispatched"] == "true"
            )
            assert (
                row["requestId"] == result.meta["requestId"] and int(row["policyVersion"]) == lab.version
            )
            assert len(b) == seen.count("tools/call") == 1 and b[0]["dispatched"].lower() == "true"
            assert b[0]["parentRequestId"] == row["requestId"] and b[0]["result"] == "OK"
            lab.event(
                "lost-response",
                caseId="C-T07",
                sessionRef=ref(cl[2]),
                traceId=trace,
                requestId=row["requestId"],
                parentRequestId=row["parentRequestId"],
                dispatched=True,
                executed="UNKNOWN",
                downstreamExecutionCount=len(b),
                methods=seen,
                auditOutcome=row["outcome"],
                actualResult=json.loads(result.content[0].text),
                isError=result.isError,
                policyVersion=lab.version,
                downstream=b[0]["requestId"],
            )
