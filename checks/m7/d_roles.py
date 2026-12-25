"""D-T01, D-T02, D-T04: independent browser contexts and native visibility events."""

import json
import os
from pathlib import Path

from playwright.async_api import expect
from d_web import button
from d_platform import call, effective
from host import J, P, command, environment
from joint import client

EDITOR = "research-EDITOR"
REVIEWER = "research-REVIEWER"


async def prepare(u, role):
    await u.login(role)
    await u.nav(3)


async def note(u):
    await u.p.get_by_placeholder("审核意见，请勿输入敏感信息").fill("同意")


async def roles(u):
    lab = u.lab
    await u.action("同步 Nacos 资产")
    await u.owner(J, "research")
    await u.owner(P, "customer")
    await u.owner(P, "research")
    await u.owner(P, "customer")
    await u.login(REVIEWER)
    await u.tool(J, "审核通过")
    await u.login(EDITOR)
    await u.tool(J, "上架至草稿")
    await u.tool(J, "曝光至草稿")
    await u.grant(J, "USER", "buyer")
    duplicate = await u.grant(J, "USER", "buyer", code=422)
    assert duplicate["error"] == "INVALID_INPUT"
    await u.shot("duplicate")
    await button(u.dialog, "关闭").click()
    await u.reload()
    second = await lab.new()
    for i, action in enumerate(["提交审核", "通过", "发布已审核策略"], 3):
        await prepare(second, EDITOR if i == 3 else REVIEWER)
        if i == 4:
            await note(second)
        saved = await u.grant(J, "USER", "buyer", edit=True)
        assert saved["revision"] == i + 1 and saved["workflow"] == "DRAFT"
        assert (await second.action(action, 409))["error"] == "STALE_REVISION"
        await expect(second.p.locator("article > .alert")).to_contain_text("重新加载")
        await second.shot("stale-" + str(i))
        await u.nav(3)
        assert (await u.action("提交审核"))["workflow"] == "PENDING_REVIEW"
        if i > 3:
            await prepare(second, REVIEWER)
            await note(second)
            await second.action("通过")
    await prepare(u, REVIEWER)
    for actor in [second, u]:
        assert (await actor.action("发布已审核策略"))["version"] == 1
    await effective(lab, 1)
    await second.p.close()
    async with client(lab) as cl:
        success = await call(lab, cl, "roles-live")
    await u.login()
    await u.nav(4)
    p = u.p
    for kind in ["DRAFT", "REVIEW"]:
        await expect(button(p, "查询")).to_be_enabled()
        await p.locator("form select").nth(1).select_option(kind)
        await button(p, "查询").click()
        await expect(button(p, "查询")).to_be_enabled()
        await expect(u.rows.first).to_be_visible()
        await button(u.rows.first, "详情").click()
        await u.shot("events-" + kind.lower())
        await button(u.dialog, "关闭").click()
    await prepare(u, "customer-READER")
    await button(p, "查看内容").click()
    await expect(u.dialog).not_to_contain_text("buyer")
    await u.shot("scoped-history")
    await button(u.dialog, "关闭").click()
    await u.nav(4)
    await button(p, "工具调用").click()
    await expect(button(p, "查询")).to_be_enabled()
    await p.get_by_label("traceId", exact=True).fill(success["trace_id"])
    await button(p, "查询").click()
    await expect(button(p, "查询")).to_be_enabled()
    await expect(u.rows).to_have_count(0)
    await u.shot("scoped-trace")
    out = lab.dir / "tabs.log"
    await command(
        ["node", Path(__file__).with_name("d_tabs.mjs")],
        lab.dir,
        out,
        env={
            **environment(),
            "M7_BROWSER": os.environ["M7_BROWSER"],
            "D_TEST_READER": lab.keys[lab.staff["research-READER"]],
        },
        timeout=70,
    )
    data = json.loads(out.read_text("utf8"))
    assert data["state"] == "已生效" and data["events"] == ["hidden", "visible"]
    lab.event("visibility", **data)
