"""Validate named observations, compare equivalent transitions, scan before exporting."""

import collections
import json
import re
import sys
from pathlib import Path

DEPLOY = {"ajava", "apython", "xjava", "xpython"}
REQUIRED = DEPLOY | {"adual", "xdual", "identity", "launcher", "m5"}
SHARED = {
    "owner",
    "range",
    "missing-input",
    "invalid-input",
    "scope",
    "department",
    "before-outage",
    "within-lease",
    "expired",
    "restored",
    "revoke-again",
    "size-recovery",
}
SHARED.update("remaining-" + str(n) for n in range(4))
SHARED.update(
    k + "-" + v
    for k in ("USER", "DEPARTMENT", "ROLE", "APPLICATION")
    for v in ("absent", "disabled", "future", "expired", "active", "revoked", "again", "isolated")
)
SECRET = re.compile(
    rb"(?i)bearer\s+[a-z0-9_.-]+|BEGIN (?:RSA )?PRIVATE KEY|eyJ[\w-]+\.[\w-]+\.[\w-]+|"
    rb"(?:admin|application|research|customer|order-(?:user|app|other|ungranted|peer)|multi|bpeer)-token\b|"
    rb"M5-SYNTHETIC-PRIVATE|Mcp-Session-Id[\s\x22:=]+[\da-f-]{24,}|"
    rb"(?:mercury[_-](?:internal_key|catalog_key|admin_token|admin_pull_key)|x-mercury-key)[\s:=]+[\w/-]{22,}"
)


def equivalent(a, x):
    def select(rows):
        items = [r for r in rows if r[0] in SHARED]
        assert {r[0] for r in items} == SHARED
        return items

    selected = select(a)
    assert selected == select(x)
    return len(selected)


def scan(base):
    totals = collections.Counter()
    issues = []
    for file in base.rglob("*"):
        if (
            not re.search(r"\.(?:log(?:[.\-].*)?|err|out|shutdown|jsonl)$", file.name, re.I)
            or not file.is_file()
        ):
            continue
        data = file.read_bytes()
        totals["files"] += 1
        totals["bytes"] += len(data)
        totals["nacos"] += int("nacos" in file.parts)
        if SECRET.search(data.replace(b"\0", b"")):
            issues.append(str(file.relative_to(base)))
    assert not issues, issues
    return totals


def check(name, rows):
    events = {r["event"] for r in rows}
    assert {"dependencies", "nacos-ready", "cleanup", "done"} <= events
    assert not events.intersection({"failure", "cleanup_failure"})

    def get(k):
        return [r for r in rows if r["event"] == k]

    assert all(not r["errors"] and not r["portsRemaining"] for r in get("cleanup"))
    calls = get("call")
    ids = {r["caseId"] for r in calls}
    assert all(r["actualResult"] == r["expectedResult"] == r["auditOutcome"] for r in calls)
    assert len({r["requestId"] for r in calls}) == len(calls)
    assert {r["sessionRef"] for r in get("init")} == {r["sessionRef"] for r in get("closed")}
    if name in DEPLOY:
        assert [r["cycle"] for r in get("cycle")] == [1, 2]
        for r in get("closed"):
            assert {c["caseId"] for c in calls if c["sessionRef"] == r["sessionRef"]} >= {
                "cold-or-empty",
                "allowed",
                "revoke",
                "renew",
                "unpublish",
                "republish",
                "hide",
                "expose",
                "unhealthy",
                "back",
            }
        assert get("closed") and get("addresses")
    elif name in ("adual", "xdual"):
        assert SHARED <= ids and {"auth", "expired", "recovery", "replay", "matrix"} <= events
        for r in get("expired"):
            assert [c["caseId"] for c in calls if c["sessionRef"] == r["sessionRef"]] == [
                "before-outage",
                "within-lease",
                "expired",
                "restored",
                "revoke-again",
            ]
        if name == "adual":
            assert {"no-inline-read", "admin-floor", "draft-1048577"} <= ids and "pull" in events
        else:
            assert {
                "old",
                "conflict",
                "same",
                "illegal-ref",
                "illegal-subject",
                "format",
                "incomplete",
                "higher",
                "rollback-reissued",
                "size-1048577",
                "restart-low",
                "absolute-expiry",
                "restart-expired",
                "restart-at-floor",
                "backup-and-floor-regressed",
                "legacy-no-expansion",
                "wrong-loopback",
            } <= ids and "lost-response" in events
    elif name == "launcher":
        assert {r["mode"] for r in get("stopped")} == {"admin", "xingyun"}
    elif name == "identity":
        assert {"fields", "invalid-settings", "directory", "pair"} <= events
        for server in ("c-java", "c-python"):
            assert {r["syntheticSubjectRef"] for r in get("fields") if r["server"] == server} >= {
                "order-user",
                "order-peer",
                "order-app",
                "multi",
                "research",
                "bpeer",
            }
    elif name == "m5":
        assert {"verified", "direct", "session", "m5", "inflight"} <= events
        assert {r["mode"] for r in get("inflight")} == {"ADMIN", "XINGYUN"}
        for server in ("mercury-orders", "mercury-orders-python"):
            assert {r["code"] for r in get("direct") if r["server"] == server} == {
                "SUCCESS",
                "ACCESS_DENIED",
                "INVALID_ARGUMENT",
                "UNAUTHENTICATED",
            }
            for mode in ("ADMIN", "XINGYUN"):
                assert {
                    r["actualResult"]
                    for r in get("verified")
                    if r["mode"] == mode and r["name"] == server + "_tools_queryOrder"
                } >= {"SUCCESS", "ACCESS_DENIED", "INVALID_ARGUMENT", "TOOL_OFFLINE", "NOT_AUTHORIZED"}
    else:
        raise ValueError(name)


def export(base, out, expected):
    assert __debug__ and expected
    out.mkdir(parents=True, exist_ok=False)
    summaries = []
    latest = {}
    for file in sorted(base.glob("*/events.jsonl"), key=lambda p: p.stat().st_ctime):
        rows = [json.loads(line) for line in file.read_text("utf8").splitlines()]
        name = rows[0]["group"]
        run = file.parent.name
        for r in rows:
            r.pop("marker", None)
            r.pop("validator", None)
        passed = rows[-1]["event"] == "done"
        if passed:
            check(name, rows)
        latest[name] = rows if passed else None
        observations = [
            r for r in rows if r["event"] in ("call", "direct", "verified", "pair", "lost-response")
        ]
        summaries.append(
            dict(
                run=run,
                start=rows[0]["time"],
                end=rows[-1]["time"],
                status="PASS" if passed else "FAIL",
                observations=len(observations),
                executions=sum(r["downstreamExecutionCount"] for r in observations),
                events=collections.Counter(r["event"] for r in rows),
            )
        )
        raw = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
        assert not SECRET.search(raw.encode()) and not re.search(
            r"(?i)authorization|password|\.pem|[a-z]:\\\\", raw
        )
        (out / (run + ".jsonl")).write_text(raw, "utf8")
    assert all(latest.get(name) for name in expected), expected - set(k for k, v in latest.items() if v)

    def matrix(name):
        (row,) = [r for r in latest[name] if r["event"] == "matrix"]
        return row["rows"]

    matched = {}
    if {"adual", "xdual"} <= expected:
        matched["dual"] = equivalent(matrix("adual"), matrix("xdual"))
    for lang in ("python", "java"):
        if {"a" + lang, "x" + lang} <= expected:

            def normalized(group):
                return [r for r in matrix(group) if r[0] != "draft-still-denied"]

            assert normalized("a" + lang) == normalized("x" + lang)
            matched[lang] = len(normalized("a" + lang))
    scanned = scan(base)
    report = dict(runs=summaries, compared=matched, scanned=scanned, required=sorted(expected))
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", "utf8")
    print("verified", sorted(expected), matched, scanned)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    args = set(sys.argv[3:])
    export(Path(sys.argv[1]), Path(sys.argv[2]), REQUIRED if args == {"all"} else args)
