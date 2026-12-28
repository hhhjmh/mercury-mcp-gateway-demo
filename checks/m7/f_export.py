"""Export only approved event fields. Never copy service logs, application secrets or databases."""

from pathlib import Path
import gzip
import hashlib
import json
import re
import sys
import shutil
from review import SECRET, scan
from f_stats import rows, analyze


def scrub(value):
    if isinstance(value, list):
        return [scrub(i) for i in value]
    if not isinstance(value, dict):
        return value
    return {
        k: scrub(v)
        for k, v in value.items()
        if k
        not in {
            "marker",
            "validator",
            "payload",
            "draft_payload",
            "note",
            "review_note",
            "body",
            "authorization",
            "secret",
            "sessionId",
            "token",
            "password",
            "keyId",
            "headers",
        }
    }


def save(path, obj):
    data = json.dumps(obj, ensure_ascii=False, indent=2).encode() + b"\n"
    assert not SECRET.search(data)
    path.write_bytes(data)


def archive(path, records):
    with (
        path.open("xb") as target,
        gzip.GzipFile(mode="wb", fileobj=target, mtime=0) as file,
    ):
        for r in records:
            data = json.dumps(
                scrub(r), ensure_ascii=False, separators=(",", ":")
            ).encode()
            assert not SECRET.search(data) and not re.search(
                rb"(?i)[a-z]:\\\\|\.pem|password", data
            ), path.name
            file.write(data + b"\n")


def dataset(folder, name):
    (root,) = folder.glob(name + "-????????")
    events = rows(root / "events.jsonl")
    assert events[-1]["event"] == "done" and not any(
        r["event"] == "failure" for r in events
    )
    assert any(
        r["event"] == "cleanup" and not r["portsRemaining"] and not r["errors"]
        for r in events
    )
    return root, events


def export(base, out):
    assert __debug__
    out.mkdir(parents=True)
    sha = (base / "sha").read_text().strip()
    index = rows(base / "end.jsonl")
    assert len(index) == len(rows(base / "start.jsonl"))
    for r in index:
        assert sha == r["sha"]
        r["argv"] = [
            re.split(r"[/\\]", v)[-1] if re.search(r"[A-Za-z]:", v) else v
            for v in r["argv"]
        ]
    save(out / "steps.json", index)
    for f in ["tree.txt", "artifacts.json", "sha"]:
        shutil.copyfile(base / f, out / f)
    for name, src in [
        ("B", base / "B/export"),
        ("C", next((base / "C").glob("*-redacted"))),
        ("D", base / "D/export"),
        ("E", base / "redacted"),
    ]:
        assert (src / "summary.json").is_file()
        shutil.copytree(src, out / name)
    components = {}
    for tag in ("component", "reverse"):
        for i in (1, 2, 3, 5, 6):
            key = tag + str(i)
            lines = (base / (key + ".log")).read_text("utf8", errors="replace")
            components[key] = re.findall(
                r"(\w+Checks) exit=(\d+) elapsedMs=(\d+)", lines
            )
            assert len(components[key]) == {1: 3, 2: 1, 3: 1, 5: 5, 6: 3}[i] and all(
                code == "0" for _, code, _ in components[key]
            )
    from xml.etree import ElementTree

    for k, xml in enumerate(
        sorted((base / "s/.demo-runtime").glob("m4-*/results.xml"))
    ):
        cases = ElementTree.parse(xml).findall(".//testcase")
        assert all(v.find("failure") is None and v.find("error") is None for v in cases)
        components["pytest" + str(k)] = [
            dict(
                name=v.attrib["name"],
                status="NOT_RUN" if v.find("skipped") is not None else "PASS",
            )
            for v in cases
        ]
    assert "pytest1" in components
    save(out / "components.json", components)
    details = []
    counts = scan(base / "F")
    for group in (
        "xroute aroute stop apolicy xpolicy history aload xload ateam xteam ux".split()
    ):
        root, events = dataset(base / "F", group)
        assert (events[0].get("sha") or events[0].get("commit")) == sha
        details.append(
            dict(
                run=root.name,
                start=events[0]["time"],
                end=events[-1]["time"],
                events=len(events),
            )
        )
        archive(out / (group + ".jsonl.gz"), events)
        if group.endswith("load"):
            archive(out / (group + "-requests.jsonl.gz"), rows(root / "joined.jsonl"))
        if group == "ux":
            shutil.copy(root / "history.png", out)
    save(out / "F.json", details)
    save(out / "stats.json", analyze(out))
    queries = [
        json.loads(line[2:])
        for line in (base / "journalF/writer.log").read_text("utf8").splitlines()
        if line.startswith("F ")
    ]
    assert len(queries) == 96
    archive(out / "queries.jsonl.gz", queries)
    hashes = {}
    for path in out.rglob("*"):
        if path.is_file():
            raw = path.read_bytes()
            data = gzip.decompress(raw) if path.suffix == ".gz" else raw
            assert not SECRET.search(data), path.name
            hashes[path.relative_to(out).as_posix()] = hashlib.sha256(raw).hexdigest()
    save(out / "verified.json", dict(scanned=counts, files=hashes))


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]))
