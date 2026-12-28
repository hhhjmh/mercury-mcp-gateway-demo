"""Real version history. Bound confirmation delay and independent transaction observations."""

import asyncio
import time
from f_clock import millis
import re
from f_run import setup
from cases import full
from d_platform import bridge
from host import J, P, A, text
from joint import change, doc, client, check, NO


async def test(lab):
    spawn = lab.spawn

    def wrap(label, port, args, *rest, **kwargs):
        if label == "admin":
            kwargs["extra"] = dict(MERCURY_ADMIN_GATEWAY_URL="http://127.0.0.1:18105")
        return spawn(label, port, args, *rest, **kwargs)

    lab.spawn = wrap
    async with bridge(lab):
        await setup(lab, items={(J, "queryOrder"): (True, True, True)})
        lab.server = P
        lab.tool = full(J)
        headers = {"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_TOKEN"]}
        owner = "research"
        for target, rules in [(3, 1), (15, 20), (45, 100)]:
            other = "customer" if owner == "research" else "research"
            body = None
            while lab.version < target:
                body = doc(
                    lab,
                    [("order-demo", "USER", "fixture-" + str(i)) for i in range(rules)],
                )
                await change(lab, "seed-" + str(lab.version), [], document=body)

            async def move(expected):
                t = time.perf_counter()
                res = await lab.http.put(
                    A + f"/servers/{J}/owner",
                    json=dict(department=other, owner="staff"),
                    headers=headers,
                )
                lab.event(
                    "assign",
                    versions=target,
                    rules=rules,
                    code=res.status_code,
                    ms=millis(t),
                    expected=expected,
                )
                assert res.status_code == expected

            async def current():
                return next(
                    x["department"]
                    for x in await lab.admin("/servers")
                    if x["name"] == J
                )

            lab.fault = "down"
            await move(503)
            assert await current() == owner
            lab.fault = None
            lab.slow = received, release = asyncio.Event(), asyncio.Event()
            rev = (await lab.admin("/policy/draft"))["revision"]

            async def save():
                t = time.perf_counter()
                r = await lab.http.put(
                    A + "/policy/draft?expectedRevision=" + str(rev),
                    json=body,
                    headers=headers,
                )
                lab.event("save", versions=target, ms=millis(t), code=r.status_code)
                return r.status_code

            async def stale_publish():
                t = time.perf_counter()
                r = await lab.http.post(
                    A + "/policy/publish?draftRevision=" + str(rev - 1), headers=headers
                )
                lab.event(
                    "stale-publish", versions=target, ms=millis(t), code=r.status_code
                )
                assert r.status_code == 409

            transfer = asyncio.create_task(move(200))
            try:
                await asyncio.wait_for(received.wait(), 5)
                pending = [
                    asyncio.create_task(op()) for op in [save, save, stale_publish]
                ]
                await asyncio.sleep(0.35)
                assert not any(p.done() for p in pending)
            finally:
                release.set()
                await transfer
            results = await asyncio.gather(*pending)
            assert sorted(results[:2]) == [200, 409] and await current() == other
            owner = other
            assert (await lab.admin("/policy/draft"))["revision"] == rev + 1
            assert (await lab.admin("/policy/current"))["version"] == target
            # Policies above grow on P. The revoked asset under transfer is J.
            lab.server = J
            async with client(lab) as cl:
                await check(lab, cl, "closed-" + str(target), NO)
            lab.server = P
            lab.event("transferred", versions=target, department=owner)
        for tag in ("history", "state"):
            rows = [
                dict(re.findall(r"(\w+)=([\w-]+)", line.split(tag + " timing ")[1]))
                for line in text(lab.jobs["admin"][3]).splitlines()
                if tag + " timing " in line
            ]
            lab.event("transactions", kindName=tag, records=rows)
            assert rows
            if tag == "history":
                assert [int(x["scanned"]) for x in rows] == [2, 2, 14, 14, 44, 44]
