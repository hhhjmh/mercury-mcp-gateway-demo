"""Refresh path and real revocation in an already initialized SDK session."""

import asyncio
import time
from f_clock import millis
import json
import re
from contextlib import nullcontext
from host import A, J, text, until
from cases import state, synced
from joint import client, doc, check, USER, NO, OK, gateway, replace, status
from f_run import setup
from d_platform import bridge
from f_load import monitoring

LIMIT = 1048576


def compact(o):
    return json.dumps(o, separators=(",", ":")).encode()


async def publish(lab, count, allow):
    rules = [("order-demo", "USER", f"staff-{i:05}") for i in range(count)]
    if allow:
        rules[0] = USER
    data = doc(lab, rules)
    raw = compact(data)
    if count > 1000:
        # Keep space for Admin's generated UTC publication time. Unlike trailing
        # spaces the distinct synthetic subject IDs survive canonicalization.
        remaining = LIMIT - 48 - len(raw)
        assert remaining >= 0
        for grant in data["grants"][1:]:
            extra = min(24, remaining)
            grant["subjectId"] += "x" * extra
            remaining -= extra
            if remaining == 0:
                break
        assert remaining == 0
        raw = compact(data).ljust(LIMIT)
    assert len(raw) <= LIMIT
    if lab.mode == "ADMIN":
        revision = (await lab.admin("/policy/draft"))["revision"]
        r = await lab.http.put(
            A + f"/policy/draft?expectedRevision={revision}",
            content=raw,
            headers={
                "Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_TOKEN"],
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        assert r.status_code == 200, r.status_code
        q = "?draftRevision=" + str(r.json()["revision"])
        await lab.admin("/policy/submit" + q, "POST")
        await lab.admin("/policy/review" + q, "POST", dict(approved=True, note="F"))
        begin = time.perf_counter()
        online = await lab.admin("/policy/publish" + q, "POST")
        assert online["version"] == data["version"] and len(online["grants"]) == count
    else:
        begin = time.perf_counter()
        replace(lab, raw)
    written = millis(begin)
    lab.version = data["version"]

    async def loaded():
        s = await status(lab)
        if s["effective"] and s["loadedVersion"] == lab.version:
            return s

    after = await until(loaded, 25)
    return begin, dict(
        version=lab.version,
        allow=allow,
        inputBytes=len(raw),
        padding=len(raw) - len(compact(data)),
        writeMs=written,
        visibleMs=millis(begin),
        loaded=after["loadedAt"],
        published=after.get("publishedAt"),
    )


async def test(lab):
    original = lab.spawn

    def spawn(label, port, args, *rest, **kw):
        if label == "gateway" and lab.mode == "ADMIN":
            rest = list(rest)
            rest[1]["MERCURY_ADMIN_URL"] = "http://127.0.0.1:18105"
        return original(label, port, args, *rest, **kw)

    lab.spawn = spawn
    async with bridge(lab) if lab.mode == "ADMIN" else nullcontext():
        for refresh in [100, 500]:
            if refresh == 100:
                await setup(lab, (J,))
            else:
                await lab.stop("gateway")
                await gateway(lab, refresh=refresh)
                await state(lab, J, [18086])
                await synced(lab)
            async with monitoring(lab), client(lab) as cl:
                for count in [1, 120, 5100]:
                    for i in [1, 2]:
                        for allow in (True, False):
                            lab.window = f"{refresh}/{count}/{i}/{int(allow)}"
                            start, params = await publish(lab, count, allow)
                            await check(lab, cl, lab.window, OK if allow else NO)
                            lab.event(
                                "policy",
                                refresh=refresh,
                                rules=count,
                                repeat=i,
                                proofMs=millis(start),
                                **params,
                            )
                            await asyncio.sleep(1.65)
                            if not allow or i > 1:
                                continue
                            path = lab.dir / "policy.yml"
                            if lab.mode == "ADMIN":
                                lab.pause = True
                            else:
                                raw = path.read_bytes()
                                replace(lab, b"{")

                            async def broken():
                                s = await status(lab)
                                if s["lastFailure"] and s["effective"]:
                                    return s["lastFailure"]

                            failure = await until(broken, 5)
                            await check(lab, cl, "interrupt/" + lab.window)
                            start = time.perf_counter()
                            if lab.mode == "ADMIN":
                                lab.pause = False
                            else:
                                replace(lab, raw)

                            async def good():
                                return (await status(lab))["syncResult"] == "IN_SYNC"

                            await until(good, 8)
                            lab.event(
                                "reconfirm",
                                window=lab.window,
                                ms=millis(start),
                                failure=failure,
                            )
                            await check(lab, cl, "confirmed/" + lab.window)
            records = [
                dict(
                    (k, int(v))
                    for k, v in re.findall(
                        r"(\w+)=(\d+)", line.split("source timing ")[-1]
                    )
                )
                for line in text(lab.jobs["gateway"][3]).splitlines()
                if "source timing " in line
            ]
            assert {v["code"] for v in records} == {200, 304}
            lab.event("reads", refresh=refresh, records=records)
