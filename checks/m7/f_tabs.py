"""Coordinate a real background tab with isolated policy and service transitions."""

import asyncio
import json
from pathlib import Path
from host import command, environment, until, text, J
from cases import state
from d_platform import effective, gateway, call
from joint import change, client, status, USER, NO, URL, headers


async def tabs(u):
    lab = u.lab
    for case, expected in [
        ("revoke", "已生效"),
        ("stale", "已生效"),
        ("expire", "策略已过期"),
        ("stop", "Gateway 不可用"),
    ]:
        root = lab.dir / case
        root.mkdir()
        log = root / "tabs.log"
        run = asyncio.create_task(
            command(
                ["node", Path(__file__).resolve().with_name("d_tabs.mjs")],
                root,
                log,
                {
                    **environment(),
                    "D_TEST_READER": lab.keys[lab.staff["research-READER"]],
                    "F_CASE": case,
                },
                timeout=90,
            )
        )

        async def hidden():
            return (root / "hidden").exists()

        try:
            await until(hidden, 22, case)
            if case == "stop":
                await lab.stop("gateway")
                r = await lab.http.post(
                    URL,
                    headers=headers("order-user"),
                    json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
                )
                lab.event("offline-list", http=r.status_code)
                assert r.status_code == 503
            else:
                async with client(lab) as cl:
                    if case == "revoke":
                        await change(lab, case, [])
                    if case == "expire":
                        lab.pause = True

                        async def expired():
                            return not (await status(lab))["effective"]

                        await until(expired, 23)
                    if case == "stale":
                        await asyncio.sleep(13)
                    await call(lab, cl, case, "SUCCESS" if case == "stale" else NO)
        finally:
            (root / "resume").touch()
            await run
        data, end = map(json.loads, text(log).splitlines())
        lab.event("tabs", case=case, **data, **end)
        assert end["events"] == ["hidden", "visible"] and end["state"] == expected
        assert data["network"] and any(
            v["kind"] == "after-local-tick" and v["visibility"] == "visible"
            for v in data["ticks"]
        )
        (visible,) = [
            v
            for v in data["ticks"]
            if v["kind"] == "after-local-tick" and v["visibility"] == "visible"
        ]
        assert visible["state"] != "已生效", case
        assert any(
            start >= visible["time"] - 50 and end >= start
            for start, end in data["network"]
        )
        if case in ("revoke", "stale"):
            assert visible["state"] == "状态未知"
        if case == "stop":
            await gateway(lab)
            await state(lab, J, [18086])
        if case == "revoke":
            await change(lab, "regrant", [USER])
        lab.pause = False
        await effective(lab, lab.version)
        async with client(lab) as cl:
            await call(lab, cl, case + "-recovered")
