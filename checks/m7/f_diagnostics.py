"""Keep diagnostic failures separate from final candidate observations."""

from pathlib import Path
import shutil
import re
import sys
from f_export import archive, save
from f_stats import rows

KEEP = set(
    """baseline start listen nacos-ready isolation exit cleanup duration failure done first attempt cycle recovery subsequent control probe new-probe stop restarted wire shutdown-request journal stop-observation long-reply selection screen web-exit chrome discarded tabs""".split()
)


def collect(base, out):
    out.mkdir(parents=True)
    report = []
    for stage in ("baseline", "diag", "compare", "post1"):
        folder = base if stage == "baseline" else base / stage
        for file in sorted(folder.glob("*-????????/events.jsonl")):
            data = rows(file)
            name = data[0]["group"]
            if name not in {"xroute", "aroute", "outage", "stop", "stall", "ux"}:
                continue
            assert any(r["event"] == "cleanup" for r in data)
            run = file.parent.name
            key = stage + "-" + run
            values = [r for r in data if r["event"] in KEEP]
            for log in (file.parent / "gateway").glob("*.log"):
                for line in log.read_text("utf8", errors="replace").splitlines():
                    if "mcp timing trace=" in line:
                        values.append(
                            dict(
                                event="segment",
                                **dict(
                                    re.findall(
                                        r"(\w+)=(\S+)", line.split("mcp timing ")[1]
                                    )
                                ),
                            )
                        )
                    if "MCP audit shutdown queued=" in line:
                        values.append(
                            dict(
                                event="writer",
                                **dict(
                                    re.findall(
                                        r"(\w+)=(\S+)",
                                        line.split("MCP audit shutdown ")[1],
                                    )
                                ),
                            )
                        )
            for log in (file.parent / "entrance").glob("*.log"):
                for line in log.read_text("utf8", errors="replace").splitlines():
                    if "entrance traceId=" in line and "outcome=failed" in line:
                        values.append(
                            dict(
                                event="upstream",
                                **dict(
                                    re.findall(
                                        r"(\w+)=(\S+)",
                                        line.split("entrance ")[-1],
                                    )
                                ),
                            )
                        )
            archive(out / (key + ".jsonl.gz"), values)
            if name == "ux":
                shutil.copy(file.parent / "history.png", out / (key + ".png"))
            first = [
                v
                for v in values
                if v["event"] == "first"
                or v["event"] == "attempt"
                and v["cycle"]
                and v["number"] == 1
            ]
            report.append(
                dict(
                    run=key,
                    start=data[0]["time"],
                    end=data[-1]["time"],
                    sha=data[0].get("sha")
                    or data[0].get("product")
                    or data[0].get("commit"),
                    exit="done" if data[-1]["event"] == "done" else "failed",
                    first=len(first),
                    success=sum(v["outcome"] == "SUCCESS" for v in first),
                    timeout=sum(
                        bool(v.get("timeout") or v.get("aborted"))
                        for v in values
                        if v["event"] in ("stop", "stop-observation")
                    ),
                )
            )
    save(out / "runs.json", report)


if __name__ == "__main__":
    collect(Path(sys.argv[1]), Path(sys.argv[2]))
