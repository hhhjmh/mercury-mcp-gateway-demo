"""M6-B HTTP assertions for the isolated M7 harness."""


def ok(response):
    assert response.status_code == 200, (response.request.url.path, response.status_code)
    return response.json()


def publish(editor, reviewer, revision):
    q = {"draftRevision": revision}
    ok(editor.post("/api/admin/policy/submit", params=q))
    ok(reviewer.post("/api/admin/policy/review", params=q, json={"approved": True, "note": "复核通过"}))
    path = "/api/admin/policy/publish"
    first = ok(reviewer.post(path, params=q))
    assert ok(reviewer.post(path, params=q)) == first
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
    version = publish(editor, reviewer, changed["revision"])
    after = ok(platform.get(policy + "current"))
    assert version == after["version"] == before["version"] + 1
    for key in ("assets", "grants"):

        def preserved(doc):
            return [item for item in doc[key] if item["asset"] != asset]

        assert preserved(before) == preserved(after)
    return version
