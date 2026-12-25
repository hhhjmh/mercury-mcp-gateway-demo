"""Exercise the unmodified scripts from the clean archive and only with our Nacos."""

import json
import re
import time

import psutil
from host import ROOT, command, elapsed, environment, listeners, text, until


async def run(lab):
    assert 5173 not in listeners()
    state = ROOT / ".demo-runtime/state.json"
    assert not state.exists() and (ROOT / "admin-web/node_modules/vite/bin/vite.js").is_file()
    await lab.nacos()
    pid = lab.jobs["nacos"][0].pid

    async def console():
        r = await lab.http.get(
            "http://127.0.0.1:8083/v3/console/ai/mcp/list?namespaceId=public&pageNo=1&pageSize=10"
        )
        return r.status_code == 200 and r.json()["code"] == 0

    await until(console, 60, "console")
    env = environment()
    env.update({k: v for k, v in lab.keys.items() if "GATEWAY_" not in k})
    env.update(
        JAVA_TOOL_OPTIONS=f'-Duser.home="{lab.dir}" -XX:ActiveProcessorCount=2 -XX:TieredStopAtLevel=1 -Xmx512m'
    )
    counter = 0

    async def launch(name):
        nonlocal counter
        assert lab.jobs["nacos"][0].poll() is None and listeners()[8848] == pid
        counter += 1
        file = lab.dir / f"{counter}-{name}.log"
        t = time.monotonic()
        await command(["pwsh", "-NoProfile", "-File", "./" + name + ".ps1"], ROOT, file, env, 1100)
        lab.event("script", script=name, ms=elapsed(t), nacosPid=pid)
        return text(file)

    for mode in ("admin", "xingyun"):
        owned = {}
        try:
            first = await launch("start-" + mode)
            assert "Ready: nacos (reused" in first
            initial = json.loads(text(state))
            assert initial["nacos"]["source"] == "Reused"
            for item in initial["processes"]:
                p = psutil.Process(item["pid"])
                assert p.cwd().lower().startswith(str(ROOT).lower())
                owned[item["name"]] = p
                lab.event(
                    "managed",
                    mode=mode,
                    label=item["name"],
                    pid=p.pid,
                    created=p.create_time(),
                    cwd=p.cwd()[len(str(ROOT)) :] or ".",
                    listen=[list(c.laddr) for c in p.net_connections("tcp") if c.status == "LISTEN"],
                )
            again = await launch("start-" + mode)
            assert "already has a managed run" in again and json.loads(text(state)) == initial
            status = await launch("status-demo")
            assert "owner Reused" in status and f"Gateway source: {mode.upper()} /" in status
            for label, port in {
                "research-mcp-server": 8081,
                "customer-mcp-server": 8082,
                "entrance-gateway": 8080,
                "mcp-gateway": 19000,
                "admin-server": 19090,
                "admin-web": 5173,
            }.items():
                active = mode == "admin" or not label.startswith("admin-")
                expected = "Healthy" if active else "Not started"
                assert re.search(r"(?m)^" + label + r"\s+" + expected + r"\s*$", status), label
                if active:
                    assert listeners()[port] == owned[label].pid
                else:
                    assert port not in listeners()
            lab.event("status", mode=mode, services=list(owned), nacos="Reused")
        finally:
            if state.exists():
                await launch("stop-demo")
        assert not state.exists() and all(not p.is_running() for p in owned.values())
        await launch("stop-demo")
        stopped = await launch("status-demo")
        assert "Mode: Not started" in stopped and "owner External" in stopped
        assert listeners()[8848] == pid and await console()
        lab.event("stopped", mode=mode, nacosAlive=pid)
