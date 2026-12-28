"""Independently verify the exported bundle; do not infer release readiness from totals."""

import sys
import json
import hashlib
import re
from pathlib import Path
from f_stats import analyze, rows

ROOT = Path(__file__).resolve().parents[2]


def read(p):
    return json.loads(p.read_text("utf8"))


def selected(events, kind):
    return [e for e in events if e["event"] == kind]


def verify(base):
    sha = (base / "sha").read_text().strip()
    assert re.fullmatch("[a-f0-9]{40}", sha)
    for path, digest in read(base / "verified.json")["files"].items():
        assert hashlib.sha256((base / path).read_bytes()).hexdigest() == digest, path
    steps = read(base / "steps.json")
    assert all(v["sha"] == sha and (v["rc"] != 0) == v["negative"] for v in steps)
    assert {v["name"] for v in steps if v["negative"]} == {"missingJar", "invalidM4"}
    assert set(
        "package order install node ui outer-b b-review outer-c d-review e-review journal1/writer journal2/writer journalF/writer".split()
    ) <= {v["name"] for v in steps}
    assert all(
        len(read(base / "components.json")[key]) > 0 for key in ("pytest0", "pytest1")
    )
    latest = {}
    for stage, groups in dict(
        B="m3 java python m1 m4 outage life missing sdk legacy updates routes m2 matrix",
        C="m5 identity adual xdual ajava apython xjava xpython launcher",
        D="legacy api desk guard roles window",
    ).items():
        records = read(base / stage / "summary.json")["runs"]
        latest[stage] = {}
        for v in sorted(records, key=lambda v: v["start"]):
            latest[stage][v["run"].rsplit("-", 1)[0]] = v
        assert set(latest[stage]) == set(groups.split())
        assert all(v["status"] == "PASS" for v in latest[stage].values())
    assert all(v["commit"] == sha for v in latest["D"].values())
    identity = rows(base / "C" / (latest["C"]["identity"]["run"] + ".jsonl"))
    (page,) = selected(identity, "directory")
    assert page["tools"] == 130 and page["nextCursor"] is None
    e = read(base / "E/summary.json")
    assert len(e["selected"]) == 20 and not e["remaining"]
    for g, run in e["selected"].items():
        events = rows(base / "E" / (run + ".jsonl"))
        assert events[0]["driver"] == events[0]["product"] == sha
        assert (
            max(
                (v for v in e["attempts"] if v["group"] == g), key=lambda v: v["start"]
            )["run"]
            == run
        )
        if g == "transfer":
            obs = selected(events, "projection")
            assert len(obs) == 54 and all(
                x["http"] == x["expectedHttp"]
                and sorted(x["visible"]) == sorted(x["expected"])
                for x in obs
            )
        if g == "outage":
            first = selected(events, "first")
            assert len(first) == 5 and all(x["outcome"] == "SUCCESS" for x in first)
        if g == "stall":
            stops = selected(events, "stop-observation")
            assert all(x["graceful"] and not x["timeout"] for x in stops)
            assert [x["writer"] for x in stops if x["phase"] == "backlog"] == [3]
    matrix = read(base / "E/matrix.json")
    assert (
        len(
            {
                (v["id"], v["language"], v["mode"])
                for v in matrix
                if v["status"] == "PASS"
            }
        )
        == len(matrix)
        == 40
    )

    def group(g):
        return rows(base / (g + ".jsonl.gz"))

    for mode in ("a", "x"):
        route = group(mode + "route")
        attempts = [
            v for v in selected(route, "attempt") if v["cycle"] and v["number"] == 1
        ]
        assert (
            len({(x["cycle"], x["age"], x["server"]) for x in attempts})
            == len(attempts)
            == 8
        )
        assert all(
            x["outcome"] == "SUCCESS" and len(x["service"]) == 1 for x in attempts
        )
        assert len(selected(group(mode + "policy"), "reconfirm")) == 6
        assert len(selected(group(mode + "team"), "call")) == 18
        calls = rows(base / (mode + "load-requests.jsonl.gz"))
        windows = selected(group(mode + "load"), "window")
        assert len(windows) == 44 and sum(w["attempts"] for w in windows) == len(calls)
        for r in calls:
            if r["op"] == "call":
                assert (
                    r["phase"]["trace"] == r["trace"]
                    and r["extraUs"] == r["us"] - r["serviceUs"]
                )
                assert (
                    r["phase"]["request"] == r["gatewayId"]
                    and r["phase"]["dispatch"] > 0
                )
            assert r["outcome"] == ("DENIED" if r["op"] == "deny" else "SUCCESS")
    assert len(selected(group("history"), "transferred")) == 3
    assert len(rows(base / "queries.jsonl.gz")) == 96
    assert all(
        v["graceful"] and not v["aborted"] for v in selected(group("stop"), "stop")
    )
    assert len(selected(group("stop"), "restarted")) == 5
    assert (
        len(selected(group("ux"), "tabs"))
        == len(selected(group("ux"), "discarded"))
        == 4
    )
    actual = analyze(base)
    assert json.loads(json.dumps(actual)) == read(base / "stats.json")
    plan = (ROOT / "docs/V2.0_M7_TEST_PLAN.md").read_text("utf8")
    unique = re.findall(
        r"^\| ([BCDEF]-[TV]\d+) \| (M\d(?:-R1)?-[PV][^ ]+) \| M7-[BCDEF] \|", plan, re.M
    )
    assert len(set(k for k, _ in unique)) == len({v for _, v in unique}) == 37
    tracked = set(re.findall(r"^\| (M7-[BCDE]-(?:P\d-\d+|V\d+)) \|", plan, re.M))
    assert len(tracked) == 19
    return dict(
        sha=sha,
        latest={k: len(v) for k, v in latest.items()},
        projections=54,
        exceptions=len(matrix),
        historicalPass=33,
        verified={k: v for k, v in unique},
        followups=sorted(tracked),
        directory=page,
        paging="PASS" if page["pages"] > 1 else "NOT_RUN",
    )


if __name__ == "__main__":
    assert __debug__
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))
