"""D-T04. Hold real browser responses, never replay a write."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta

from playwright.async_api import expect
from cases import PAIR, state
from d_platform import FAULTS, admin, call, effective, gateway
from d_web import button
from host import A, J, elapsed, listeners, until
from joint import USER, NO, client, change, doc


class Hold:
    def __init__(self):
        self.release = asyncio.Event()
        self.received = asyncio.Event()
        self.done = asyncio.Event()
        self.calls = 0


@asynccontextmanager
async def delay(u, path):
    held = Hold()
    held.path = "/api/admin/" + path
    u.lab.delay = held
    try:
        yield held
    finally:
        held.release.set()
        if held.received.is_set():
            await asyncio.wait_for(held.done.wait(), 6)
        u.lab.delay = None


async def guard(u):
    lab = u.lab
    tab = u.p
    await lab.admin("/sync", "POST")
    await lab.admin(
        f"/servers/{J}/owner", "PUT", dict(department="research", owner="staff")
    )
    await lab.admin(f"/tools/{J}/queryOrder/review", "POST", dict(approved=True))
    await change(lab, "seed", [USER])
    await effective(lab, 1)
    await u.reload()
    await u.nav(3)
    await expect(u.bar).to_have_text("已生效")
    async with client(lab) as cl:
        success = await call(lab, cl, "guard-live")
        for key, fault, result in FAULTS:
            lab.fault = {"loadedVersion": 0} if key == "old" else fault
            await u.reload()
            label = {
                "GATEWAY_DOWN": "Gateway 不可用",
                "WAITING": "等待同步",
                "FAILED": "同步失败",
                "EXPIRED": "策略已过期",
                "UNAVAILABLE": "来源不可用",
                "NOT_APPLICABLE": "当前模式不适用",
            }[result]
            await expect(u.bar).to_have_text(label)
            lab.event("status-fixture", caseId=key, state=await u.bar.inner_text())
            if key == "digest":
                await u.shot("mismatch")
        lab.fault = None
        await u.reload()
        await expect(u.bar).to_have_text("已生效")
        lab.pause = True
        await expect(u.bar).to_have_text("来源不可用", timeout=9000)
        await expect(tab.locator("dl div").last.locator("dd")).to_have_text("是")
        await call(lab, cl, "lease")
        await u.shot("source-interrupted")
        await expect(u.bar).to_have_text("策略已过期", timeout=21000)
        await expect(tab.locator("dl div").last.locator("dd")).to_have_text("否")
        await u.shot("expired")
        await call(lab, cl, "expired", NO)
        lab.pause = False
        await effective(lab, 1)
        await expect(u.bar).to_have_text("已生效", timeout=11000)
        await call(lab, cl, "lease-back")
        await lab.stop("admin")
        await expect(u.bar).to_have_text("状态未知", timeout=10000)
        await u.shot("admin-down")
        await call_offline(lab, cl)
        await admin(lab)
        await effective(lab, 1)
        await u.reload()
        await expect(u.bar).to_have_text("已生效")
        await call(lab, cl, "admin-back")
    await lab.stop("gateway")
    await expect(u.bar).to_have_text("Gateway 不可用", timeout=10000)
    await u.shot("gateway-down")
    await gateway(lab)
    await state(lab, J, [PAIR[J]])
    await effective(lab, 1)
    await u.reload()
    data = await lab.admin("/audits/calls", "POST", dict(traceId=success["trace_id"]))
    assert len(data["items"]) == 3
    assert any(
        x["name"] == J and x["department"] == "research"
        for x in await lab.admin("/servers")
    )
    lab.event(
        "restart",
        traceId=success["trace_id"],
        stages=sorted(x["stage"] for x in data["items"]),
    )
    await timers(u)
    await identities(u)
    await xingyun(u)


async def call_offline(lab, cl):
    from joint import check

    await check(lab, cl, "admin-down-live")


async def timers(u):
    p = u.p
    lab = u.lab
    path = "gateway/status"
    await u.nav(3)
    ticks = []
    cancelled = []
    abort_ms = []

    def failed(req):
        if req.url.endswith("/" + path):
            cancelled.append(req.failure)
            abort_ms.append(elapsed(ticks[-1]))

    p.on("requestfailed", failed)

    async def visible(label, timeout):
        await p.wait_for_function(
            "label=>document.querySelector('.status')?.textContent===label",
            arg=label,
            polling=35,
            timeout=timeout,
        )
        await expect(u.bar).to_have_text(label)

    def request(req):
        if req.url.endswith("/" + path):
            ticks.append(time.monotonic())

    p.on("request", request)

    async def observed():
        return len(ticks) >= 2

    await until(observed, 13, "status timer")
    interval = round(1000 * (ticks[1] - ticks[0]))
    assert 4400 < interval < 5700, interval
    async with delay(u, path) as h:
        await asyncio.wait_for(h.received.wait(), 8)
        await visible("状态未知", 6000)
        timeout = elapsed(h.start)
        assert 3800 <= timeout < 5500 and h.calls == 1
    await u.reload()
    assert cancelled == ["net::ERR_ABORTED"] and 3700 <= abort_ms[0] < 4700, (
        cancelled,
        abort_ms,
    )
    await expect(u.bar).to_have_text("已生效")
    async with delay(u, path) as h:
        await asyncio.wait_for(h.received.wait(), 8)
        # Let a newer manual refresh through while holding the older successful response.
        lab.delay = None
        lab.fault = dict(validator="other")
        await u.reload()
        await expect(u.bar).to_have_text("同步失败")
        h.release.set()
        await h.done.wait()
        await asyncio.sleep(0.3)
        await expect(u.bar).to_have_text("同步失败")
        lab.fault = None
    await u.reload()
    await expect(u.bar).to_have_text("已生效")
    lab.event(
        "poll",
        abortMs=abort_ms[0],
        failures=cancelled,
        periodMs=interval,
        timeoutMs=timeout,
        lateIgnored=True,
    )
    # A valid but near deadline server observation. No status poll during the manual read stall.
    lab.fault = dict(
        validUntil=(datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat()
    )
    await u.reload()
    await expect(u.bar).to_have_text("已生效")
    async with delay(u, "servers") as h:
        await button(p, "重新加载").click()
        await asyncio.wait_for(h.received.wait(), 5)
        await expect(button(p, "加载中…")).to_be_disabled()
        await visible("策略已过期", 3400)
        lab.event("deadline", ms=elapsed(h.start))
        lab.fault = None
    await expect(button(p, "重新加载")).to_be_enabled()
    await u.reload()
    alert = p.locator("article > .alert")
    async with delay(u, "servers") as h:
        await button(p, "重新加载").click()
        await asyncio.wait_for(h.received.wait(), 5)
        await expect(button(p, "加载中…")).to_be_disabled()
        await visible("状态未知", 14500)
        stale = elapsed(h.start)
        assert 11500 < stale < 13800, stale
        await u.shot("read-stale")
        await expect(alert).to_contain_text("请求超时", timeout=10500)
        duration = elapsed(h.start)
        assert 19500 < duration < 21900 and h.calls == 1
        lab.event("read-timeout", staleMs=stale, timeoutMs=duration)
    await u.reload()
    await u.grants(J)
    before = (await lab.admin("/policy/draft"))["revision"]
    async with delay(u, "policy/tool?*") as h:
        await button(u.rows, "撤销").click()
        await asyncio.wait_for(h.received.wait(), 5)
        assert h.code == 200
        await expect(button(u.rows, "撤销")).to_be_disabled()
        await expect(alert).to_contain_text("勿重复提交", timeout=23000)
        duration = elapsed(h.start)
        await u.shot("write-unknown")
        assert 19500 < duration < 23000 and h.calls == 1
    await u.reload()
    after = await lab.admin("/policy/draft")
    assert after["revision"] == before + 1 and not after["config"]["grants"]
    assert (await lab.admin("/policy/current"))["version"] == 1
    items = (
        await lab.admin(
            "/audits/management",
            "POST",
            dict(eventKind="DRAFT", operation="GRANT_REVOKE", revision=before + 1),
        )
    )["items"]
    assert len(items) == 1
    lab.event(
        "write-timeout",
        ms=duration,
        attempts=h.calls,
        revision=after["revision"],
        requestId=items[0]["request_id"],
    )


async def identities(u):
    p = u.p
    async with delay(u, "audits/management") as h:
        await u.nav(4)
        await asyncio.wait_for(h.received.wait(), 7)
        await expect(button(p, "查询")).to_be_disabled()
        await button(p, "退出").click()
        await expect(p.locator("input[type=password]")).to_have_value("")
        assert not await p.locator("table").count()
        await u.login("customer-READER")
        h.release.set()
        await h.done.wait()
        await asyncio.sleep(0.4)
        await expect(p.locator("header b")).to_have_text("customer-READER")
        await expect(u.rows).to_have_count(0)
        assert not await p.locator(".alert").count()
        await u.shot("identity-changed")
    await u.login()
    await u.nav(3)
    await expect(u.bar).to_have_text("已生效")
    await u.action("提交审核")
    await p.get_by_placeholder("审核意见，请勿输入敏感信息").fill("已复核")
    await u.action("通过")
    await expect(button(p, "发布已审核策略")).to_be_enabled()


async def xingyun(u):
    lab = u.lab
    p = u.p
    await lab.stop("admin")
    await lab.stop("gateway")
    assert 19090 not in listeners()
    local = doc(lab, [USER])
    local["version"] = 20
    (lab.dir / "policy.yml").write_text(json.dumps(local), "utf8")
    await gateway(lab, "XINGYUN")
    await state(lab, J, [PAIR[J]])
    lab.version = 20
    async with client(lab) as cl:
        await call_offline_local(lab, cl)
        await admin(lab)
        await u.reload()
        await u.nav(3)
        await expect(u.bar).to_have_text("当前模式不适用")
        assert not await button(p, "发布已审核策略").count()
        await u.shot("xingyun")
        await u.nav(0)
        assert (await u.action("同步 Nacos 资产"))["count"] == 2
        r = await lab.http.post(
            A + "/policy/publish?draftRevision=2",
            headers={"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_TOKEN"]},
        )
        assert r.status_code == 409 and r.json()["error"] == "MODE_OR_SCOPE"
        assert (await lab.admin("/policy/current"))["version"] == 1
        await call(lab, cl, "xingyun-admin")
        lab.event(
            "mode",
            adminVersion=1,
            yamlVersion=20,
            publish=r.status_code,
            reason=r.json()["error"],
        )


async def call_offline_local(lab, cl):
    from joint import check

    await check(lab, cl, "xingyun-independent")
