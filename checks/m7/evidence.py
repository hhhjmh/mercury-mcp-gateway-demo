"""Export observations only. Never copy a service log or a database."""

import collections
import json
import re
import sys
from pathlib import Path


def export(base, out):
    out.mkdir(exist_ok=True, parents=True)
    totals = collections.Counter()
    summaries = []
    for f in sorted(base.glob("*/events.jsonl"), key=lambda file: file.stat().st_ctime):
        rows = [json.loads(line) for line in f.read_text("utf8").splitlines()]
        if not rows:
            continue
        group = f.parent.name
        for row in rows:
            if row["event"] == "call":
                assert row["auditOutcome"] == row["expectedResult"]
                row.setdefault("sdk", {"Python": "1.30.0", "Java": "0.17.0"}[row["clientLanguage"]])
                row.setdefault("sessionClosed", True)
                row["deploymentScenario"] = row["group"]
            if row["event"] == "script" and row["script"] == 1 and "M1exit" not in row["marks"]:
                row["marks"].pop("initialize ", None)  # old observer also saw component tests
            row.pop("marker", None)

        def records(k):
            return [r for r in rows if r["event"] == k]

        calls = records("call")
        totals.update(r["auditOutcome"] for r in calls)
        first = rows[0]["time"]
        last = rows[-1]["time"]
        status = "PASS" if rows[-1]["event"] == "done" and not records("driver-stop") else "FAIL"
        summaries.append(
            dict(
                run=group,
                start=first,
                end=last,
                status=status,
                calls=len(calls),
                executions=sum(r["downstreamExecutionCount"] for r in calls),
                stops=len(records("exit")),
            )
        )
        raw = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows)
        assert not re.search(
            r"(?i)authorization|bearer |private key|eyJ[\w-]+\.[\w-]+\.|-token|[a-z]:\\\\|password|\.pem",
            raw,
        ), group
        (out / (group + ".jsonl")).write_text(raw, "utf8")
    (out / "summary.json").write_text(
        json.dumps(dict(runs=summaries, observations=totals), indent=2) + "\n", "utf8"
    )
    print(totals)
    for s in summaries:
        print(s["run"], s["status"], s["calls"], s["executions"])


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]))
