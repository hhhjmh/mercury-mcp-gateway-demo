"""M6-B HTTP assertions for the isolated M7 harness."""


def ok(response):
    assert response.status_code == 200, (response.request.url.path, response.status_code)
    return response.json()


def publish(editor, reviewer, revision, publisher=None):
    publisher = publisher or reviewer
    q = {"draftRevision": revision}
    ok(editor.post("/api/admin/policy/submit", params=q))
    ok(reviewer.post("/api/admin/policy/review", params=q, json={"approved": True, "note": "复核通过"}))
    path = "/api/admin/policy/publish"
    first = ok(publisher.post(path, params=q))
    assert ok(publisher.post(path, params=q)) == first
    if publisher is not reviewer:
        # Repeat using the scoped reviewer too, verifying that only that department is returned.
        retry = ok(reviewer.post(path, params=q))
        assert retry["version"] == first["version"]
        assert retry == ok(reviewer.get("/api/admin/policy/current"))
    return first["version"]


def scope_and_revision(platform, editor, reviewer, other, patch):
    policy = "/api/admin/policy/"
    root = "/api/admin"
    asset = patch["assets"][0]["asset"]
    path = f"{root}/tools/{asset['serverId']}/{asset['originalToolName']}/review"
    assert other.post(path, json={"approved": True}).status_code == 403
    assert other.get(root + "/tools", params={"server": asset["serverId"]}).status_code == 403
    before = ok(platform.get(policy + "current"))
    r = ok(editor.get(policy + "draft"))["revision"]

    def save(client, revision):
        return client.put(policy + "tool", params={"expectedRevision": revision}, json=patch)

    assert save(other, r).status_code == 403
    new = ok(save(editor, r))["revision"]
    assert new == r + 1 and save(editor, r).status_code == 409
    assert ok(platform.get(policy + "current")) == before
    for action in ("submit", "review", "publish"):
        response = (editor if action == "submit" else reviewer).post(
            policy + action, params={"draftRevision": r}, json={"approved": True, "note": "过期修订"}
        )
        assert response.status_code == 409
    q = {"draftRevision": new}
    ok(editor.post(policy + "submit", params=q))
    assert (
        other.post(policy + "review", params=q, json={"approved": True, "note": "跨部门"}).status_code
        == 403
    )
    ok(reviewer.post(policy + "review", params=q, json={"approved": True, "note": "通过"}))
    assert other.post(policy + "publish", params=q).status_code == 403
    changed = ok(save(editor, new))
    assert changed["workflow"] == "DRAFT"
    assert (
        reviewer.post(policy + "publish", params={"draftRevision": changed["revision"]}).status_code
        == 409
    )
    rejected = {"draftRevision": changed["revision"]}
    ok(editor.post(policy + "submit", params=rejected))
    ok(reviewer.post(policy + "review", params=rejected, json={"approved": False, "note": "退回"}))
    assert reviewer.post(policy + "publish", params=rejected).status_code == 409
    assert ok(platform.get(policy + "current")) == before
    assert not management(platform, eventKind="RELEASE", revision=changed["revision"])
    final = ok(save(editor, changed["revision"]))["revision"]
    version = publish(editor, reviewer, final, platform)
    after = ok(platform.get(policy + "current"))
    assert version == after["version"] == before["version"] + 1
    for key in ("assets", "grants"):

        def preserved(doc):
            return [item for item in doc[key] if item["asset"] != asset]

        assert preserved(before) == preserved(after)
    return version


def management(client, **filters):
    page = ok(client.post("/api/admin/audits/management", json=filters))
    assert not page["more"], "Narrow the fixture query to avoid partial evidence"
    return page["items"]


def release(client, version, revision, op, app, subject, reviewer, server):
    matches = management(
        client,
        eventKind="RELEASE",
        version=version,
        revision=revision,
        operation=op,
        server=server,
        tool="queryOrder",
        application=app,
        subjectType="USER",
        subjectRef=subject,
    )
    assert len(matches) == 1
    event = matches[0]
    assert (event["environment"], event["ns"], event["server_id"], event["tool_name"]) == (
        "local",
        "public",
        server,
        "queryOrder",
    )
    assert (event["application"], event["subject_type"], event["subject_ref"]) == (app, "USER", subject)
    assert event["key_id"] != "UNAVAILABLE" and event["recorded_at"]
    assert (event["previous_version"], event["policy_version"], event["revision"]) == (
        version - 1,
        version,
        revision,
    )
    assert event["reviewer"] == reviewer and event["publisher"] == event["actor"] == "platform"
    approved = management(client, operation="APPROVED", revision=revision, eventKind="REVIEW")
    published = management(
        client, operation="PUBLISHED", version=version, revision=revision, eventKind="REVIEW"
    )
    assert len(approved) == len(published) == 1
    assert approved[0]["actor"] == event["reviewer"] and approved[0]["outcome"] == "SUCCESS"
    assert (
        published[0]["actor"] == event["publisher"]
        and published[0]["request_id"] == event["request_id"]
    )
    return event


def transient_grant(client, asset):
    # Three revisions, no publication. The temporary subject must not appear in the release.
    grant = dict(
        asset=asset,
        application="temporary",
        subjectId="temporary",
        subjectType="APPLICATION",
        enabled=True,
    )
    for index, (rules, operation) in enumerate(
        [([grant], "GRANT_ADD"), ([{**grant, "enabled": False}], "GRANT_EDIT"), ([], "GRANT_REVOKE")]
    ):
        doc = dict(
            schemaVersion=2,
            version=1,
            assets=[dict(asset=asset, published=False, exposure=False)],
            grants=rules,
        )
        draft = ok(client.put("/api/admin/policy/draft", params={"expectedRevision": index}, json=doc))
        assert draft["revision"] == index + 1
        assert (
            len(
                management(
                    client,
                    eventKind="DRAFT",
                    revision=index + 1,
                    operation=operation,
                    server=asset["serverId"],
                    tool=asset["originalToolName"],
                )
            )
            == 1
        )
        assert client.get("/api/admin/policy/current").status_code == 404
