"""Read-only API replay on a new pair of stopped M6 copies. No new business traffic."""

import json
from host import ROOT
from e_db import copy
from e_storage import start_admin, pages
from joint import gateway


async def replay(lab):
    candidates = []
    for file in lab.dir.parent.glob("m6-????????/local.json"):
        events = [
            json.loads(s)
            for s in (file.parent / "events.jsonl").read_text("utf8").splitlines()
        ]
        if events[-1]["event"] == "done":
            candidates.append((events[-1]["time"], file, events))
    _, file, events = max(candidates)
    src = (
        ROOT
        / ".demo-runtime"
        / next(e["work"] for e in events if e["event"] == "components")
    )
    db = json.loads(file.read_bytes())
    for source, target in [
        (src / "admin.mv.db", "admin/data/mercury-admin-m6"),
        (src / "data/mercury-calls-m6.mv.db", "gateway/data/mercury-calls-m6"),
    ]:
        (lab.dir / target).parent.mkdir(parents=True)
        copy(lab.dir, source, target)
    lab.event("origin", source=file.parent.name)
    await start_admin(lab)
    await gateway(lab)
    management = db["management_audit"]
    calls = db["call_audit"]

    async def compare(kind="management", role="platform", **filters):
        def identity(v):
            return (
                str(v["event_id"])
                if kind == "management"
                else (v["request_id"], v["stage"])
            )

        def wanted(row):
            if role != "platform" and kind == "management" and row["scope_id"] != role:
                return False
            for key, val in filters.items():
                field = dict(
                    version="policy_version",
                    eventKind="event_kind",
                    server="server_id",
                    tool="tool_name",
                    subjectRef="subject_ref",
                    operation="stage" if kind == "calls" else "operation",
                ).get(key, key)
                if row[field] != str(val):
                    return False
            return True

        old = management if kind == "management" else calls
        basis = {identity(v): v for v in old if wanted(v)}
        observed = await pages(lab, kind, role, **filters)
        assert {identity(v) for v in observed} == set(basis), (
            kind,
            role,
            list(filters),
            len(basis),
            len(observed),
        )
        for r in observed:
            for k, v in basis[identity(r)].items():
                if k != "recorded_at":
                    assert str(r.get(k)).lower() == str(v).lower(), (kind, k)

    await compare()
    for dep in ["research", "customer"]:
        await compare(role=dep)
    for version in range(1, 6):
        await compare(eventKind="RELEASE", version=version)
        await compare("calls", version=version)
    for server in {r["server_id"] for r in calls}:
        await compare("calls", server=server, tool="queryOrder")
        await compare(server=server, tool="queryOrder", eventKind="RELEASE")
    for stage in ["ADMITTED", "DISPATCHED", "COMPLETED", "DENIED"]:
        await compare("calls", operation=stage)
    for subject in sorted({r["subject_ref"] for r in management if r["subject_ref"]}):
        for k in ["calls", "management"]:
            await compare(k, subjectRef=subject)
    await compare("calls")
    lab.event("pages-verified", management=len(management), calls=len(calls))
