"""Explicit protocol expectations, including the before and recovery calls."""

from e_compare import select

PLAN = [
    ("AUTH_FAILED", "Entrance / Starter", "baseline auth-back", "ok back"),
    ("SESSION_INVALID", "Gateway", "baseline session-back", ""),
    (
        "TOOL_NOT_FOUND",
        "Nacos / Gateway",
        "healthy missing-definition definition-back",
        "",
    ),
    (
        "TOOL_UNPUBLISHED",
        "policy",
        "cold baseline delist delist-back hidden hidden-back revoked revoked-back",
        "",
    ),
    (
        "ACCESS_DENIED",
        "policy / data",
        "params-back scope scope-back revoked revoked-back",
        "",
    ),
    (
        "INVALID_PARAMS",
        "server",
        "session-back missing type extra params-back",
        "ok input back",
    ),
    ("NO_HEALTHY_INSTANCE", "instances", "revoked-back unhealthy healthy", ""),
    (
        "UPSTREAM_TIMEOUT",
        "connection / relay",
        "",
        "back connect connect-back protocol rpc-back timeout timer-back lost loss-back",
    ),
    ("TOOL_EXEC_FAILED", "Starter", "", "ok business exception serialize back"),
    (
        "POLICY_SYNC_FAILED",
        "Admin / YAML",
        "cold baseline before-outage within-lease expired restored revoke-again",
        "",
    ),
]


def matrix(groups):
    result = []
    for id in ["aj", "ap", "xj", "xp"]:
        first = groups[id]
        faults = groups[id + "fault"]
        a = {v["caseId"]: v for v in select(first, "call")}
        f = {v["caseId"]: v for v in select(faults, "fault")}
        mode = "ADMIN" if id.startswith("a") else "XINGYUN"
        lang = "Java" if id.endswith("j") else "Python"
        assert len(a) == len(select(first, "call")) and len(f) == len(
            select(faults, "fault")
        )
        assert {r["caseId"] for r in select(first, "auth") if r["http"] == 401} == {
            "missing",
            "invalid",
        }
        replays = select(first, "replay")
        assert all(r["httpStatus"] == r["expected"] == 404 for r in replays)
        assert {"order-peer", "order-other", "order-user"} <= {
            r["syntheticSubjectRef"] for r in replays
        }
        assert {r["method"] for r in replays} == {"call", "notify", "GET", "DELETE"}
        assert a["baseline"]["sessionRef"] != a["session-back"]["sessionRef"]
        assert (
            len({a[k]["sessionRef"] for k in ["scope-back", "delist", "delist-back"]})
            == 1
        )
        assert select(first, "unchanged")[0]["definition"]["instances"][0]["healthy"]
        assert select(first, "expired")[0]["pollSamples"] and select(first, "recovery")
        if mode == "XINGYUN":
            assert select(first, "invalid-yaml")
        else:
            assert select(first, "pull")[0]["conditional"] == 304
        direct = {v["caseId"]: v for v in select(faults, "direct")}
        assert (
            direct["unauth"]["expected"] == "UNAUTHENTICATED"
            and not direct["unauth"]["counter"]
        )
        for k in ("ok", "input", "business", "exception", "serialize", "back"):
            assert direct[k]["expected"] == f[k]["outcome"] and [
                v[-1] for v in direct[k]["counter"]
            ] == [v[-1] for v in f[k]["counter"]]
        assert len(select(faults, "response")) == len(f)
        for r in select(faults, "response"):
            assert r["actual"] == r["expected"] == f[r["caseId"]]["outcome"]
            assert r["isError"] == (r["actual"] != "SUCCESS")
        for r in select(faults, "transport"):
            assert r["methods"].count("tools/call") == 1
        for k in ("timeout", "lost"):
            assert f[k]["executions"] == 1 and f[k]["audit"][-1]["executed"] == "null"
        for i, (label, layer, orders, probes) in enumerate(PLAN, 1):
            obs = []
            for cases, records in [(orders, a), (probes, f)]:
                for case in cases.split():
                    expected = {
                        "cold": "NOT_AUTHORIZED",
                        "missing-definition": "TOOL_OFFLINE",
                        "delist": "TOOL_OFFLINE",
                        "hidden": "NOT_AUTHORIZED",
                        "revoked": "NOT_AUTHORIZED",
                        "scope": "ACCESS_DENIED",
                        "missing": "INVALID_ARGUMENT",
                        "type": "INVALID_ARGUMENT",
                        "extra": "INVALID_ARGUMENT",
                        "unhealthy": "TOOL_OFFLINE",
                        "expired": "NOT_AUTHORIZED",
                        "revoke-again": "NOT_AUTHORIZED",
                        "input": "INVALID_ARGUMENT",
                        "business": "BUSINESS_ERROR",
                        "exception": "INTERNAL_ERROR",
                        "serialize": "INTERNAL_ERROR",
                        "connect": "DOWNSTREAM_ERROR",
                        "protocol": "PROTOCOL_ERROR",
                        "timeout": "TIMEOUT",
                        "lost": "RESULT_UNKNOWN",
                    }.get(case, "SUCCESS")
                    row = records[case]
                    actual = row.get("actualResult", row.get("outcome"))
                    assert actual == expected and row["mode"] == mode
                    if records is a:
                        assert row["serverLanguage"] == lang
                        if expected in ("NOT_AUTHORIZED", "TOOL_OFFLINE"):
                            assert row["mcpErrorCode"] == (
                                -32001 if expected == "NOT_AUTHORIZED" else -32002
                            )
                            assert (
                                not row["dispatched"]
                                and row["downstreamExecutionCount"] == 0
                            )
                    obs.append(
                        dict(
                            case=case,
                            expected=expected,
                            actual=actual,
                            trace=row["traceId"],
                        )
                    )
            result.append(
                dict(
                    formal="E-01",
                    id=f"E-X{i:02}",
                    category=label,
                    mode=mode,
                    language=lang,
                    layer=layer,
                    status="PASS",
                    runs=[id, id + "fault"],
                    evidence=obs,
                    entry=select(first, "auth")
                    if i == 1
                    else replays
                    if i == 2
                    else [],
                    direct=direct["unauth"]["internal"] if i == 1 else None,
                )
            )
    assert len(result) == 40
    return result
