"""Real Chrome response ordering, history identity and restore workflow."""

import asyncio
import json
from d_web import button
from d_delay import delay
from d_platform import call, effective
from host import J
from joint import change, client, USER, DEPT
from playwright.async_api import expect


async def test(u):
    lab = u.lab
    await lab.admin("/sync", "POST")
    await lab.admin(
        f"/servers/{J}/owner", "PUT", dict(department="research", owner="staff")
    )
    await lab.admin(f"/tools/{J}/queryOrder/review", "POST", dict(approved=True))
    for v, rules in enumerate(([USER], [DEPT], [USER]), 1):
        await change(lab, "v" + str(v), rules)
        await effective(lab, v)
    async with client(lab) as cl:
        await call(lab, cl, "ux-live")
    await u.reload()
    await u.nav(3)

    async def pick(v):
        row = u.rows.filter(has=u.p.get_by_text("V" + str(v), exact=True))
        await button(row, "查看内容").click()

    async def selected():
        await expect(u.dialog).to_be_visible()
        title = await u.dialog.locator("h2").inner_text()
        body = json.loads(await u.dialog.locator("pre").inner_text())
        lab.event(
            "selection",
            last=2,
            title=title,
            version=body["version"],
            types=[g["subjectType"] for g in body["grants"]],
        )
        return title, body

    async def old(h):
        await pick(1)
        await asyncio.wait_for(h.received.wait(), 6)
        assert h.code == 200

    async def settle():
        await u.p.wait_for_function(
            "performance.getEntriesByType('resource').some(r=>r.name.endsWith('/policy/versions/1'))"
        )
        await u.p.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))"
        )
        await u.p.evaluate("performance.clearResourceTimings()")

    async with delay(u, "policy/versions/1") as h:
        await old(h)
        await pick(2)
        first = await selected()
    await settle()
    last = await selected()
    await u.shot("history")
    assert (
        last == first
        and last[0] == "历史版本 V2"
        and last[1] == await lab.admin("/policy/versions/2")
    )
    await button(u.dialog, "复制为新草稿").click()
    await expect(button(u.p, "提交审核")).to_be_visible()
    draft = await lab.admin("/policy/draft")
    assert draft["workflow"] == "DRAFT" and all(
        draft["config"][k] == last[1][k] for k in ("assets", "grants")
    )
    assert not await button(u.p, "发布已审核策略").count()
    lab.event("copy", version=2, revision=draft["revision"], review=draft["workflow"])
    for case in ("close", "refresh", "identity", "failure"):
        await u.nav(3)
        async with delay(u, "policy/versions/1") as h:
            await old(h)
            if case == "close":
                await pick(2)
                await button(u.dialog, "关闭").click()
            if case == "refresh":
                await u.reload()
            if case == "identity":
                await u.login("research-READER")
            if case == "failure":
                await u.p.route(
                    "**/policy/versions/2",
                    lambda route: route.fulfill(status=503, body="{}"),
                    times=1,
                )
                await pick(2)
                await expect(u.p.get_by_role("alert").first).to_be_visible()
        await settle()
        await expect(u.dialog).to_have_count(0)
        if case == "identity":
            await u.login()
        lab.event("discarded", case=case)
    from f_tabs import tabs

    await tabs(u)
