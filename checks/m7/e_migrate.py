"""Manual reconciliation in independent deployments. Never feed a v1 source to a live policy reader."""

import asyncio
import json
import shutil
from d_platform import choose, effective
from host import J, P, until
from cases import PAIR, Q, full, approve, start, state, technical
from joint import USER, NO, check, doc, client, change, gateway
from e_cases import entrance, management
from e_storage import request
from e_db import copy, db, digest


async def migrate(lab):
    root = lab.dir
    lab.acceptance = "E-02"
    old = root.parent / "schema/legacy.sql"

    # These files model a stopped deployment. The v1 published payload and draft disagree.
    def legacy(rev):
        return json.dumps(
            dict(
                schemaVersion=1,
                version=rev,
                servers=[
                    dict(
                        namespace="public",
                        name=s,
                        tools=[
                            dict(
                                name=Q,
                                exposure=True,
                                permission=dict(
                                    applications=["order-demo"],
                                    users=["buyer"],
                                    roles=[],
                                    departments=[],
                                ),
                            ),
                            dict(
                                name="describeStatus",
                                exposure=rev == 2,
                                permission=dict(
                                    applications=["order-demo"],
                                    users=["buyer"],
                                    roles=[],
                                    departments=[],
                                ),
                            ),
                        ],
                    )
                    for s in PAIR
                ],
            )
        )

    src = root / "v1.yml"
    src.write_text(legacy(1), "utf8")
    sql = (
        old.read_text("utf-8-sig")
        + f"""
    INSERT INTO permission_versions VALUES(1,CURRENT_TIMESTAMP,'{legacy(1)}');
    UPDATE permission_state SET draft_revision=2,draft_payload='{legacy(2)}',published_version=1,published_draft_revision=1 WHERE id=1;
    """
    )
    await db(root, root / "archive", "seed", sql=sql)
    tables = ["permission_versions", "permission_state"]
    source = root / "archive.mv.db"
    backup = copy(root, source, "backup")
    before = await db(root, backup, "before", tables)
    assert len(before["permission_versions"]) == 1 and before["permission_state"][0][
        "draft_payload"
    ] == legacy(2)
    assert before["permission_versions"][0]["payload"] == src.read_text("utf8")
    if lab.mode == "ADMIN":
        target = copy(root, source, "blocked")
        management(
            lab,
            dict(
                MERCURY_ADMIN_DB_URL="jdbc:h2:file:"
                + target.as_posix()
                + ";DB_CLOSE_ON_EXIT=FALSE"
            ),
        )
        await lab.ready("admin")
        for url in ["/policy/draft", "/policy/current"]:
            await request(lab, url, 409)
        r = await lab.http.get(
            "http://127.0.0.1:19090/internal/permissions/current",
            headers={"Authorization": "Bearer " + lab.keys["MERCURY_ADMIN_PULL_KEY"]},
        )
        assert r.status_code == 404
        await lab.stop("admin")
        checkdb = await db(root, target, "checkLegacy", tables)
        assert checkdb["permission_state"][0]["workflow"] == "LEGACY"
        assert before["permission_versions"] == checkdb["permission_versions"]
        lab.event("legacy", workflow="LEGACY", pull=404, unchanged=True)
        management(lab)
        await lab.ready("admin")
    # Avoid competing with three JVM boots during initial Python registration.
    start(lab, P)
    await lab.ready(P)

    async def registered():
        from cases import members

        return any(x["healthy"] and x["port"] == 18088 for x in await members(lab, P))

    await until(registered, 30, "initial registration")
    entrance(lab)
    start(lab, J)
    await asyncio.gather(gateway(lab), lab.ready("entrance"), lab.ready(J))
    for s, p in PAIR.items():
        await state(lab, s, [p])
    if lab.mode == "ADMIN":
        await approve(lab)
    metadata = {s: await technical(lab, s) for s in PAIR}
    assert all(v["enabled"] and v["instances"][0]["healthy"] for v in metadata.values())
    ledger = [
        ("local", "public", P, Q, "M1_OFF"),
        ("local", "public", J, Q, "CONFIRMED"),
        ("local", "public", P, "describeStatus", "DRAFT_ONLY_HIDDEN"),
        ("local", "public", J, "describeStatus", "REVOKED"),
        ("local", "other", J, Q, "CONFLICT"),
        ("other", "public", J, Q, "MISSING"),
        (None, None, None, Q, "AMBIGUOUS"),
    ]
    history = root / "history.json"
    history.write_text(json.dumps(dict(m1=ledger, nacos=metadata)), "utf8")
    for f in [history, src]:
        shutil.copyfile(f, root / (f.name + ".backup"))
    allowed = set()
    for env, ns, s, t, decision in json.loads(history.read_text("utf8"))["m1"]:
        asset = (env, ns, s, t)
        ok = decision == "CONFIRMED" and asset == ("local", "public", J, Q)
        if ok:
            allowed.add(asset)
        lab.event(
            "reconcile",
            asset=asset,
            reviewer="synthetic-platform",
            decision=decision,
            published=ok,
            exposure=ok,
            newRules=int(ok),
        )
    assert len(allowed) == 1
    async with client(lab) as cl:
        for confirm in [False, True]:
            choose(lab, J)
            data = doc(lab, [USER] if confirm else [])
            data["assets"] = []
            for s in PAIR:
                for tool in [Q, "describeStatus"]:
                    ok = confirm and ("local", "public", s, tool) in allowed
                    data["assets"].append(
                        dict(
                            asset=dict(
                                environment="local",
                                namespace="public",
                                serverId=s,
                                originalToolName=tool,
                            ),
                            published=ok,
                            exposure=ok,
                        )
                    )
            await change(lab, "confirm" if confirm else "all-closed", [], document=data)
            if lab.mode == "ADMIN":
                await effective(lab, data["version"])
            choose(lab, P)
            await check(
                lab, cl, "off-" + str(confirm), NO, visible=[full(J)] if confirm else []
            )
            choose(lab, J)
            if confirm:
                await check(lab, cl, "approved")
            else:
                await check(lab, cl, "unconfirmed", NO)
    assert {s: await technical(lab, s) for s in PAIR} == metadata
    restored = copy(root, root / "backup.mv.db", "restore")
    assert await db(root, restored, "recovered", tables) == before
    for f in [history, src]:
        fresh = root / ("restore-" + f.name)
        shutil.copyfile(root / (f.name + ".backup"), fresh)
        assert digest(f) == digest(fresh)
    lab.event(
        "restore",
        published=1,
        draft=2,
        versions=1,
        deploymentVersion=lab.version,
        schema=digest(old),
        backup=digest(source),
        yaml=digest(src),
        history=digest(history),
        databaseEqual=True,
        metadata=metadata,
    )
