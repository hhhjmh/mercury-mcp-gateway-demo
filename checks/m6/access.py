"""M6-A, isolated M7 only. Clients carry distinct bearer credentials."""


def permissions(admin, editor, reader, pull, business):
    for client in (admin, editor, reader):
        assert client.get("/api/admin/me").status_code == 200
        assert client.get("/internal/permissions/current").status_code == 401
    for client in (pull, business):
        assert client.get("/api/admin/me").status_code == 401
    for client in (editor, reader):
        assert client.post("/api/admin/policy/publish?draftRevision=0").status_code == 403
        assert client.put("/api/admin/policy/draft?expectedRevision=0", json={}).status_code == 403
    assert admin.put("/api/admin/policy/draft", json={}).status_code == 400


def isolated_history(other, server, subject):
    data = other.post(
        "/api/admin/audits/management",
        json={"server": server, "subjectRef": subject, "eventKind": "RELEASE"},
    )
    assert data.status_code == 200 and data.json()["items"] == []
    assert (
        other.post(
            "/api/admin/audits/calls", json={"server": server, "subjectRef": subject}
        ).status_code
        == 403
    )
