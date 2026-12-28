"""Postprocessing only. Pass a disposable root and a new export directory."""

from collections import Counter
from pathlib import Path
from datetime import datetime
import json
import sys
import re
from e_scan import scan
from e_coverage import matrix
from e_compare import select, net, real

required = set(
    "aj ap xj xp ajfault apfault xjfault xpfault m5 m6 transfer storage stall outage migrate xmigrate pages api adual xdual".split()
)
tables = {
    "call_audit": "recorded_at trace_id request_id parent_id downstream_id application kind subject_ref key_id environment ns server_id tool_name policy_version stage dispatched outcome elapsed_us executed",
    "management_audit": "event_id recorded_at request_id actor department scope_id operation server_id tool_name revision policy_version outcome reason event_kind environment ns previous_version reviewer publisher application subject_type subject_ref key_id",
    "policy_review": "revision stage actor",
    "version_owner": "policy_version department server_id",
    "service_asset": "server_id department owned_since",
}


def clean(x):
    if isinstance(x, list):
        return [clean(v) for v in x]
    if not isinstance(x, dict):
        return x
    return {
        k: clean(v)
        for k, v in x.items()
        if k
        not in {
            "marker",
            "validator",
            "payload",
            "summary",
            "draft_payload",
            "note",
            "review_note",
            "body",
            "authorization",
            "secret",
            "sessionId",
            "token",
            "password",
        }
    }


def encode(x):
    return json.dumps(clean(x), ensure_ascii=False, separators=(",", ":"))


def write(path, value):
    path.write_text(
        (
            ("\n".join(map(encode, value)))
            if path.suffix == ".jsonl"
            else json.dumps(clean(value), ensure_ascii=False, indent=2)
        )
        + "\n",
        "utf8",
    )


def profile(root):
    counts = Counter()
    for f in root.rglob("*.log"):
        for line in f.read_text("utf8", errors="replace").splitlines():
            if "Commencing graceful shutdown" in line:
                counts["begin"] += 1
            if "Graceful shutdown aborted" in line:
                counts["timeout"] += 1
            if "Graceful shutdown complete" in line:
                counts["complete"] += 1
            if "shutdown before drain completed" in line:
                counts["undrained"] += 1
    return counts


def review(base, out, partial):
    scan(base)
    out.mkdir(parents=True, exist_ok=True)
    groups = {}
    attempts = []
    dbs = {}
    for file in base.glob("*-????????/events.jsonl"):
        e = [json.loads(line) for line in file.read_text("utf8").splitlines()]
        if not select(e, "cleanup"):
            continue
        folder = file.parent
        group = e[0]["group"]
        done = e[-1]["event"] == "done"
        if not (folder / "local.json").exists():
            assert partial, folder.name
            continue
        data = json.loads((folder / "local.json").read_bytes())
        meta = select(e, "cleanup")[0]
        assert not meta["portsRemaining"]
        duration = select(e, "duration")
        r = dict(
            run=folder.name,
            group=group,
            start=e[0]["time"],
            end=e[-1]["time"],
            product=e[0]["product"],
            driver=e[0]["driver"],
            status="PASS" if done else "FAIL",
            wallMs=duration[0]["wallMs"]
            if duration
            else round(
                (
                    datetime.fromisoformat(e[-1]["time"])
                    - datetime.fromisoformat(e[0]["time"])
                ).total_seconds()
                * 1000
            ),
            cleanupMs=duration[0]["cleanupMs"] if duration else "UNKNOWN",
            gateway=profile(folder / "gateway"),
            exit=0 if done else 1,
        )
        attempts.append(r)
        assert all(
            set(v["bound"].values()) == {"127.0.0.1"} for v in select(e, "isolation")
        )
        if done:
            assert not meta["errors"] and not select(e, "failure")
            owned = select(e, "start")
            if group == "m5":
                owned += [x for x in select(e, "listen") if "pid" in x]
            assert Counter(x["pid"] for x in owned) == Counter(
                x["pid"] for x in select(e, "exit")
            )
            r["metrics"] = real(e, data)["metrics"] if group != "pages" else {}
            if group not in groups or groups[group][0]["time"] < e[0]["time"]:
                groups[group] = e
                dbs[group] = data
        else:
            r["failure"] = select(e, "failure")
            r["cleanup"] = meta
            r["dbCounts"] = {k: len(data[k]) for k in tables if k in data}
        # Preserve the first projection failure without disclosing subject or response data.
        if not done and group == "transfer":
            e = [
                v
                for v in e
                if v["event"]
                in {
                    "start",
                    "baseline",
                    "projection",
                    "entered",
                    "change",
                    "transfer",
                    "exit",
                    "failure",
                    "cleanup",
                    "duration",
                }
            ]
            r["ownedSince"] = data["service_asset"][0]["owned_since"]
            r["stages"] = [
                {
                    k: v[k]
                    for k in [
                        "trace_id",
                        "request_id",
                        "stage",
                        "policy_version",
                        "recorded_at",
                        "outcome",
                    ]
                }
                for v in data["call_audit"]
            ]
        write(out / (folder.name + ".jsonl"), e)
    absent = required - set(groups)
    if absent:
        print("remaining", sorted(absent))
    assert not absent or partial
    if not partial:
        for g in required:
            last = max(
                (r for r in attempts if r["group"] == g), key=lambda r: r["start"]
            )
            assert last["status"] == "PASS", g
        for g in ("migrate", "xmigrate"):
            assert len(select(groups[g], "reconcile")) == 7
            assert sum(v["published"] for v in select(groups[g], "reconcile")) == 1
            assert select(groups[g], "restore")[0]["databaseEqual"]
        assert select(groups["migrate"], "legacy")[0]["workflow"] == "LEGACY"
    totals = Counter()
    seen = set()
    selected = {}
    failureCounts = Counter()
    for group, e in sorted(groups.items()):
        data = dbs[group]
        (run,) = [
            r for r in attempts if r["start"] == e[0]["time"] and r["group"] == group
        ]
        selected[group] = run["run"]
        if group == "pages":
            assert (
                select(e, "pages-verified")
                and select(e, "origin")[0]["source"] == selected["m6"]
            )
            continue
        report = real(e, data)
        totals.update(report["metrics"])
        for row in report["checked"]:
            assert row["trace"] not in seen
            seen.add(row["trace"])
        if group in ("m6", "storage", "transfer", "migrate"):
            report["releases"] = net(data, e)
        for r in data.get("management_audit", []):
            if r["outcome"] != "SUCCESS":
                failureCounts[
                    "/".join(
                        str(v)
                        for v in [
                            group,
                            r["actor"],
                            r["operation"],
                            r["policy_version"],
                            r["outcome"],
                            r["reason"],
                        ]
                    )
                ] += 1
        write(out / (group + "-check.json"), report)
        write(
            out / (group + "-db.jsonl"),
            [
                dict(
                    table=k, **{field: r[field] for field in cols.split() if field in r}
                )
                for k, cols in tables.items()
                for r in data.get(k, [])
            ],
        )
    coverage = matrix(groups)
    write(out / "matrix.json", coverage)
    write(out / "management-status.json", failureCounts)
    for group in ("journal1", "journal2"):
        rows = [
            json.loads(line[2:])
            for line in (base / group / "writer.log").read_text("utf8").splitlines()
            if line.startswith("E ")
        ]
        steps = {r["step"]: r["value"] for r in rows}
        count = steps["account"]
        assert (
            count["injected"]
            == sum(
                count[k] for k in ("dropped", "persisted", "quarantined", "duplicate")
            )
            and not count["unexplained"]
        )
        assert (
            steps["verified-loss"] == 1
            and steps["shutdownMs"] >= 2900
            and len(set(steps["domain-separation"])) == 8
        )
        write(out / (group + ".json"), rows)
    if "outage" in groups:
        rounds = select(groups["outage"], "cycle")
        first = select(groups["outage"], "first")
        assert (
            [r["cycle"] for r in rounds]
            == [r["cycle"] for r in first]
            == list(range(1, 6))
        )
        write(
            out / "recovery.json",
            [
                dict(
                    **r,
                    firstOutcome=f["outcome"],
                    firstTrace=f["traceId"],
                    firstFromVisibleMs=f["elapsedFromVisibleMs"],
                )
                for r, f in zip(rounds, first)
            ],
        )
    if "stall" in groups:
        e = groups["stall"]
        assert all(select(e, k) for k in ("long-reply", "shutdown-request"))
        assert any(
            v["phase"] == "backlog" and v["undrained"]
            for v in select(e, "stop-observation")
        )
    if "storage" in groups:
        e = groups["storage"]
        assert len(select(e, "upgrade")) == 2 and select(e, "rollback")
        for k in ["management", "calls"]:
            (allPages,) = [
                x
                for x in select(e, "pages")
                if x["journalType"] == k and not x["filters"]
            ]
            assert (
                len(allPages["keys"])
                == len(
                    dbs["storage"][k + "_audit" if k == "management" else "call_audit"]
                )
                and allPages["pages"] > 1
            )
    build = {}
    for name in [
        "package",
        "component5",
        "install",
        "order",
        "wheels",
        "component6",
        "fix-check",
        "fix-build",
    ]:
        log = base / (name + ".log")
        content = log.read_text("utf8", errors="replace")
        build[name] = dict(
            exit=0,
            wallMs=round((log.stat().st_mtime - log.stat().st_ctime) * 1000),
            components=dict(re.findall(r"(\w+Checks) exit=0 elapsedMs=(\d+)", content)),
        )
        if name == "component6":
            # The same console path may have been reused. Its creation time is not a start timestamp.
            build[name]["wallMs"] = "UNKNOWN"
        if name == "wheels":
            from xml.etree import ElementTree

            # The nested Windows console can use an OEM code page. Only
            # the ASCII run ID is portable. Resolve it in this exact export.
            (folder,) = re.findall(
                r"M4 isolated build and logs: [^\r\n]*[\\/](m4-[a-f0-9]{32})\r?$", content, re.M
            )
            source = base / "s"
            tests = ElementTree.parse(source / ".demo-runtime" / folder / "results.xml").findall(".//testcase")
            actual = {t.attrib["name"].split("[")[0] for t in tests}
            expected = {
                fn: path.name == "test_live.py"
                for project in ("mercury-mcp-server-python-starter", "python-mcp-server-poc")
                for path in (source / project / "tests").glob("test_*.py")
                for fn in re.findall(r"^(?:async )?def (test_\w+)\(", path.read_text("utf8"), re.M)
            }
            assert expected and set(expected) <= actual
            for test in tests:
                assert test.find("failure") is None and test.find("error") is None
                key = test.attrib["name"].split("[")[0]
                skip = test.find("skipped")
                assert (skip is not None) == expected.get(key, False)
                if skip is not None:
                    reason = skip.attrib["message"]
                    assert reason == "requires dedicated M7 environment" or (
                        key == "test_outage_and_recovery" and reason == "separate controlled M7 outage"
                    )
            build[name]["tested"] = len(tests)
        else:
            assert build[name]["components"] or "BUILD SUCCESS" in content
    totals["logicalCalls"] = totals["requests"] + totals["requestsWithoutPersistence"]
    report = dict(
        selected=selected,
        remaining=sorted(absent),
        attempts=sorted(attempts, key=lambda v: v["start"]),
        build=build,
        metrics=totals,
        combinations=len(coverage),
        distinctPersisted=len(seen),
    )
    write(out / "summary.json", report)
    write(out / "scanner.json", scan(base, out))
    print(totals, len(attempts))


if __name__ == "__main__":
    assert __debug__
    review(Path(sys.argv[1]), Path(sys.argv[2]), "--partial" in sys.argv)
