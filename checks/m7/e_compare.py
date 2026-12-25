"""Compare raw stopped DB copies, request observations, and publication deltas before redaction."""

from collections import Counter, defaultdict
from datetime import datetime
import json
import re


def select(events, name):
    return [x for x in events if x["event"] == name]


def net(data, events):
    history = sorted(data["permission_versions"], key=lambda r: int(r["version"]))
    audit = data["management_audit"]
    release = [v for v in audit if v["event_kind"] == "RELEASE"]

    def key(a):
        return tuple(
            a[k] for k in ("environment", "namespace", "serverId", "originalToolName")
        )

    def grants(doc):
        pairs = {
            (*key(v["asset"]), v["application"], v["subjectType"], v["subjectId"]): v
            for v in doc.get("grants", [])
        }
        assert len(pairs) == len(doc.get("grants", []))
        return pairs

    previous = {}
    result = []
    subjects = {}
    for i, h in enumerate(history, 1):
        doc = json.loads(h["payload"])
        assert i == doc["version"] == int(h["version"])

        def pubs(d):
            return {key(p["asset"]): p for p in d.get("assets", [])}

        old, new = pubs(previous), pubs(doc)
        want = []
        for asset in set(old) | set(new):
            for field, on, off in [
                ("published", "LIST", "DELIST"),
                ("exposure", "EXPOSE", "HIDE"),
            ]:
                value = new.get(asset, {}).get(field, False)
                if old.get(asset, {}).get(field, False) != value:
                    want.append((on if value else off, *asset, None, None))
        a, b = grants(previous), grants(doc)
        for selector in set(a) | set(b):
            if selector not in a:
                want.append(("GRANT_ADD", *selector[:-1]))
            elif selector not in b:
                want.append(("GRANT_REVOKE", *selector[:-1]))
            else:
                if a[selector]["enabled"] != b[selector]["enabled"]:
                    want.append(
                        (
                            "GRANT_ENABLE"
                            if b[selector]["enabled"]
                            else "GRANT_DISABLE",
                            *selector[:-1],
                        )
                    )
                if any(
                    a[selector].get(k) != b[selector].get(k)
                    for k in ["validFrom", "validUntil"]
                ):
                    want.append(("GRANT_INTERVAL", *selector[:-1]))
        rows = [v for v in release if v["policy_version"] == str(i)]
        assert Counter(want) == Counter(
            tuple(
                v[k]
                for k in [
                    "operation",
                    "environment",
                    "ns",
                    "server_id",
                    "tool_name",
                    "application",
                    "subject_type",
                ]
            )
            for v in rows
        ), i
        (pub,) = [
            v
            for v in audit
            if v["operation"] == "PUBLISHED" and v["policy_version"] == str(i)
        ]
        revision = pub["revision"]
        (reviewer,) = [
            v["actor"]
            for v in data["policy_review"]
            if v["stage"] == "APPROVED" and v["revision"] == revision
        ]
        for r in rows:
            assert (
                r["request_id"] == pub["request_id"]
                and r["revision"] == revision
                and r["previous_version"] == str(i - 1)
            )
            assert (
                r["reviewer"] == reviewer
                and r["publisher"] == pub["actor"]
                and r["outcome"] == "SUCCESS"
            )
            if r["application"]:
                assert all(
                    re.fullmatch("[0-9a-f]{32}", r[k])
                    for k in ["subject_ref", "key_id"]
                )
                (sid,) = {
                    k[-1]
                    for k in set(a) | set(b)
                    if k[2:-1]
                    == (
                        r["server_id"],
                        r["tool_name"],
                        r["application"],
                        r["subject_type"],
                    )
                }
                sel = (r["key_id"], r["application"], r["subject_type"], sid)
                assert subjects.setdefault(sel, r["subject_ref"]) == r["subject_ref"]
        result.append(
            dict(
                version=i,
                revision=revision,
                requestId=pub["request_id"],
                reviewer=reviewer,
                publisher=pub["actor"],
                matched=Counter(v[0] for v in want),
            )
        )
        previous = doc
    assert sum(sum(v["matched"].values()) for v in result) == len(release)
    assert len(subjects) == len(set(subjects.values()))
    if events[0]["group"] == "m6":
        assert len(history) == 5 and {r["revision"] for r in result} == {
            "4",
            "7",
            "8",
            "9",
            "10",
        }
        for x in select(events, "transient"):
            assert any(
                v["request_id"] == x["requestId"]
                and v["revision"] == str(x["revision"])
                and v["event_kind"] == "DRAFT"
                and v["operation"] == x["operation"]
                for v in audit
            )
        for x in data["call_audit"]:
            assert (
                x["subject_ref"]
                == subjects[x["key_id"], x["application"], "USER", "buyer"]
            )
    return result


def real(events, data):
    group = events[0]["group"]
    rows = defaultdict(list)
    for r in data.get("call_audit", []):
        if r["request_id"] != "old-call":
            rows[r["trace_id"]].append(r)
    issues = set(rows)
    checked = []
    counts = Counter()
    for e in events:
        name = e["event"]
        if name not in (
            "call",
            "legacy-call",
            "verified",
            "fault",
            "counted",
            "lost-response",
            "first",
            "new-probe",
            "long-reply",
        ):
            continue
        tr = e["traceId"]
        if group == "stall" and e.get("caseId") == "undrained":
            assert tr not in rows
            assert [x["stage"] for x in e["audit"]] == [
                "ADMITTED",
                "DISPATCHED",
                "COMPLETED",
            ]
            assert e["audit"][-1]["outcome"] == "SUCCESS"
            assert [x[-1] for x in e["counter"]] == ["entered", "completed"]
            counts["requestsWithoutPersistence"] += 1
            counts["unflushed"] += 3
            counts["business"] += 1
            continue
        assert tr in issues, (group, name, e.get("caseId"))
        issues.remove(tr)
        phases = rows[tr]
        (end,) = [p for p in phases if p["stage"] in ("COMPLETED", "DENIED")]
        assert all(
            len({r[k] for r in phases}) == 1
            for k in [
                "request_id",
                "parent_id",
                "environment",
                "ns",
                "server_id",
                "tool_name",
                "policy_version",
                "subject_ref",
                "application",
                "kind",
                "key_id",
            ]
        )
        assert end["environment"] == "local" and end["ns"] == "public"
        dispatched = end["dispatched"] == "TRUE"
        if end["stage"] == "DENIED":
            wanted = ["DENIED"]
        else:
            wanted = ["ADMITTED", "COMPLETED"] + (["DISPATCHED"] if dispatched else [])
        assert Counter(p["stage"] for p in phases) == Counter(wanted)
        assert all(int(p["elapsed_us"]) >= 0 for p in phases)
        assert end["request_id"] == e.get("requestId", end["request_id"]) and end[
            "parent_id"
        ] == e.get("parentRequestId", end["parent_id"])
        assert end["policy_version"] == str(
            e.get(
                "policyVersion",
                e.get("admission", e.get("version", end["policy_version"])),
            )
        )
        assert dispatched == e.get("dispatched", dispatched)
        outcome = e.get(
            "expectedResult",
            e.get("outcome", e.get("auditOutcome", e.get("result", "SUCCESS"))),
        )
        assert outcome == end["outcome"], (group, name, outcome, end["outcome"])
        if name in ("call", "verified"):
            assert e["actualResult"] == outcome
            if end["downstream_id"]:
                assert end["downstream_id"] == e.get("public", {}).get(
                    "requestId", e.get("downstream")
                )
        if "audit" in e:
            for log in e["audit"]:
                (db,) = [p for p in phases if p["stage"] == log["stage"]]
                for field, key in dict(
                    requestId="request_id",
                    parentRequestId="parent_id",
                    downstreamRequestId="downstream_id",
                    principalKind="kind",
                    subjectRef="subject_ref",
                    policyVersion="policy_version",
                    application="application",
                    server="server_id",
                    tool="tool_name",
                    elapsedUs="elapsed_us",
                    outcome="outcome",
                    executed="executed",
                    dispatched="dispatched",
                ).items():
                    assert (db[key] or "null").lower() == log[field].lower(), (
                        group,
                        name,
                        field,
                    )
        observed = e.get("executions", e.get("downstreamExecutionCount"))
        if "counter" in e:
            value = sum(r[-1] == "entered" for r in e["counter"])
            assert observed in (None, value)
            observed = value
        if name in ("first", "new-probe"):
            observed = len(e["service"])
        if name == "long-reply":
            observed = 1
        assert observed in (0, 1) and (dispatched or not observed)
        if end["executed"] is not None:
            assert observed == int(end["executed"] == "TRUE")
        counts["business"] += observed
        counts["requests"] += 1
        counts["phases"] += len(phases)
        counts["emptyExecuted"] += int(end["executed"] is None)
        checked.append(
            dict(
                trace=tr,
                case=e.get("caseId", name),
                request=end["request_id"],
                version=end["policy_version"],
                outcome=outcome,
                executed=end["executed"],
                actual=observed,
                stages=wanted,
            )
        )
    assert not issues, (group, "unmatched", len(issues))
    for v in select(events, "direct"):
        counts["direct"] += 1
        counts["directBusiness"] += v.get(
            "downstreamExecutionCount",
            sum(r[-1] == "entered" for r in v.get("counter", [])),
        )
    if group == "transfer":
        cut = datetime.fromisoformat(data["service_asset"][0]["owned_since"] + ":00")
        (move,) = select(events, "transfer")
        assert (
            datetime.fromisoformat(move["begin"])
            <= cut
            <= datetime.fromisoformat(move["committedBy"])
        )
        old = rows[move["traceId"]]
        assert all(
            (datetime.fromisoformat(r["recorded_at"] + ":00") >= cut)
            == (r["stage"] == "COMPLETED")
            for r in old
        )
        assert len(select(events, "projection")) == 54
        for v in select(events, "projection"):
            assert v["http"] == v["expectedHttp"] and sorted(
                v["visible"] or []
            ) == sorted(v["expected"] or [])
    return dict(metrics=counts, checked=checked)
