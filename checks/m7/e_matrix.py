"""E-X01..10 on isolated real order deployments, with separate counted probes."""

from cases import PAIR, definition, full, start, state, logs, technical
from d_platform import choose
from host import J, P, N, until, text
from joint import (
    USER,
    NO,
    OFF,
    DATA,
    INVALID,
    URL,
    client,
    check,
    change,
    recover,
    replay,
    platform,
    lost_response,
    replace,
    status,
)


async def route(lab):
    if lab.name in ("aj", "ap", "xj", "xp"):
        return await orders(lab)
    if lab.name in ("ajfault", "apfault", "xjfault", "xpfault"):
        from e_fault import errors

        return await errors(lab)
    if lab.name == "outage":
        from e_outage import cycles

        return await cycles(lab)
    from e_storage import storage

    await storage(lab)


async def orders(lab):
    s = J if lab.name.endswith("j") else P
    choose(lab, s)
    await platform(lab)
    async with client(lab) as cl:
        await check(lab, cl, "cold", NO)
        await change(lab, "first", [USER])
        await check(lab, cl, "baseline")
        for name, h in [
            ("missing", {}),
            (
                "invalid",
                {
                    "Authorization": "Bearer " + lab.canary["credential"],
                    "X-Mercury-Identity": lab.canary["identity"],
                    "X-Mercury-Key": lab.canary["key"],
                },
            ),
        ]:
            r = await lab.http.post(
                URL, headers=h, json={"jsonrpc": "2.0", "method": "initialize", "id": 1}
            )
            trace = r.headers["X-Mercury-Trace-Id"]
            assert (
                r.status_code == 401
                and not any(logs(lab, trace))
                and trace not in text(lab.jobs["gateway"][3])
            )
            assert all(v not in r.text for v in lab.canary.values())
            lab.event("auth", caseId=name, traceId=trace, http=r.status_code)
        await check(lab, cl, "auth-back")
        for user in ("order-peer", "order-other"):
            await replay(lab, cl[2], user, 404)
    async with client(lab) as cl:
        await check(lab, cl, "session-back")
        for name, args in [
            ("missing", {}),
            ("type", {"orderId": 42}),
            ("extra", {"orderId": "DEMO-1", "extra": lab.canary["argument"]}),
        ]:
            await check(lab, cl, name, INVALID, args)
        await check(lab, cl, "params-back")
        await check(lab, cl, "scope", DATA, {"orderId": lab.canary["argument"]})
        await check(lab, cl, "scope-back")
        before = await technical(lab, s)
        for name, opts, expected in [
            ("delist", {"published": False}, OFF),
            ("hidden", {"exposure": False}, NO),
            ("revoked", {}, NO),
        ]:
            await change(lab, name, [] if name == "revoked" else [USER], **opts)
            assert before == await technical(lab, s)
            await check(lab, cl, name, expected)
            await change(lab, name + "-back", [USER])
            await check(lab, cl, name + "-back")
        lab.event("unchanged", definition=before)
        await lab.stop(s)
        await state(lab, s, [])
        assert await definition(lab, s)
        await check(lab, cl, "unhealthy", OFF)
        start(lab, s)
        await lab.ready(s)
        await state(lab, s, [PAIR[s]])
        await check(lab, cl, "healthy")
        other = P if s == J else J
        start(lab, other)
        await lab.ready(other)
        await state(lab, other, [PAIR[other]])
        await lab.stop(s)
        await state(lab, s, [])
        info = await definition(lab, s)
        r = await lab.http.delete(
            N + "/ai/mcp",
            params=dict(namespaceId="public", mcpId=info["id"], mcpName=s),
        )
        assert r.status_code == 200 and r.json()["code"] == 0

        async def gone():
            return not await definition(lab, s) and not any(
                r["gatewayToolName"] == full(s) for r in await lab.catalog()
            )

        await until(gone, 45)
        await state(lab, other, [PAIR[other]])
        await check(lab, cl, "missing-definition", OFF)
        start(lab, s)
        await lab.ready(s)
        await state(lab, s, [PAIR[s]])
        await check(lab, cl, "definition-back")
        await lab.stop(other)
    await recover(lab)
    if lab.mode == "XINGYUN":
        data = (lab.dir / "policy.yml").read_bytes()
        replace(lab, b"{")

        async def bad():
            r = await status(lab)
            return r if r["lastFailure"] else None

        invalid = await until(bad, 10)
        assert invalid["effective"]
        lab.event("invalid-yaml", reason=invalid["lastFailure"])
        replace(lab, data)
        if s == P:
            await lost_response(lab)
