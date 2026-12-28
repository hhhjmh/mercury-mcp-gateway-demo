"""Real Chrome UI interactions. No storage seeding, API shortcuts or screenshot rewriting."""

import asyncio
import os
import re
import time
import uuid
from pathlib import Path

import psutil
from playwright.async_api import async_playwright, expect
from cases import PAIR, Q, full, start, state, technical
from d_platform import call, choose, effective
from host import J, P, ROOT, elapsed, environment, listeners, until
from joint import NO, OFF, DATA, client, status

URL = "http://127.0.0.1:5173/"
NAV = ["服务管理", "工具管理", "权限管理", "策略管理", "审计管理"]


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


class Desk:
    def __init__(self, lab, tab):
        self.lab = lab
        self.p = tab
        self.dialog = tab.get_by_role("dialog")
        self.rows = tab.locator("tbody tr")
        self.bar = tab.locator(".status")
        self.role = None
        tab.set_default_timeout(7000)
        tab.on("dialog", lambda d: d.accept())
        tab.on("pageerror", lambda e: lab.errors.append(type(e).__name__))

    async def login(self, role="platform"):
        if await self.p.locator("header").count():
            await button(self.p, "退出").click()
        field = self.p.locator("input[type=password]")
        await expect(field).to_have_value("")
        await field.fill(self.lab.keys[self.lab.staff[role]])
        await button(self.p, "进入控制台").click()
        await expect(self.p.locator("header b")).to_have_text(role)
        self.role = role
        self.lab.event("login", role=role)

    async def nav(self, index):
        await button(self.p, NAV[index]).click()
        await expect(self.p.locator("article h1")).to_have_text(NAV[index])

    async def shot(self, name):
        assert not await self.p.locator("input[type=password]").count()
        body = await self.p.locator("body").inner_text()
        assert not any(value in body for value in self.lab.keys.values())
        assert not re.search(r"Bearer |BEGIN PRIVATE KEY|eyJ[\w-]+\.", body)
        assert await self.p.evaluate(
            "document.documentElement.scrollWidth <= innerWidth"
        )
        await self.p.screenshot(
            path=self.lab.dir / (name + ".png"), full_page=True, animations="disabled"
        )
        self.lab.event(
            "screen",
            name=name,
            role=self.role,
            viewport=self.p.viewport_size,
            page=await self.p.locator("article h1").inner_text(),
            state=await self.bar.inner_text(),
        )

    async def action(self, name, code=200, scope=None):
        def match(r):
            return (
                "/api/admin/" in r.url
                and r.request.method in ("POST", "PUT")
                and "/audits/" not in r.url
            )

        async with self.p.expect_response(match, timeout=22000) as got:
            await button(scope or self.p, name).click()
        r = await got.value
        await expect(button(self.p, "重新加载")).to_be_enabled(timeout=23000)
        data = await r.json()
        self.lab.event(
            "ui",
            action=name,
            role=self.role,
            path=r.url.split("/api/admin/")[1],
            expected=code,
            http=r.status,
            revision=data.get("revision"),
            workflow=data.get("workflow"),
            version=data.get("version"),
            reason=data.get("error"),
        )
        assert r.status == code, (name, code, r.status, data.get("error"))
        if code == 200:
            await expect(self.p.locator("article > .success")).to_be_visible()
        else:
            await expect(self.p.locator("article > .alert")).to_be_visible()
        return data

    async def reload(self):
        async with self.p.expect_response("**/api/admin/me"):
            await button(self.p, "重新加载").click()
        await expect(button(self.p, "重新加载")).to_be_enabled(timeout=23000)

    async def owner(self, s, dep, code=200, shot=None):
        await self.nav(0)
        await self.p.get_by_placeholder("搜索服务、部门或负责人").fill(s)
        row = self.rows.filter(has=self.p.get_by_text(s, exact=True))
        await button(row, "详情与归属").click()
        await self.dialog.locator("select").select_option(dep)
        await self.dialog.locator("input").fill("owner-" + dep)
        if shot:
            await self.shot(shot)
        return await self.action("保存归属", code)

    async def tool(self, s, action=None, code=200, shot=None):
        await self.nav(1)
        await self.p.locator(".filters select").first.select_option(s)
        await self.p.get_by_placeholder("搜索工具名").fill(Q)
        await expect(self.rows).to_have_count(1)
        await button(self.p, "详情与治理").click()
        await expect(self.dialog).to_contain_text(full(s))
        if shot:
            blocks = await self.dialog.locator("pre").all_text_contents()
            assert (
                len(blocks) == 2 and "orderId" in blocks[0] and "source" in blocks[1]
            ), (s, [len(b) for b in blocks])
            await self.shot(shot)
        if action:
            return await self.action(action, code)
        await button(self.dialog, "关闭").click()

    async def grants(self, s):
        await self.nav(2)
        sel = self.p.locator(".filters select")
        await sel.nth(0).select_option(s)
        await sel.nth(1).select_option(full(s))
        await expect(sel.nth(1)).to_have_value(full(s))

    async def grant(
        self, s, kind, subject="", enabled=True, edit=False, shot=None, code=200
    ):
        await self.grants(s)
        if edit:
            await button(self.rows.filter(has_text=subject), "编辑").click()
        else:
            await button(self.p, "新增授权").click()
        dlg = self.dialog
        await dlg.get_by_label("调用应用").fill("order-demo")
        await dlg.locator("select").select_option(kind)
        if kind != "APPLICATION":
            await dlg.get_by_label("主体标识").fill(subject)
        times = dlg.locator("input[type=datetime-local]")
        await times.nth(0).fill("2020-01-01T00:00")
        await times.nth(1).fill("2019-01-01T00:00")
        await expect(button(dlg, "保存到草稿")).to_be_disabled()
        await times.nth(1).fill("2099-01-01T00:00")
        await dlg.locator("input[type=checkbox]").set_checked(enabled)
        if shot:
            await self.shot(shot)
        return await self.action("保存到草稿", code)

    async def remove(self, s, subject):
        await self.grants(s)
        return await self.action(
            "撤销", scope=self.rows.filter(has=self.p.get_by_text(subject, exact=True))
        )

    async def flow(self, v, hold=False):
        await self.nav(3)
        draft = await self.action("提交审核")
        assert draft["workflow"] == "PENDING_REVIEW"
        await self.p.get_by_placeholder("审核意见，请勿输入敏感信息").fill("复核通过")
        assert (await self.action("通过"))["workflow"] == "APPROVED"
        if hold:
            self.lab.hold = (await status(self.lab))["validator"]
        assert (await self.action("发布已审核策略"))["version"] == v
        if hold:
            await expect(self.bar).to_have_text("等待同步")
            await self.shot("waiting")
            self.lab.hold = None
        await effective(self.lab, v)
        await self.reload()
        await expect(self.bar).to_have_text("已生效")
        await expect(self.p.locator("dl")).to_contain_text("V" + str(v) + " ·")
        self.lab.event("release", revision=draft["revision"], version=v)


async def browser(lab):
    stop = lab.dir / "vite.stop"
    assert 5173 not in listeners()
    lab.errors = []
    start_time = time.monotonic()
    with (lab.dir / "vite.log").open("wb") as out:
        node = psutil.Popen(
            ["node", Path(__file__).with_name("d_vite.mjs"), stop],
            cwd=ROOT / "admin-web",
            stdout=out,
            stderr=out,
            env={**environment(), "MERCURY_ADMIN_WEB_PROXY": "http://127.0.0.1:18105"}
            if lab.name in ("guard","ux")
            else environment(),
            creationflags=0x08000000,
        )
        try:

            async def up():
                assert node.poll() is None
                return (
                    listeners().get(5173) == node.pid
                    and (await lab.http.get(URL)).status_code == 200
                )

            await until(up, 20, "vite")
            lab.event("vite", pid=node.pid, created=node.create_time(), port=5173)
            async with async_playwright() as pw:
                app = await pw.chromium.launch(
                    executable_path=os.environ.get("M7_BROWSER"),
                    headless=True,
                    args=[
                        "--disable-background-networking",
                        "--disable-component-update",
                        "--no-first-run",
                    ],
                )
                try:
                    lab.event(
                        "chrome",
                        version=app.version,
                        children=[
                            dict(pid=p.pid, created=p.create_time())
                            for p in psutil.Process().children(recursive=True)
                            if p.name().lower()
                            in ("chrome.exe", "msedge.exe", "node.exe")
                        ],
                    )

                    async def new(width=1366, height=768):
                        page = await app.new_page(
                            viewport=dict(width=width, height=height), locale="zh-CN"
                        )
                        u = Desk(lab, page)
                        await page.goto(URL)
                        return u

                    lab.new = new
                    u = await new(1920, 1080)
                    await u.login()
                    if lab.name == "desk":
                        await workflow(u)
                    elif lab.name == "roles":
                        from d_roles import roles

                        await roles(u)
                    elif lab.name == "ux":
                        from f_ui import test
                        await test(u)
                    else:
                        assert lab.name == "guard"
                        from d_delay import guard

                        await guard(u)
                    assert not lab.errors, lab.errors
                finally:
                    await app.close()
        finally:
            stop.touch()
            try:
                code = await asyncio.to_thread(node.wait, 10)
            except psutil.TimeoutExpired:
                node.terminate()
                node.wait(10)
                raise
            lab.event(
                "web-exit",
                code=code,
                pageErrors=lab.errors,
                elapsedMs=elapsed(start_time),
            )
            assert code == 0 and 5173 not in listeners()


async def workflow(u):
    lab = u.lab
    await expect(u.p.locator(".empty")).to_be_visible()
    for i in range(1, 4):
        await u.nav(i)
        await expect(u.p.locator(".empty").first).to_have_text("暂无符合条件的记录")
    # Sign-in and current reads may already be audited. Never count the
    # transient loading placeholder as a verified empty result.
    await u.nav(4)
    query = button(u.p, "查询")
    await expect(query).to_be_enabled()
    await u.p.get_by_placeholder("requestId", exact=True).fill(str(uuid.uuid4()))
    async with u.p.expect_response(
        lambda r: r.url.endswith("/audits/management") and r.request.method == "POST"
    ) as pending:
        await query.click()
    response = await pending.value
    assert response.status == 200 and (await response.json())["items"] == []
    await expect(query).to_be_enabled()
    await expect(u.rows).to_have_count(0)
    await expect(u.p.locator(".empty")).to_have_text("暂无符合条件的记录")
    lab.event("empty-audit", http=response.status, rows=0)
    await u.nav(0)
    for _ in range(2):
        assert (await u.action("同步 Nacos 资产"))["count"] == 2
        await expect(u.rows).to_have_count(2)
    await u.shot("services")
    for s, dep in ((J, "research"), (P, "customer")):
        await u.owner(s, dep, shot="owner" if s == J else None)
    await u.tool(J, "拒绝", shot="schema-java")
    await u.tool(J, "审核通过", shot="review")
    await u.tool(P, "审核通过", shot="schema-python")
    await permissions(u)
    await u.login()
    before = {s: await technical(lab, s) for s in PAIR}
    async with client(lab) as cl:
        await call(lab, cl, "initial", NO)
        second = await lab.new()
        await second.login()
        await second.tool(J)
        await button(second.p, "详情与治理").click()
        await u.tool(J, "上架至草稿")
        conflict = await second.action("曝光至草稿", 409)
        assert conflict["error"] == "STALE_REVISION"
        await expect(second.dialog).to_contain_text("重新加载")
        await second.shot("conflict")
        await button(second.dialog, "关闭").click()
        await second.reload()
        await second.p.close()
        await u.tool(J, "曝光至草稿", shot="listing")
        await u.grant(J, "USER", "buyer", shot="grant")
        for kind, subject in (
            ("DEPARTMENT", "orders"),
            ("ROLE", "reader"),
            ("APPLICATION", ""),
        ):
            await u.grant(J, kind, subject, False)
        await expect(u.rows).to_have_count(4)
        await u.shot("subjects")
        await u.grant(J, "ROLE", "reader", True, edit=True)
        await u.grant(J, "ROLE", "reader", False, edit=True)
        for who in ("orders", "reader"):
            await u.remove(J, who)
        await u.action("撤销", scope=u.rows.filter(has_text="纯应用"))
        await u.nav(3)
        await u.shot("draft")
        await u.action("提交审核")
        await u.p.get_by_placeholder("审核意见，请勿输入敏感信息").fill("请补充说明")
        assert (await u.action("拒绝"))["workflow"] == "REJECTED"
        await u.shot("rejected")
        await u.grant(J, "USER", "buyer", True, edit=True)
        await u.nav(3)
        await u.action("提交审核")
        await u.p.get_by_placeholder("审核意见，请勿输入敏感信息").fill("同意")
        await u.action("通过")
        await u.shot("approved")
        await u.grant(J, "USER", "buyer", True, edit=True)
        await u.nav(3)
        assert not await button(u.p, "发布已审核策略").count()
        await u.flow(1)
        await u.shot("effective")
        await button(u.p, "查看内容").click()
        await expect(u.dialog).to_contain_text("order-demo")
        await button(u.dialog, "关闭").click()
        success = await call(lab, cl, "java-live")
        await audit_ui(u, success, True)
        await u.remove(J, "buyer")
        await call(lab, cl, "draft-only")
        await u.flow(2, hold=True)
        reject = await call(lab, cl, "java-revoked", NO)
        await u.shot("revoked")
        await audit_ui(u, reject, False)
        await u.grant(J, "USER", "buyer")
        await u.flow(3)
        await call(lab, cl, "java-restored")
        await u.tool(J, "隐藏至草稿")
        await u.flow(4)
        await call(lab, cl, "java-hidden", NO)
        await u.tool(J, "曝光至草稿")
        await u.tool(J, "下架至草稿")
        await u.flow(5)
        await call(lab, cl, "java-unlisted", OFF)
        await u.tool(J, "上架至草稿")
        await u.flow(6)
        for s in PAIR:
            assert await technical(lab, s) == before[s]
        lab.event("unchanged", definitions=before)
        await lab.stop(J)
        await state(lab, J, [])
        await u.nav(0)
        await u.action("同步 Nacos 资产")
        await u.shot("offline")
        await call(lab, cl, "java-offline", OFF)
        start(lab, J)
        await lab.ready(J)
        await state(lab, J, [PAIR[J]])
        await u.action("同步 Nacos 资产")
        await call(lab, cl, "java-back")
        await u.owner(J, "customer", 409)
        await button(u.dialog, "关闭").click()
        await u.remove(J, "buyer")
        await u.tool(J, "下架至草稿")
        await u.tool(J, "隐藏至草稿")
        await u.owner(J, "customer", 409)
        await button(u.dialog, "关闭").click()
        await u.flow(7)
        await call(lab, cl, "java-transfer", NO)
        await u.owner(J, "customer")
        await u.tool(J, "审核通过", shot="transfer-review")
        await call(lab, cl, "after-transfer", NO)
        choose(lab, P)
        await u.tool(P, "上架至草稿")
        await u.tool(P, "曝光至草稿")
        await u.grant(P, "DEPARTMENT", "orders")
        await u.flow(8)
        success = await call(lab, cl, "python-live")
        await call(lab, cl, "python-scope", DATA, {"orderId": "DEMO-2"})
        await audit_ui(u, success, True)
        await u.remove(P, "orders")
        await u.flow(9)
        reject = await call(lab, cl, "python-revoked", NO)
        await audit_ui(u, reject, False)
        await u.tool(P, "下架至草稿")
        await u.flow(10)
        await u.tool(P, "隐藏至草稿")
        await u.flow(11)
        await call(lab, cl, "python-unlisted", NO)
    await pages(u)


async def permissions(u):
    for role in (
        "research-READER",
        "research-EDITOR",
        "research-REVIEWER",
        "customer-READER",
    ):
        await u.login(role)
        s = P if role.startswith("customer") else J
        await expect(u.rows).to_have_count(1)
        await expect(u.rows).to_contain_text(s)
        assert not await button(u.p, "同步 Nacos 资产").count()
        await u.nav(1)
        await u.p.get_by_placeholder("搜索工具名").fill(Q)
        await button(u.p, "详情与治理").click()
        assert bool(await button(u.dialog, "审核通过").count()) == role.endswith(
            "REVIEWER"
        )
        assert bool(await button(u.dialog, "上架至草稿").count()) == role.endswith(
            "EDITOR"
        )
        await u.shot(role)
        await button(u.dialog, "关闭").click()
        await u.grants(s)
        assert bool(await button(u.p, "新增授权").count()) == role.endswith("EDITOR")
        await u.nav(4)
        await expect(button(u.p, "工具调用")).to_be_enabled()
        assert (P if s == J else "mercury-orders\n") not in await u.p.locator(
            "tbody"
        ).inner_text()
    await u.p.reload()
    await expect(u.p.locator("input[type=password]")).to_have_value("")


async def audit_ui(u, event, allowed):
    await u.nav(4)
    tab = u.p
    await button(tab, "工具调用").click()
    await expect(button(tab, "查询")).to_be_enabled()
    form = tab.locator("form")
    await form.locator("select").first.select_option(event["server_id"])
    await tab.get_by_placeholder("tool", exact=True).fill(Q)
    for k, v in (
        ("traceId", event["trace_id"]),
        ("脱敏主体", event["subject_ref"]),
        ("调用应用", event["application"]),
    ):
        await tab.get_by_label(k, exact=True).fill(v)
    await button(tab, "查询").click()
    await expect(button(tab, "查询")).to_be_enabled()
    await expect(u.rows).to_have_count(3 if allowed else 1)
    await button(u.rows.filter(has_text=event["stage"]), "详情").click()
    await expect(u.dialog).to_contain_text(event["request_id"])
    await expect(u.dialog).to_contain_text(event["trace_id"])
    await u.shot(("success-" if allowed else "denied-") + event["server_id"])
    await button(u.dialog, "按 requestId 查看关联事件").click()
    await expect(button(tab, "查询")).to_be_enabled()
    await expect(u.rows).to_have_count(3 if allowed else 1)
    await button(tab, "管理操作").click()
    await expect(button(tab, "查询")).to_be_enabled()
    await form.locator("select").first.select_option(event["server_id"])
    await form.locator("select").nth(1).select_option("RELEASE")
    await tab.get_by_placeholder("operation").fill(
        "GRANT_ADD" if allowed else "GRANT_REVOKE"
    )
    await tab.get_by_placeholder("version").fill(str(event["policy_version"]))
    r = next(e for e in reversed(u.lab.history) if e["event"] == "release")
    await tab.get_by_label("草稿修订").fill(str(r["revision"]))
    await button(tab, "查询").click()
    await expect(button(tab, "查询")).to_be_enabled()
    await expect(u.rows).to_have_count(1)
    await button(u.rows, "详情").click()
    await expect(u.dialog).to_contain_text("审核人 platform · 发布人 platform")
    if event["server_id"] == J:
        await expect(u.dialog).to_contain_text(event["subject_ref"])
    await u.shot(("add-" if allowed else "revoke-") + event["server_id"])
    await button(u.dialog, "关闭").click()


async def pages(u):
    from mercury_mcp import ServerConfig
    from mercury_mcp.registry import publish
    from mcp.types import Tool

    lab = u.lab
    await u.nav(3)
    await button(u.p, "下一页").last.click()
    await expect(u.p.locator("table").last.locator("tbody tr")).to_have_count(1)
    await u.shot("history-page2")
    await u.nav(4)
    await button(u.p, "下一页").click()
    await expect(button(u.p, "上一页")).to_be_enabled()
    await u.shot("audit-page2")
    await button(u.p, "上一页").click()
    for i in range(10):
        name = "zfixture" + str(i)
        await publish(
            lab.http,
            ServerConfig(name=name, port=18106),
            [
                Tool(
                    name="checkOrderWithAnExtendedNameForDesktopReview",
                    description="仅用于技术目录分页",
                    inputSchema={
                        "type": "object",
                        "properties": {"description": {"type": "string"}},
                    },
                )
            ],
        )
    await u.nav(0)
    assert (await u.action("同步 Nacos 资产"))["count"] == 12
    for page, count in [(0, 2), (1, 4)]:
        await u.nav(page)
        await expect(u.rows).to_have_count(10)
        await button(u.p, "下一页").click()
        await expect(u.rows).to_have_count(count)
        await u.shot("grid-page2-" + str(page))
        await u.p.locator(".filters input").fill("no-such-item")
        await expect(u.rows).to_have_count(0)
        await u.p.locator(".filters input").fill("zfixture" if not page else "Extended")
        await expect(u.rows).to_have_count(10)
    await button(u.p, "详情与治理").first.click()
    await u.shot("long-schema")
    await button(u.dialog, "关闭").click()
    await u.grants(J)
    for i in range(11):
        await u.grant(J, "USER", "visitor" + str(i), False)
    await button(u.p, "下一页").click()
    await expect(u.rows).to_have_count(1)
    await u.shot("grants-page2")
    await u.p.set_viewport_size(dict(width=1366, height=768))
    for idx in range(5):
        await u.nav(idx)
        if idx == 4:
            await expect(button(u.p, "查询")).to_be_enabled()
        await u.shot("desktop-" + str(idx))
    lab.event("pagination", servers=12, tools=14, grants=11, versions=11, auditPage=2)
