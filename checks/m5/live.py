"""M7 only. Run with m5-checks.ps1 -Live on a fresh local Nacos."""

import asyncio
import base64
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import identity_matrix as im
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from identity_matrix import (
    CANARY,
    TOOLS,
    check_error,
    check_public,
    denied,
    matrix,
    session,
    wait_list,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ADMIN = "http://127.0.0.1:19090/api/admin/policy"
PROBE = "mercury-m5-probe_tools_perform"
REJECT = "mercury-m5-probe_tools_rejectCaller"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def child(work, label, port, command, env):
    assert not occupied(port), f"Busy fixture port {port}"
    marker = str(uuid4())
    stop = work / (label + ".stop")
    java = command[0] == sys.argv[1]
    if java:
        command = [
            command[0],
            "-XX:ActiveProcessorCount=2",
            "-Dfile.encoding=UTF-8",
            f"-Dmercury.m5.child={marker}",
            f"-Duser.home={work}",
            "-jar",
            command[1],
            "--spring.application.admin.enabled=true",
            *command[2:],
        ]
    else:
        command = [*command, str(stop)]
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            (
                "MERCURY_",
                "SPRING_",
                "NACOS_",
                "JAVA_TOOL_OPTIONS",
                "_JAVA_OPTIONS",
                "JDK_JAVA_OPTIONS",
                "PYTHONPATH",
            )
        )
    }
    clean.update(env, no_grpc_proxy="127.0.0.1,localhost", PYTHONUTF8="1")
    clean["USERPROFILE"] = str(work)
    with (work / f"{label}.log").open("wb") as log:
        proc = subprocess.Popen(
            command,
            cwd=work,
            env=clean,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=HIDDEN,
        )
        try:
            end = time.monotonic() + 90
            while time.monotonic() < end and proc.poll() is None and not occupied(port):
                time.sleep(0.25)
            assert proc.poll() is None and occupied(port), f"{label} unavailable"
            im.OBS.append(
                dict(
                    event="listen",
                    label=label,
                    pid=proc.pid,
                    port=port,
                    observed=time.time(),
                )
            )
            yield proc
        finally:
            if proc.poll() is None:
                try:
                    if java:
                        helper = subprocess.run(
                            [
                                sys.argv[1],
                                "-cp",
                                ROOT / "mcp-gateway/target/test-classes",
                                "demo.mercury.gateway.StopM5Child",
                                str(proc.pid),
                                marker,
                            ],
                            capture_output=True,
                            timeout=45,
                            creationflags=HIDDEN,
                        )
                        if helper.returncode:
                            # JMX can lose the shutdown reply when the child has already exited.
                            assert (
                                b"java.rmi.UnmarshalException" in helper.stderr
                                and proc.wait(8) == 0
                            ), label
                            im.OBS.append(
                                dict(
                                    event="jmx-close-race",
                                    label=label,
                                    exit=proc.returncode,
                                )
                            )
                    else:
                        stop.touch()
                    assert proc.wait(65) == 0, f"{label} did not stop cleanly"
                    im.OBS.append(
                        dict(
                            event="exit",
                            label=label,
                            pid=proc.pid,
                            code=proc.returncode,
                        )
                    )
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            else:
                raise AssertionError(f"Unexpected exit: {label}")


def jar(module):
    jars = list((ROOT / module / "target").glob("*.jar"))
    assert len(jars) == 1, f"Build {module} first"
    return [sys.argv[1], jars[0]]


def policy(version, state):
    doc = json.loads((HERE / "orders.yml").read_text(encoding="utf8"))
    doc["version"] = version
    if state == "revoked":
        doc["grants"] = []
    if state == "offline":
        for entry in doc["assets"]:
            entry["published"] = False
    for name in ("perform", "rejectCaller"):
        asset = dict(
            environment="local",
            namespace="public",
            serverId="mercury-m5-probe",
            originalToolName=name,
        )
        doc["assets"].append(dict(asset=asset, published=True, exposure=True))
        if state == "block-probe":
            continue
        doc["grants"].append(
            dict(
                asset=asset,
                application="mercury-demo",
                subjectType="USER",
                subjectId="research",
                enabled=True,
            )
        )
    return doc


async def faults(evidence, work, update):
    async with session("research-token") as (sdk, _, traces):
        await wait_list(sdk, {PROBE, REJECT})
        entered, release = work / "entered", work / "release"
        entered.unlink(missing_ok=True)
        release.unlink(missing_ok=True)
        offset = len(traces)
        pending = asyncio.create_task(
            sdk.call_tool(PROBE, {"action": "inflight", "marker": CANARY})
        )
        try:
            for _ in range(200):
                if entered.exists() and entered.stat().st_size:
                    break
                await asyncio.sleep(0.025)
            trace = entered.read_text(encoding="ascii")
            await update("block-probe")
            await wait_list(sdk, set())
            await denied(sdk, PROBE, traces, -32001, evidence)
        finally:
            release.touch()
            completed = await pending
        assert completed.meta["traceId"] == trace and not completed.isError
        assert sorted(traces[offset:]) == sorted([trace, evidence[-1][0]])
        check_public(completed, trace)
        evidence.append((trace, PROBE, "SUCCESS", True))
        im.OBS.append(
            dict(
                event="inflight", mode=im.MODE, traceId=trace, nextTrace=evidence[-2][0]
            )
        )
        await update("active")
        await wait_list(sdk, {PROBE, REJECT})
        for action, expected in (
            ("ok", "SUCCESS"),
            ("business", "BUSINESS_ERROR"),
            ("exception", "INTERNAL_ERROR"),
            ("serialize", "INTERNAL_ERROR"),
            ("timeout", "TIMEOUT"),
        ):
            offset = len(traces)
            result = await sdk.call_tool(PROBE, {"action": action, "marker": CANARY})
            if expected == "SUCCESS":
                assert not result.isError and result.content[0].text == CANARY
            else:
                check_error(result, expected)
            assert im.only_trace(traces, offset) == result.meta["traceId"]
            if expected == "TIMEOUT":
                assert set(result.meta) == {"traceId", "requestId"}
            else:
                check_public(result, im.only_trace(traces, offset))
            evidence.append((im.only_trace(traces, offset), PROBE, expected, True))
        offset = len(traces)
        rejected = await sdk.call_tool(REJECT, {"marker": CANARY})
        check_error(rejected, "UNAUTHENTICATED")
        evidence.append(
            (im.only_trace(traces, offset), REJECT, "UNAUTHENTICATED", True)
        )
    async with session("order-user-token") as (sdk, _, traces):
        await denied(sdk, PROBE, traces, -32001, evidence)


def fields(line):
    return dict(re.findall(r"(\w+)=([^\s]+)", line))


def verify_logs(work, evidence, private):
    app = {}
    for log in work.rglob("*.log"):
        text = log.read_text(encoding="utf8", errors="replace")
        for marker in private:
            if marker in text:
                raise AssertionError(f"Sensitive marker in {log.name}")
        if re.search(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", text):
            raise AssertionError(f"JWT in {log.name}")
        app[log.name] = text.splitlines()
    direct = [
        fields(line)
        for f in ("direct-java.log", "direct-python.log")
        for line in app[f]
        if "mcp requestId=" in line
    ]
    observed = [r for r in im.OBS if r["event"] == "direct"]
    assert len(direct) == len(observed)
    for row in observed:
        (record,) = [r for r in direct if r["requestId"] == row["requestId"]]
        assert record["result"] == ("OK" if row["code"] == "SUCCESS" else row["code"])
        count = int(record["dispatched"].lower() == "true")
        assert count == int(row["code"] == "SUCCESS")
        row.update(
            server=record["server"],
            downstreamExecutionCount=count,
            phase=record["phase"],
        )
    for mode, events in evidence.items():
        for trace, name, expected, dispatched in events:
            lines = [
                fields(line)
                for line in app[mode + ".log"]
                if "mcp audit " in line and f"traceId={trace} " in line
            ]
            stages = [row["stage"] for row in lines]
            assert stages == (
                ["ADMITTED", "DISPATCHED", "COMPLETED"] if dispatched else ["DENIED"]
            )
            final = lines[-1]
            assert final["dispatched"] == str(dispatched).lower()
            assert (
                len({row["policyVersion"] for row in lines}) == 1
                and int(final["policyVersion"]) > 0
            )
            assert len({row["requestId"] for row in lines}) == 1
            assert any(
                f"requestId={final['parentRequestId']}" in line
                and f"traceId={trace}" in line
                for line in app["entrance.log"]
            )
            assert final["server"] + "_tools_" + final["tool"] == name
            count = app["executions.log"].count(trace)
            assert count == int(name == PROBE and dispatched)
            rows = [
                fields(line)
                for f in ("python.log", "java.log", "probe.log")
                for line in app[f]
                if "mcp requestId=" in line
                and (
                    f"traceId={trace} " in line
                    or f"requestId={final['downstreamRequestId']} " in line
                )
            ]
            (client,) = [
                r for r in im.OBS if r["event"] == "session" and trace in r["traces"]
            ]
            im.OBS.append(
                dict(
                    event="verified",
                    mode=mode,
                    sessionRef=client["sessionRef"],
                    traceId=trace,
                    name=name,
                    expectedResult=expected,
                    actualResult=final["outcome"],
                    policyVersion=int(final["policyVersion"]),
                    stages=stages,
                    requestId=final["requestId"],
                    parentRequestId=final["parentRequestId"],
                    downstream=final["downstreamRequestId"],
                    dispatched=dispatched,
                    executed={"true": True, "false": False}.get(
                        final["executed"], "UNKNOWN"
                    ),
                    downstreamExecutionCount=count
                    if name == PROBE
                    else sum(r["dispatched"].lower() == "true" for r in rows),
                )
            )
            if not dispatched:
                assert not rows and final["outcome"] == expected
                assert final["executed"] == "null"
                continue
            assert final["outcome"] == expected
            if expected == "TIMEOUT":
                assert final["executed"] == "null"
                continue  # transport deadline does not prove business rollback
            assert len(rows) == 1
            row = rows[0]
            assert row["requestId"] == final["downstreamRequestId"]
            assert row["server"] == final["server"] and row["tool"] == final["tool"]
            if expected != "UNAUTHENTICATED":
                assert (
                    row["traceId"] == trace
                    and row["parentRequestId"] == final["requestId"]
                )
                assert row["policyVersion"] == final["policyVersion"]
            assert row["result"] == ("OK" if expected == "SUCCESS" else expected)
            executed = expected in ("SUCCESS", "BUSINESS_ERROR", "INTERNAL_ERROR")
            assert row["dispatched"].lower() == str(executed).lower()
            assert final["executed"] == (
                "null" if expected == "UNAUTHENTICATED" else str(executed).lower()
            )


async def run():
    assert __debug__ and os.getenv("MERCURY_M5_LIVE") == "isolated"
    if not occupied(8848) or not occupied(9848):
        raise RuntimeError("Prepare fresh Nacos 3.1.0 before M5 Live")
    assert all(not occupied(p) for p in (8080, 19000, 19090, 18086, 18088, 18089))
    work = Path(tempfile.mkdtemp(prefix="m5-live-", dir=ROOT / ".demo-runtime"))
    print("M5 isolated evidence", work)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    internal, pull, admin = (secrets.token_urlsafe(32) for _ in range(3))
    private = [
        internal,
        pull,
        admin,
        CANARY,
        "BEGIN PRIVATE KEY",
        "Bearer ",
        "order-user-token",
        "order-app-token",
        "admin-token",
        "DEMO-1",
        "DEMO-2",
        '"status":"SHIPPED"',
    ]
    catalog = secrets.token_urlsafe(32)
    private.append(catalog)
    common = dict(MERCURY_INTERNAL_KEY=internal)
    evidence, summaries = {}, []
    with tempfile.TemporaryDirectory(dir=work) as secure, ExitStack() as stack:
        audit_key = Path(secure) / "audit.key"
        private.append(base64.b64encode(os.urandom(32)).decode())
        audit_key.write_text(private[-1], encoding="ascii")
        pem, pub = Path(secure) / "private.pem", Path(secure) / "public.pem"
        pem.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        pub.write_bytes(
            key.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        del key
        fixture = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        testpub = Path(secure) / "fixture.pem"
        testpub.write_bytes(
            fixture.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        fixture_env = dict(MERCURY_GATEWAY_PUBLIC_KEY=str(testpub))
        baselines = {}
        with ExitStack() as direct:
            direct.enter_context(
                child(
                    work,
                    "direct-java",
                    18086,
                    [
                        *jar("examples/order-mcp-server"),
                        "--spring.ai.alibaba.mcp.nacos.register.enabled=false",
                    ],
                    fixture_env,
                )
            )
            direct.enter_context(
                child(
                    work,
                    "direct-python",
                    18088,
                    [
                        sys.executable,
                        "-I",
                        "-m",
                        "order_server",
                        "--no-nacos",
                        "--stop-file",
                    ],
                    fixture_env,
                )
            )
            for name, port in im.SERVICES.items():
                baselines[name] = await im.direct(name, port, fixture)
        del fixture
        server_env = dict(MERCURY_GATEWAY_PUBLIC_KEY=str(pub))
        stack.enter_context(
            child(work, "java", 18086, jar("examples/order-mcp-server"), server_env)
        )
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
            child(
                work,
                "probe",
                18089,
                [sys.executable, "-I", HERE / "probe_server.py"],
                server_env,
            )
        )
        stack.enter_context(
            child(work, "entrance", 8080, jar("entrance-gateway"), common)
        )
        local = work / "permissions.yml"
        for mode in ("ADMIN", "XINGYUN"):
            with ExitStack() as services:
                version = 0

                def start_admin(label):
                    admin_stack = services.enter_context(ExitStack())
                    admin_stack.enter_context(
                        child(
                            work,
                            label,
                            19090,
                            jar("admin-server"),
                            dict(
                                common,
                                MERCURY_CATALOG_KEY=catalog,
                                MERCURY_AUDIT_KEY_FILE=str(audit_key),
                                MERCURY_ADMIN_TOKEN=admin,
                                MERCURY_ADMIN_PULL_KEY=pull,
                                MERCURY_ADMIN_DB_URL="jdbc:h2:file:./fresh;DB_CLOSE_ON_EXIT=FALSE",
                            ),
                        )
                    )
                    return admin_stack

                if mode == "ADMIN":
                    admin_stack = start_admin("admin-source")
                else:
                    assert not occupied(19090)

                async def update(state):
                    nonlocal version
                    version += 1
                    doc = policy(version, state)
                    if mode == "XINGYUN":
                        tmp = local.with_suffix(".tmp")
                        tmp.write_text(json.dumps(doc), encoding="utf8")
                        tmp.replace(local)
                        return
                    async with httpx.AsyncClient(
                        trust_env=False, headers={"Authorization": "Bearer " + admin}
                    ) as http:
                        root = ADMIN.removesuffix("/policy")
                        if version == 1:
                            (await http.post(root + "/sync")).raise_for_status()
                            for server in (
                                (await http.get(root + "/servers"))
                                .raise_for_status()
                                .json()
                            ):
                                (
                                    await http.put(
                                        root + "/servers/" + server["name"] + "/owner",
                                        json={
                                            "department": "research",
                                            "owner": "fixture",
                                        },
                                    )
                                ).raise_for_status()
                            for tool in (
                                (await http.get(root + "/tools"))
                                .raise_for_status()
                                .json()
                            ):
                                asset = tool["asset"]
                                (
                                    await http.post(
                                        root
                                        + "/tools/"
                                        + asset["serverId"]
                                        + "/"
                                        + tool["name"]
                                        + "/review",
                                        json={"approved": True},
                                    )
                                ).raise_for_status()
                        revision = (
                            (await http.get(ADMIN + "/draft"))
                            .raise_for_status()
                            .json()["revision"]
                        )
                        draft = (
                            (
                                await http.put(
                                    ADMIN + "/draft",
                                    params={"expectedRevision": revision},
                                    json=doc,
                                )
                            )
                            .raise_for_status()
                            .json()
                        )
                        q = {"draftRevision": draft["revision"]}
                        (
                            await http.post(ADMIN + "/submit", params=q)
                        ).raise_for_status()
                        (
                            await http.post(
                                ADMIN + "/review",
                                params=q,
                                json={"approved": True, "note": "fixture"},
                            )
                        ).raise_for_status()
                        result = (
                            (
                                await http.post(
                                    ADMIN + "/publish",
                                    params={"draftRevision": draft["revision"]},
                                )
                            )
                            .raise_for_status()
                            .json()
                        )
                        assert result["version"] == version
                        assert (
                            result["assets"] == doc["assets"]
                            and result["grants"] == doc["grants"]
                        )

                if mode == "XINGYUN":
                    await update("active")
                params = dict(
                    common,
                    MERCURY_CATALOG_KEY=catalog,
                    MERCURY_MCP_PERMISSION_MODE=mode,
                    MERCURY_AUDIT_KEY_FILE=str(audit_key),
                    MERCURY_GATEWAY_PRIVATE_KEY=str(pem),
                    MERCURY_PERMISSIONS_FILE=str(local),
                    MERCURY_POLICY_MAX_STALE_MS="8000",
                )
                if mode == "ADMIN":
                    params["MERCURY_ADMIN_PULL_KEY"] = pull
                services.enter_context(
                    child(
                        work,
                        mode,
                        19000,
                        [*jar("mcp-gateway"), "--mercury.mcp.call-timeout-ms=4000"],
                        params,
                    )
                )
                if mode == "ADMIN":
                    await update("active")
                im.MODE = mode
                result, events = await matrix(baselines, update)
                await faults(events, work, update)
                summaries.append((result, [e[1:] for e in events]))
                if mode == "ADMIN":
                    async with session("order-user-token") as (sdk, _, traces):
                        await wait_list(sdk, TOOLS)
                        admin_stack.close()
                        await wait_list(sdk, set())
                        await denied(sdk, sorted(TOOLS)[0], traces, -32001, events)
                        start_admin("admin-recovered")
                        await wait_list(sdk, TOOLS)
                        offset = len(traces)
                        result = await sdk.call_tool(
                            sorted(TOOLS)[0], {"orderId": "DEMO-1"}
                        )
                        check_public(result, im.only_trace(traces, offset))
                        assert not result.isError
                        events.append(
                            (
                                im.only_trace(traces, offset),
                                sorted(TOOLS)[0],
                                "SUCCESS",
                                True,
                            )
                        )
                        await update("revoked")
                        await wait_list(sdk, set())
                        await denied(sdk, sorted(TOOLS)[0], traces, -32001, events)
                evidence[mode] = events
    assert summaries[0] == summaries[1]
    verify_logs(work, evidence, private)
    for row in [r for r in im.OBS if r["event"] == "inflight"]:
        audit = [
            fields(line)
            for line in (work / (row["mode"] + ".log"))
            .read_text("utf8", errors="replace")
            .splitlines()
            if "mcp audit " in line
            and fields(line)["traceId"] in (row["traceId"], row["nextTrace"])
        ]
        assert [r["stage"] for r in audit] == [
            "ADMITTED",
            "DISPATCHED",
            "DENIED",
            "COMPLETED",
        ]
        assert audit[0]["policyVersion"] == audit[3]["policyVersion"]
        assert int(audit[2]["policyVersion"]) > int(audit[0]["policyVersion"])
        row.update(
            order=[r["stage"] for r in audit],
            versions=[int(r["policyVersion"]) for r in audit],
        )
    (work / "observations.json").write_text(json.dumps(im.OBS), encoding="utf8")
    (work / "evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf8")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("M5 assertions require normal Python execution")
    asyncio.run(run())
