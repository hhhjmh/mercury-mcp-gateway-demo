"""Recompute all distributions from individual samples. Standard library, not log summaries."""

import json
import gzip
import sys
import math
from collections import Counter, defaultdict
from pathlib import Path


def rows(path):
    with (gzip.open if path.suffix == ".gz" else open)(
        path, "rt", encoding="utf8"
    ) as stream:
        return [json.loads(line) for line in stream]


def dist(values):
    a = sorted(values)
    if not a:
        return None
    return dict(
        n=len(a),
        min=a[0],
        max=a[-1],
        **{f"p{p}": a[math.ceil(p * len(a) / 100) - 1] for p in (50, 95, 99)},
    )


def resource(events):
    groups = defaultdict(list)
    for row in events:
        if row["event"] == "resources":
            groups[row["window"]].append(row)
    summaries = []
    for name, items in groups.items():
        procs = {}
        for k in items[0]["procs"]:
            points = [(r["at"], r["procs"][k]) for r in items if k in r["procs"]]
            cpu = [
                round(1e8 * (b["cpuSec"] - a["cpuSec"]) / (t - s), 2)
                for (s, a), (t, b) in zip(points, points[1:])
                if a["pid"] == b["pid"]
            ]
            procs[k] = {
                "cpuPct": dist(cpu),
                **{
                    key: dist(v[key] for _, v in points)
                    for key in ("rss", "threads", "handles", "tcp")
                },
            }
        summaries.append(
            dict(
                window=name,
                costUs=dist(r["costUs"] for r in items),
                queueMax=max(r["journal"]["queued"] for r in items),
                system=dist(r["systemCPU"] for r in items),
                procs=procs,
            )
        )
    return summaries


def load(requests, events):
    assert len(set(v["trace"] for v in requests)) == len(requests)
    windows = {r["label"]: r for r in events if r["event"] == "window"}
    obs = defaultdict(list)
    for v in requests:
        obs[v["window"]].append(v)
    assert set(obs) == set(windows)
    result = {}
    for key, items in obs.items():
        win = windows[key]
        assert len(items) == win["attempts"]
        assert all(
            win["start"] <= v["start"] <= v["end"] <= win["end"]
            and v["us"] == v["end"] - v["start"]
            for v in items
        )

        def summary(group):
            metrics = defaultdict(list)
            counts = Counter()
            for row in group:
                counts[row["outcome"]] += 1
                for field in [
                    "us",
                    "entryUs",
                    "gatewayUs",
                    "serviceUs",
                    "extraUs",
                    "gatewayExtraUs",
                ]:
                    if field in row:
                        metrics[field].append(row[field])
                prev = 0
                for stage in (
                    "select",
                    "check",
                    "create",
                    "init",
                    "verify",
                    "dispatch",
                    "reply",
                    "close",
                    "end",
                ):
                    if "phase" not in row:
                        break
                    at = row["phase"][stage]
                    assert at >= prev, (stage, at, prev)
                    metrics[stage].append(at - prev)
                    prev = at
            complete = [v for v in group if v["end"] <= win["cutoff"]]
            seconds = (win["cutoff"] - win["start"]) / 1e6
            return dict(
                started=len(group),
                completed=len(complete),
                seconds=seconds,
                sessions=len({v["session"] for v in group}),
                outcomes=counts,
                errorRate=(len(group) - counts["SUCCESS"] - counts["DENIED"])
                / len(group),
                qps=round(
                    sum(r["outcome"] == "SUCCESS" for r in complete) / seconds, 3
                ),
                us={k: dist(v) for k, v in metrics.items()},
            )

        split = defaultdict(list)
        for row in items:
            split[row["op"] + "/" + row["server"]].append(row)
        result[key] = dict(
            total=summary(items), byMethod={k: summary(v) for k, v in split.items()}
        )
    return result


def policy(events):
    ans = {}
    for row in events:
        if row["event"] != "reads":
            continue
        samples = row["records"]
        split = {}
        for code in (200, 304):
            series = [v for v in samples if v["code"] == code]
            assert series
            split[code] = {
                k: dist(v[k] for v in series)
                for k in ("bytes", "read", "compare", "parse")
            }
        rate = row["refresh"]
        measures = defaultdict(list)
        for item in events:
            if item["event"] == "policy" and item["refresh"] == rate:
                measures[str(item["rules"]) + "/" + str(item["allow"])].append(item)
        assert len(measures) == 6 and all(len(v) == 2 for v in measures.values())
        ans[rate] = dict(
            totalBytes=sum(v["bytes"] for v in samples),
            first=samples[0]["epoch"],
            last=samples[-1]["epoch"],
            source=split,
            delaysMs={
                k: {
                    a: dist(r[a] for r in series)
                    for a in ("writeMs", "visibleMs", "proofMs")
                }
                for k, series in measures.items()
            },
        )
    return ans


def analyze(folder):
    report = {}
    for name in ("aload", "xload", "apolicy", "xpolicy"):
        events = rows(folder / (name + ".jsonl.gz"))
        data = (
            load(rows(folder / (name + "-requests.jsonl.gz")), events)
            if name.endswith("load")
            else policy(events)
        )
        report[name] = dict(serie=data, resources=resource(events))
    return report


if __name__ == "__main__":
    assert __debug__
    print(json.dumps(analyze(Path(sys.argv[1])), ensure_ascii=False))
