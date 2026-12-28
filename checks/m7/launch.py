"""M7-B. Run with an installed, isolated Python environment, not from a service directory."""

import asyncio
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil
from host import BIN, POC, ROOT, C, Lab, R, command, elapsed, environment, text


def policy(version, items):
    doc = dict(schemaVersion=2, version=version, assets=[], grants=[])
    for (name, tool), (published, exposure, grant) in items.items():
        asset = dict(
            environment="local",
            namespace="public",
            serverId=name,
            originalToolName=tool,
        )
        doc["assets"].append(dict(asset=asset, published=published, exposure=exposure))
        if grant:
            rules = [("mercury-demo", "ROLE", "mcp-admin")]
            if name in (R, C):
                rules.append(("mercury-demo", "DEPARTMENT", name[8:]))
            if tool == "queryOrder" and name != POC:
                rules.append(("order-demo", "DEPARTMENT", "orders"))
            for app, kind, subject in rules:
                doc["grants"].append(
                    dict(
                        asset=asset,
                        application=app,
                        subjectType=kind,
                        subjectId=subject,
                        enabled=True,
                    )
                )
    return doc


ON = (True, True, True)


def local(lab, items):
    lab.version += 1
    f = lab.dir / "policy.yml"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(policy(lab.version, items)), "utf8")
    tmp.replace(f)


async def script(lab, n, flag="-Live", run=1):
    log = lab.dir / f"m{n}-{run}.log"
    env = environment()
    env["USERPROFILE"] = str(lab.dir) if n == 4 else env["USERPROFILE"]
    env.update(
        {k: lab.keys[k] for k in ("MERCURY_CATALOG_KEY", "MERCURY_GATEWAY_PUBLIC_KEY")}
    )
    if flag == "-M2Live":
        env.update(MERCURY_ADMIN_TOKEN=lab.keys["MERCURY_ADMIN_TOKEN"])
    env.update(
        JAVA_TOOL_OPTIONS=f'-Duser.home="{lab.dir}" -Dfile.encoding=UTF-8',
        TEMP=str(lab.dir),
        TMP=str(lab.dir),
    )
    args = ["pwsh", "-NoProfile", "-File", f"m{n}-checks.ps1", *flag.split()]
    if n == 4:
        args += ["-Python", sys._base_executable]
    t = time.monotonic()
    marks = {}
    known = {}
    stopped = False
    restarted = False
    seen = set()
    with log.open("wb") as fd:
        proc = psutil.Popen(
            args,
            env=env,
            cwd=ROOT,
            stdout=fd,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        lab.event(
            "script-start", script=n, flag=flag, pid=proc.pid, run=run, cwd=ROOT.name
        )
        while proc.poll() is None:
            if elapsed(t) > 900000:
                lab.event("timeout", script=n, pid=proc.pid, marks=marks)
                raise TimeoutError(
                    "Script still active. Preserve JVM for diagnosis: " + str(proc.pid)
                )
            lines = text(log)
            for key in (
                "initialize ",
                "M1_CHECKS PASS",
                "M2_LIVE_CHECKS PASS",
                "M3_LIVE PASS",
            ):
                if (
                    re.search(r"(?m)^initialize [0-9]", lines)
                    if key == "initialize "
                    else key in lines
                ) and key not in marks:
                    marks[key] = elapsed(t)
            if "M7: stop only" in lines and not stopped:
                stopped = True
                await lab.stop("nacos")
            if "M7: restart the same" in lines and not restarted:
                restarted = True
                await lab.nacos()
            try:
                for p in proc.children(recursive=True):
                    if p not in known:
                        cmd = p.cmdline()
                        check = next(
                            (v.split(".")[-1] for v in cmd if v.endswith("Checks")),
                            p.name(),
                        )
                        known[p] = check
                        if check == "M1Checks":
                            marks["M1start"] = elapsed(t)
                            lab.event(
                                "M1start",
                                pid=p.pid,
                                created=p.create_time(),
                                run=run,
                                cwd=Path(p.cwd()).name,
                            )
                    if p.name().lower() in ("java.exe", "python.exe"):
                        for c in p.net_connections("tcp"):
                            if c.status == "LISTEN" and (p, c.laddr.port) not in seen:
                                seen.add((p, c.laddr.port))
                                lab.event(
                                    "nested",
                                    pid=p.pid,
                                    parent=proc.pid,
                                    role=known[p],
                                    port=c.laddr.port,
                                    start=round(p.create_time(), 3),
                                    cwd=Path(p.cwd()).name,
                                )
                    if (
                        known[p] == "M1Checks"
                        and "M1_CHECKS PASS" in marks
                        and elapsed(t) - marks["M1_CHECKS PASS"] > 4000
                        and "dump" not in marks
                    ):
                        marks["dump"] = elapsed(t)
                        await command(
                            [BIN / "jcmd.exe", str(p.pid), "Thread.print"],
                            lab.dir,
                            log.with_suffix(".threads"),
                        )
            except psutil.Error:
                pass
            for child, check in known.items():
                if check == "M1Checks" and not child.is_running():
                    marks.setdefault("M1exit", elapsed(t))
            await asyncio.sleep(0.1)
        lines = text(log)
        for key in ("initialize ", "M1_CHECKS PASS"):
            if key in lines:
                marks.setdefault(key, elapsed(t))
        if "M1start" in marks:
            marks.setdefault("M1exit", elapsed(t))
        active = [p.pid for p in known if p.is_running()]
        lab.event(
            "script",
            script=n,
            flag=flag,
            run=run,
            rc=proc.returncode,
            ms=elapsed(t),
            marks=marks,
            liveChildren=active,
            exits=re.findall(r"\w+Checks exit=\d+ elapsedMs=\d+", lines),
            pytest=re.findall(r"\d+ passed[^\n=]+", lines),
        )
        assert proc.returncode == 0 and not active, log.name
        if n == 1 and flag == "-Live":
            assert all(
                k in marks
                for k in ("M1start", "M1_CHECKS PASS", "initialize ", "M1exit")
            )
            assert "M1Checks exit=0 " in lines
        if n == 4:
            from xml.etree import ElementTree

            # The nested Windows console can use an OEM code page. Only
            # the ASCII run ID is portable. Resolve it in this exact export.
            (folder,) = re.findall(
                r"M4 isolated build and logs: [^\r\n]*[\\/](m4-[a-f0-9]{32})\r?$", lines, re.M
            )
            tests = ElementTree.parse(ROOT / ".demo-runtime" / folder / "results.xml").findall(
                ".//testcase"
            )
            names = [t.attrib["name"] for t in tests]
            required = {
                name
                for root in (
                    "mercury-mcp-server-python-starter",
                    "python-mcp-server-poc",
                )
                for path in (ROOT / root / "tests").glob("test_*.py")
                for name in re.findall(
                    r"^(?:async )?def (test_\w+)\(", path.read_text("utf8"), re.M
                )
            }
            assert required and required <= {k.split("[")[0] for k in names}
            assert (
                sum(
                    n.startswith("test_m3_p1_01_gateway_preserves_failure[")
                    for n in names
                )
                == 2
            )
            assert not any(
                t.find("error") is not None or t.find("failure") is not None
                for t in tests
            )
            skips = {
                t.attrib["name"]: t.find("skipped").attrib["message"]
                for t in tests
                if t.find("skipped") is not None
            }
            assert skips == (
                {}
                if "Outage" in flag
                else {"test_outage_and_recovery": "separate controlled M7 outage"}
            )
            lab.event("pytestCases", names=names, skipped=skips)
        if "Outage" in flag:
            assert stopped and restarted


async def execute(group, base, release):
    lab = Lab(base, group, release)
    try:
        if group == "m3":
            local(lab, {(R, "queryResult"): ON, (C, "queryCustomer"): ON})
            await lab.platform("XINGYUN")
            await script(lab, 3)
        else:
            from cases import run

            await run(lab)
    except BaseException as e:
        lab.event("failure", error=type(e).__name__)
        raise
    finally:
        await lab.close()
    lab.event("done", status="PASS")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    sys.modules["launch"] = sys.modules[__name__]
    for name in sys.argv[3:]:
        asyncio.run(
            execute(name, Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
        )
