"""M7-D. Run from a disposable build, never a user deployment."""

import asyncio
import json
import re
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from host import JAVA, ROOT, Lab, command, elapsed, environment, jar, listeners, text

HERE = Path(__file__).parent


async def databases(lab, root):
    db = lab.dir / "copies"
    db.mkdir()
    for pattern, name in (("*admin*.mv.db", "control"), ("*calls*.mv.db", "calls")):
        (file,) = [f for f in root.rglob(pattern) if db not in f.parents]
        shutil.copyfile(file, db / (name + ".mv.db"))
    with ZipFile(jar("admin-server")) as z:
        (entry,) = [n for n in z.namelist() if "/h2-" in n and n.endswith(".jar")]
        (db / "h2.jar").write_bytes(z.read(entry))
    await command([JAVA, "-cp", "h2.jar", HERE / "InspectD.java"], db, db / "read.log")
    tables = defaultdict(list)
    for line in text(db / "read.log").splitlines():
        if "\t" not in line:
            continue
        name, *fields = line.split("\t")
        tables[name].append(dict(f.split("=", 1) for f in fields))
    (state,) = tables["permission_state"]
    version = int(state["published_version"])
    assert [int(r["version"]) for r in tables["permission_versions"]] == list(
        range(1, version + 1)
    )
    assert tables["service_asset"] and tables["tool_asset"] and tables["policy_review"]
    assert tables["management_audit"] and tables["call_audit"]
    (lab.dir / "audit.json").write_text(json.dumps(tables, ensure_ascii=False), "utf8")
    lab.event("database", rows={k: len(v) for k, v in tables.items()}, state=state)
    for r in [json.loads(line) for line in text(lab.dir / "events.jsonl").splitlines()]:
        if r["event"] == "call":
            items = [x for x in tables["call_audit"] if x["trace_id"] == r["traceId"]]
            assert {x["request_id"] for x in items} == {r["requestId"]}
            assert all(int(x["policy_version"]) == r["policyVersion"] for x in items)
            assert [
                x["outcome"] for x in items if x["stage"] in ("COMPLETED", "DENIED")
            ] == [r["actualResult"]]
    return tables


async def legacy(lab):
    await lab.nacos()
    before = set(ROOT.glob(".demo-runtime/m6-*"))
    log = lab.dir / "original.log"
    env = environment()
    env.update(MERCURY_M6_LIVE="isolated", TMP=str(lab.dir), TEMP=str(lab.dir))
    await command(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            "./m6-checks.ps1",
            "-Live",
            "-Python",
            sys.executable,
        ],
        ROOT,
        log,
        env,
        780,
    )
    (work,) = set(ROOT.glob(".demo-runtime/m6-*")) - before
    comp = dict(re.findall(r"(\w+Checks) exit=0 elapsedMs=(\d+)", text(log)))
    assert set(comp) == {"M1Checks", "PhaseTwoChecks", "M6Checks"}
    lab.event("components", componentMs=comp, work=work.name)
    tables = await databases(lab, work)
    events = tables["management_audit"]
    for i, action in enumerate(["GRANT_ADD", "GRANT_EDIT", "GRANT_REVOKE"], 1):
        (r,) = [
            x
            for x in events
            if x.get("revision") == str(i)
            and x["event_kind"] == "DRAFT"
            and x["operation"] == action
        ]
        lab.event("transient", revision=i, operation=action, requestId=r["request_id"])
    assert not any(
        r.get("application") == "temporary" and r["event_kind"] == "RELEASE"
        for r in events
    )
    logs = text(work / "java.log")
    for i, ops in enumerate(
        [
            {"GRANT_ADD"},
            {"GRANT_REVOKE"},
            {"DELIST", "HIDE"},
            {"GRANT_DISABLE", "GRANT_INTERVAL"},
            {"GRANT_ENABLE"},
        ],
        1,
    ):
        rel = [
            r
            for r in events
            if r.get("policy_version") == str(i) and r["event_kind"] == "RELEASE"
        ]
        assert ops <= {r["operation"] for r in rel}
        (pub,) = [
            x
            for x in events
            if x["operation"] == "PUBLISHED" and x.get("policy_version") == str(i)
        ]
        assert all(
            x["publisher"] == pub["actor"]
            and x["request_id"] == pub["request_id"]
            and x["revision"] == pub["revision"]
            for x in rel
        )
        lab.event(
            "version",
            version=i,
            revision=pub["revision"],
            publisher=pub["actor"],
            reviewer=rel[0]["reviewer"],
            operations=sorted({x["operation"] for x in rel}),
            requestId=pub["request_id"],
        )
    for row in tables["call_audit"]:
        if row["stage"] not in ("COMPLETED", "DENIED"):
            continue
        hits = [
            line
            for line in logs.splitlines()
            if "mcp requestId=" in line and row["trace_id"] in line
        ]
        assert len(hits) == int(row["outcome"] == "SUCCESS")
        if hits:
            assert row["downstream_id"] in hits[0] and row["request_id"] in hits[0]
        lab.event(
            "legacy-call",
            traceId=row["trace_id"],
            requestId=row["request_id"],
            result=row["outcome"],
            version=row["policy_version"],
            executions=len(hits),
        )
    assert tables["permission_state"][0]["published_version"] == "5"


async def run(base, release, group, sha):
    if not __debug__ or {5173, 18105, 18106}.intersection(listeners()):
        raise RuntimeError("Assertions and unoccupied test ports required")
    start = time.monotonic()
    lab = Lab(base, group, release)
    lab.event("baseline", commit=sha)
    try:
        if group == "legacy":
            await legacy(lab)
        else:
            from d_platform import execute

            await execute(lab)
            await databases(lab, lab.dir)
    except BaseException as e:
        lab.event("failure", error=type(e).__name__)
        raise
    finally:
        t = time.monotonic()
        await lab.close()
        lab.event("duration", wallMs=elapsed(start), cleanupMs=elapsed(t))
    lab.event("done", status="PASS")


if __name__ == "__main__":
    asyncio.run(run(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:]))
