"""Stopped copies only. Raw query output is temporary and never an export."""

import json
import shutil
import hashlib
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile
from host import BIN, JAVA, jar, command


async def setup(root):
    tools = root / "dbtools"
    if (tools / "ReadE.class").exists():
        return
    tools.mkdir(exist_ok=True)
    with ZipFile(jar("admin-server")) as z:
        for entry in z.namelist():
            if "/h2-" in entry or "/jackson-" in entry:
                (tools / Path(entry).name).write_bytes(z.read(entry))
    await command(
        [
            BIN / "javac.exe",
            "-cp",
            "*",
            "-d",
            ".",
            Path(__file__).with_name("ReadE.java").resolve(),
        ],
        tools,
        tools / "compile.log",
    )


async def db(root, path, tag, tables=(), sql=None):
    await setup(root)
    tools = root / "dbtools"
    target = root / (tag + ".query")
    params = [
        JAVA,
        "-Dfile.encoding=UTF-8",
        "-XX:TieredStopAtLevel=1",
        "-cp",
        f"{tools};{tools}/*",
        "ReadE",
        path,
    ]
    if sql:
        fixture = root / (tag + ".sql")
        fixture.write_text(sql, "utf8")
        params += ["fixture", fixture]
    else:
        params += ["read", *tables]
    await command(params, root, target)
    data = defaultdict(list)
    for line in target.read_text("utf8").splitlines():
        r = json.loads(line)
        data[r["table"]].append(r["row"])
    return data


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def copy(root, source, name):
    target = root / (name + ".mv.db")
    assert not target.exists()
    shutil.copyfile(source, target)
    assert digest(source) == digest(target)
    return root / name


async def inspect(root, source, name, tables):
    return await db(root, copy(root, source, name), name, tables)
