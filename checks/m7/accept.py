"""M7-C Windows, local-only, run using the freshly installed wheel environment."""

import asyncio
import json
import re
import sys
import time
from importlib.metadata import version
from pathlib import Path
from zipfile import ZipFile

from host import ROOT, Lab, command, elapsed, environment, jar, text


async def original(lab):
    await lab.nacos()
    env = environment()
    env.update(MERCURY_M5_LIVE="isolated", TMP=str(lab.dir), TEMP=str(lab.dir))
    log = lab.dir / "m5.log"
    before = set(ROOT.glob(".demo-runtime/m5-live-*"))
    start = time.monotonic()
    await command(
        ["pwsh", "-NoProfile", "-File", "./m5-checks.ps1", "-Live", "-Python", sys.executable],
        ROOT,
        log,
        env,
        timeout=750,
    )
    (work,) = set(ROOT.glob(".demo-runtime/m5-live-*")) - before
    exits = dict(re.findall(r"(\w+Checks) exit=0 elapsedMs=(\d+)", text(log)))
    assert set(exits) == set("ForwardingChecks M5Checks M2Checks PhaseOneChecks PhaseTwoChecks".split())
    lab.event("m5", elapsedMs=elapsed(start), componentMs=exits, cwd=work.name)
    rows = json.loads(text(work / "observations.json"))
    for r in rows:
        lab.event(r.pop("event"), **r)
    for mode in ("ADMIN", "XINGYUN"):
        verified = [r for r in rows if r.get("mode") == mode and "actualResult" in r]
        assert {r["actualResult"] for r in verified} >= set(
            "SUCCESS ACCESS_DENIED INVALID_ARGUMENT NOT_AUTHORIZED TOOL_OFFLINE BUSINESS_ERROR UNAUTHENTICATED INTERNAL_ERROR TIMEOUT".split()
        )
        assert all(r["expectedResult"] == r["actualResult"] for r in verified)
        assert any(
            r["actualResult"] == "TIMEOUT"
            and r["executed"] == "UNKNOWN"
            and r["downstreamExecutionCount"] == 1
            for r in verified
        )
    assert {
        r["server"]
        for r in rows
        if r.get("code") == "UNAUTHENTICATED" and r["downstreamExecutionCount"] == 0
    } == {"mercury-orders", "mercury-orders-python"}


async def group(base, release, name, fn):
    lab = Lab(base, name, release)
    start = time.monotonic()
    with ZipFile(jar("mcp-gateway")) as z:
        (sdk,) = [Path(n).stem.removeprefix("mcp-core-") for n in z.namelist() if "/mcp-core-" in n]
    lab.event(
        "dependencies", javaSDK=sdk, pythonSDK=version("mcp"), nacosSDK=version("nacos-sdk-python")
    )
    try:
        result = await fn(lab)
    except BaseException as e:
        lab.event("failure", error=type(e).__name__)
        raise
    finally:
        cleanup = time.monotonic()
        await lab.close()
        lab.event("durations", cleanupMs=elapsed(cleanup), wallMs=elapsed(start))
    lab.event("done", testStatus="PASS")
    return result


async def main(base, release, groups):
    if not __debug__ or not groups:
        raise RuntimeError("require assertions and groups")
    for name in groups:
        if name == "m5":
            await group(base, release, name, original)
        else:
            from joint import execute

            await execute(group, base, release, name)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]))
