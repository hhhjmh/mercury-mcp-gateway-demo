"""Independent Python-only authorization window and restart accounting."""

import asyncio
import time
from datetime import datetime, timezone
from cases import PAIR, Q, state, technical
from d_platform import admin, call, change, choose, effective, gateway
from host import P, J
from joint import DEPT, NO, client


def stamp(t):
    return (
        datetime.fromtimestamp(t, timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


async def window(lab):
    await lab.admin("/sync", "POST")
    choose(lab, P)
    path = f"/servers/{P}/owner"
    await lab.admin(path, "PUT", dict(department="customer", owner="first"))
    await lab.admin(f"/tools/{P}/{Q}/review", "POST", dict(approved=True))
    before = await technical(lab, P)
    async with client(lab) as cl:
        t = int(time.time()) + 8
        times = dict(validFrom=stamp(t), validUntil=stamp(t + 6))
        await change(lab, "window", [DEPT], **times)
        await effective(lab, 1)
        await call(lab, cl, "not-yet", NO)
        assert time.time() < t
        await asyncio.sleep(t - time.time() + 0.05)
        success = await call(lab, cl, "in-window")
        await lab.admin(path, "PUT", dict(department="customer", owner="second"))
        assert (
            next(s for s in await lab.admin("/servers") if s["name"] == P)["owner"]
            == "second"
        )
        await call(lab, cl, "owner-change")
        assert time.time() < t + 6
        await asyncio.sleep(t + 6 - time.time() + 0.05)
        await call(lab, cl, "ended", NO)
        lab.event("window", sameDepartment=True, **times)
        await change(lab, "again", [DEPT])
        await call(lab, cl, "again")
        await change(lab, "remove", [])
        denied = await call(lab, cl, "withdrawn", NO)
        assert before == await technical(lab, P)
        lab.event("stable-python", definition=before)
    await lab.stop("gateway")
    await lab.stop("admin")
    await admin(lab)
    await gateway(lab)
    for server in (P, J):
        await state(lab, server, [PAIR[server]])
    await effective(lab, 3)
    for row, op in [(success, "GRANT_ADD"), (denied, "GRANT_REVOKE")]:
        v = row["policy_version"]
        trace = row["trace_id"]
        rows = (await lab.admin("/audits/calls", "POST", dict(traceId=trace)))["items"]
        assert row in rows
        items = (
            await lab.admin(
                "/audits/management",
                "POST",
                dict(version=v, eventKind="RELEASE", operation=op),
            )
        )["items"]
        assert len(items) == 1 and items[0]["server_id"] == P
        lab.event(
            "reread",
            version=v,
            operation=op,
            traceId=trace,
            requestId=row["request_id"],
            releaseId=items[0]["request_id"],
        )
    async with client(lab) as cl:
        await call(lab, cl, "after-restart", NO)
