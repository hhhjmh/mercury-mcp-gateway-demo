"""Read stopped copies only. Local JSON with policy payloads is NEVER a deliverable."""

import asyncio
import json
import sys
from pathlib import Path
from e_db import inspect
from host import ROOT


async def sweep(base):
    for path in sorted(base.glob("*-????????/events.jsonl")):
        folder = path.parent
        events = [json.loads(line) for line in path.read_text("utf8").splitlines()]
        if (folder / "local.json").exists() or not any(
            e["event"] == "cleanup" and not e["portsRemaining"] for e in events
        ):
            continue
        group = events[0]["group"]
        if group in ("m5", "m6"):
            label, field = ("components", "work") if group == "m6" else ("m5", "cwd")
            src = (
                ROOT
                / ".demo-runtime"
                / next(e[field] for e in events if e["event"] == label)
            )
            control = src / ("fresh.mv.db" if group == "m5" else "admin.mv.db")
            calls = src / "data/mercury-calls-m6.mv.db"
        else:
            control = folder / "admin/data/mercury-admin-m6.mv.db"
            calls = folder / "gateway/data/mercury-calls-m6.mv.db"
        out = folder / "post"
        out.mkdir(exist_ok=True)
        data = {}
        for file, tables in [
            (calls, ["call_audit"]),
            (
                control,
                [
                    "management_audit",
                    "permission_versions",
                    "permission_state",
                    "policy_review",
                    "service_asset",
                    "version_owner",
                    "tool_asset",
                ],
            ),
        ]:
            if file.exists():
                name = tables[0]
                if (out / (name + ".mv.db")).exists():
                    from e_db import db

                    batch = await db(out, out / name, name, tables)
                else:
                    batch = await inspect(out, file, name, tables)
                data.update(batch)
        if events[-1]["event"] == "done":
            assert "schema-call_audit" in data, group
        (folder / "local.json").write_text(json.dumps(data), "utf8")
        print(
            folder.name,
            {k: len(v) for k, v in data.items() if not k.startswith("schema")},
        )


if __name__ == "__main__":
    asyncio.run(sweep(Path(sys.argv[1])))
