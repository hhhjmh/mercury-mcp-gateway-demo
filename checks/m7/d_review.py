"""M7-D offline evidence reconciliation. Never copy profiles, logs, HTTP captures or H2."""

import sys
import hashlib
import json
import re
import collections
from pathlib import Path

from review import SECRET, scan

GROUPS = {
    "legacy": {"components", "version", "transient", "legacy-call"},
    "api": {
        "race",
        "mixed",
        "independent",
        "rediscovered",
        "transfer",
        "identity",
        "old-routes",
    },
    "window": {"window", "stable-python", "reread"},
    "desk": {"release", "unchanged", "pagination"},
    "guard": {
        "poll",
        "deadline",
        "read-timeout",
        "write-timeout",
        "status-fixture",
        "restart",
        "mode",
    },
    "roles": {"visibility"},
}
CASES = {
    "api": {
        "other",
        "application",
        "mixed",
        "rules2",
        "rules3",
        "rules4",
        "stopped",
        "recovered",
        "closed",
        "transferred",
        "old-user",
        "new-user",
    },
    "window": {
        "not-yet",
        "in-window",
        "owner-change",
        "ended",
        "again",
        "withdrawn",
        "after-restart",
    },
    "desk": {
        "java-live",
        "draft-only",
        "java-revoked",
        "java-hidden",
        "java-unlisted",
        "java-offline",
        "java-back",
        "java-transfer",
        "after-transfer",
        "python-live",
        "python-scope",
        "python-revoked",
    },
    "guard": {
        "lease",
        "expired",
        "lease-back",
        "admin-down-live",
        "admin-back",
        "xingyun-independent",
        "xingyun-admin",
    },
    "roles": {"roles-live"},
}


def encode(item):
    data = (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    assert not SECRET.search(data)
    assert not re.search(
        rb'(?i)authorization|private.key|[a-z]:\\\\|password|"(sessionId|marker|validator|secret|token)"',
        data,
    )
    return data


def reconcile(name, rows, db):
    kinds = {r["event"] for r in rows}
    assert GROUPS[name] | {"database", "done"} <= kinds
    assert "failure" not in kinds
    if name in ("desk", "roles", "guard"):
        (web,) = [r for r in rows if r["event"] == "web-exit"]
        assert not web["pageErrors"] and web["code"] == 0
    events = db["management_audit"]
    versions = db["permission_versions"]
    for v in versions:
        (pub,) = [
            r
            for r in events
            if r["operation"] == "PUBLISHED"
            and r.get("policy_version") == v["version"]
            and r["outcome"] == "SUCCESS"
        ]
        (review,) = [
            r
            for r in db["policy_review"]
            if r["revision"] == pub["revision"] and r["stage"] == "APPROVED"
        ]
        for r in events:
            if r["event_kind"] == "RELEASE" and r["policy_version"] == v["version"]:
                assert (
                    r["reviewer"] == review["actor"]
                    and r["publisher"] == pub["actor"]
                    and r["request_id"] == pub["request_id"]
                )
    calls = [r for r in rows if r["event"] in ("call", "legacy-call")]
    if name != "legacy":
        assert CASES[name] <= {r["caseId"] for r in calls}
    assert len({r["traceId"] for r in calls}) == len(calls)
    assert {r["trace_id"] for r in db["call_audit"]} == {r["traceId"] for r in calls}
    counts = collections.Counter()
    for r in calls:
        hits = [h for h in db["call_audit"] if h["trace_id"] == r["traceId"]]
        (final,) = [h for h in hits if h["stage"] in ("DENIED", "COMPLETED")]
        assert {h["request_id"] for h in hits} == {r["requestId"]}
        assert final["outcome"] == r.get("actualResult", r.get("result"))
        assert int(final["policy_version"]) == int(
            r.get("policyVersion", r.get("version"))
        )
        assert r.get("downstreamExecutionCount", r.get("executions")) == int(
            final["outcome"] == "SUCCESS"
        )
        counts[final["outcome"]] += 1
    return counts


def export(base, out):
    if not __debug__:
        raise RuntimeError("Enable assertions")
    runs = []
    latest = {}
    files = {}
    scans = scan(base)
    for f in sorted(
        base.glob("*-????????/events.jsonl"), key=lambda p: p.stat().st_mtime
    ):
        run = f.parent.name
        rows = [json.loads(line) for line in f.read_text("utf8").splitlines()]
        group = rows[0]["group"]
        assert group in GROUPS and re.fullmatch(group + r"-[a-f0-9]{8}", run)
        for r in rows:
            r.pop("marker", None)
            if "validator" in r:
                r["digestRef"] = hashlib.sha256(
                    r.pop("validator").encode()
                ).hexdigest()[:16]
        files[run + ".jsonl"] = b"".join(map(encode, rows))
        (clean,) = [r for r in rows if r["event"] == "cleanup"]
        assert not clean["portsRemaining"] and not clean["errors"]
        (elapsed,) = [r for r in rows if r["event"] == "duration"]
        status = (
            "PASS"
            if rows[-1].get("status") == "PASS" and rows[-1]["event"] == "done"
            else "FAIL"
        )
        item = dict(
            run=run,
            commit=rows[0]["commit"],
            start=rows[0]["time"],
            end=rows[-1]["time"],
            wallMs=elapsed["wallMs"],
            finalizerMs=elapsed["cleanupMs"],
            status=status,
            events=collections.Counter(r["event"] for r in rows),
        )
        runs.append(item)
        latest[group] = (item, f.parent, rows)
        if status == "FAIL":
            assert any(r["event"] == "failure" for r in rows)
    assert latest.keys() == GROUPS.keys()
    screenshots = {}
    for name, (item, folder, rows) in latest.items():
        assert item["status"] == "PASS", name
        db = json.loads((folder / "audit.json").read_text("utf8"))
        item["calls"] = reconcile(name, rows, db)
        item["tables"] = {k: len(v) for k, v in db.items()}
        files["audit/" + name + ".json"] = encode(db)
        for r in rows:
            if r["event"] == "screen":
                assert re.fullmatch("[A-Za-z0-9-]+", r["name"])
                key = r["name"] + ".png"
                assert key not in screenshots
                raw = (folder / key).read_bytes()
                assert raw.startswith(b"\x89PNG") and not SECRET.search(raw)
                files["screenshots/" + key] = raw
                screenshots[key] = dict(
                    run=folder.name, sha256=hashlib.sha256(raw).hexdigest(), **r
                )
    files["screenshots.json"] = encode(screenshots)
    files["summary.json"] = (
        json.dumps(
            dict(runs=runs, logScan=scans, screenshots=len(screenshots)), indent=2
        )
        + "\n"
    ).encode()
    out.mkdir(parents=True, exist_ok=False)
    for path, content in files.items():
        dest = out / path
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(content)
    print("Reconciled", len(latest), "groups,", len(screenshots), "screenshots")


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]))
