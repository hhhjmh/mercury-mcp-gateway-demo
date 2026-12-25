"""Canary checks on local outputs, including read-only H2 query exports. No matching bytes printed."""

from collections import Counter
from pathlib import Path
import json
import re
import sys
import gzip
from review import SECRET


def scan(base, delivery=None):
    counts = Counter()
    skip = Counter()
    hits = []
    marks = {}
    for path in base.glob("*-????????/canaries.json"):
        for k, v in json.loads(path.read_bytes()).items():
            marks[v.encode()] = k
    assert set(marks.values()) == {
        "argument",
        "result",
        "exception",
        "identity",
        "credential",
        "key",
    }
    pattern = re.compile(b"|".join(map(re.escape, marks)))
    assert all(pattern.search(k)[0] == k for k in marks) and SECRET.search(
        b"Bearer synthetic"
    )

    def test(path, kind):
        b = gzip.open(path).read() if path.suffix == ".gz" else path.read_bytes()
        counts[kind] += 1
        counts["bytes"] += len(b)
        for name, rule in [("pattern", SECRET), ("canary", pattern)]:
            for match in rule.finditer(b):
                hits.append(
                    dict(
                        file=str(
                            path.relative_to(base if kind != "delivery" else delivery)
                        ),
                        line=1 + b.count(b"\n", 0, match.start()),
                        marker=marks.get(match[0], name),
                    )
                )

    for root in [
        *base.glob("*-????????"),
        *base.glob("journal?"),
        *base.glob("s/.demo-runtime/m[56]-*"),
    ]:
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            if f.name in (
                "canaries.json",
                "audit.key",
                "k",
                "short",
                "format",
                "private.pem",
                "public.pem",
                "policy.yml",
                "v1.yml",
            ) or f.suffix in (".sql", ".backup", ".stop", ".pem"):
                skip["input"] += 1
            elif (
                f.suffix
                in (
                    ".query",
                    ".json",
                    ".jsonl",
                    ".out",
                    ".err",
                    ".shutdown",
                    ".txt",
                    ".gz",
                )
                or ".log" in f.name.lower()
                or f.name == "LOG"
                or f.name.startswith("LOG.old")
                or f.suffix == ".0"
                or f.name in ("counter", "release", "derby.log")
            ):
                test(
                    f,
                    "query"
                    if f.suffix == ".query" or f.name == "local.json"
                    else "events"
                    if f.suffix == ".jsonl"
                    else "runtime",
                )
            else:
                skip[f.suffix or "extensionless"] += 1
    for f in base.glob("*.log"):
        test(f, "console")
    if delivery:
        for f in delivery.rglob("*"):
            if f.is_file():
                test(f, "delivery")
    assert counts["runtime"] and counts["query"] and counts["console"]
    report = dict(
        counts=counts,
        skippedByType=skip,
        positiveChecks=len(marks) + 1,
        types=sorted(set(marks.values())),
        hits=hits,
    )
    if hits:
        print(len(hits), hits[:4])
        raise AssertionError("Review matches locally")
    return report


if __name__ == "__main__":
    print(scan(Path(sys.argv[1])))
