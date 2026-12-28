"""M7-B local-only process ownership and redacted observation."""

from zipfile import ZipFile
import asyncio
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import psutil
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parents[2]
BIN = Path(os.environ["JAVA_HOME"]) / "bin"
JAVA = BIN / "java.exe"
TEST = ROOT / "mcp-gateway/target/test-classes"
N = "http://127.0.0.1:8848/nacos/v3/admin"
G = "http://127.0.0.1:19000/admin/mcp"
A = "http://127.0.0.1:19090/api/admin"
J = "mercury-orders"
P = "mercury-orders-python"
R = "mercury-research"
C = "mercury-customer"
POC = "mercury-python-demo"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def elapsed(t):
    return round((time.monotonic() - t) * 1000)


def text(f):
    return f.read_text("utf8", errors="replace") if f.exists() else ""


def listeners():
    return {
        c.laddr.port: c.pid
        for c in psutil.net_connections("tcp")
        if c.status == "LISTEN"
    }


PORTS = {
    7848,
    8080,
    8081,
    8082,
    8083,
    8848,
    9848,
    9849,
    19000,
    19090,
    *range(18084, 18091),
    *range(18101, 18105),
}


def jar(name):
    (path,) = list((ROOT / name / "target").glob("*.jar"))
    return path


def environment():
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            (
                "MERCURY_",
                "SPRING_",
                "NACOS_",
                "JAVA_TOOL_OPTIONS",
                "JDK_JAVA_OPTIONS",
                "_JAVA_OPTIONS",
                "PYTHONPATH",
                "VIRTUAL_ENV",
            )
        )
    }
    env.update(
        PYTHONUTF8="1",
        no_grpc_proxy="127.0.0.1,localhost",
        NO_PROXY="127.0.0.1,localhost",
    )
    return env


async def until(fn, seconds=75, why="condition"):
    start = time.monotonic()
    while elapsed(start) < seconds * 1000:
        try:
            result = await fn()
            if result:
                return result
        except (httpx.TransportError, ConnectionError):
            pass
        await asyncio.sleep(0.3)
    raise AssertionError("No convergence: " + why)


async def command(cmd, cwd, log, env=None, timeout=180):
    with log.open("wb") as fd:
        p = await asyncio.create_subprocess_exec(
            *cmd, env=env or environment(), cwd=cwd, stdout=fd, stderr=subprocess.STDOUT
        )
        code = await asyncio.wait_for(p.wait(), timeout)
        assert code == 0, (log.name, code)


async def isolate(lab):
    spi = lab.dir / "local-spi"
    spi.mkdir()
    with ZipFile(lab.release / "target/nacos-server.jar") as z:
        for n in z.namelist():
            if n.startswith("BOOT-INF/lib/grpc-") and n.endswith(".jar"):
                (spi / Path(n).name).write_bytes(z.read(n))
    await command(
        [
            BIN / "javac.exe",
            "-cp",
            "*",
            "-d",
            ".",
            Path(__file__).resolve().parent / "LoopbackProvider.java",
        ],
        spi,
        spi / "compile.log",
    )
    services = spi / "META-INF/services"
    services.mkdir(parents=True)
    (services / "io.grpc.ServerProvider").write_text("LoopbackProvider\n", "ascii")
    for f in spi.glob("*.jar"):
        f.unlink()


class Lab:
    def __init__(self, base, name, release):
        assert not PORTS.intersection(listeners()), "Test port occupied"
        assert re.fullmatch("[a-z0-9]+", name)
        self.dir = base / (name + "-" + uuid4().hex[:8])
        self.dir.mkdir()
        self.name = name
        self.release = release
        self.jobs = {}
        self.logs = []
        self.http = httpx.AsyncClient(trust_env=False, timeout=12)
        self.keys = {
            k: secrets.token_urlsafe(32)
            for k in [
                "MERCURY_INTERNAL_KEY",
                "MERCURY_CATALOG_KEY",
                "MERCURY_ADMIN_TOKEN",
                "MERCURY_ADMIN_PULL_KEY",
            ]
        }
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for k, file, data in [
            (
                "MERCURY_GATEWAY_PRIVATE_KEY",
                "sign.pem",
                key.private_bytes(
                    ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()
                ),
            ),
            (
                "MERCURY_GATEWAY_PUBLIC_KEY",
                "verify.pem",
                key.public_key().public_bytes(
                    ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo
                ),
            ),
            (
                "MERCURY_AUDIT_KEY_FILE",
                "audit.key",
                base64.b64encode(secrets.token_bytes(32)),
            ),
        ]:
            path = self.dir / file
            path.write_bytes(data)
            self.keys[k] = str(path)
        self.gheaders = {"X-Mercury-Catalog-Key": self.keys["MERCURY_CATALOG_KEY"]}
        self.version = 0
        print(self.dir, flush=True)

    def event(self, kind, **data):
        row = dict(time=now(), group=self.name, event=kind, **data)
        with (self.dir / "events.jsonl").open("a", encoding="utf8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(kind, str(data)[:160], flush=True)

    def spawn(self, label, port, args, keys=(), extra=None, python=False, nacos=False):
        assert label not in self.jobs
        ports = {port} if not nacos else {8083, 8848, 9848, 9849, 7848}
        assert not ports.intersection(listeners()), ("occupied", ports)
        marker = uuid4().hex
        home = self.dir / label
        home.mkdir(exist_ok=True)
        tmp = home / "tmp"
        tmp.mkdir(exist_ok=True)
        env = environment()
        env.update({k: self.keys[k] for k in keys})
        env.update(extra or {}, TMP=str(tmp), TEMP=str(tmp))
        stop = home / (marker + ".stop")
        log = home / (marker + ".log")
        if python:
            env["USERPROFILE"] = str(self.dir)
            cmd = [sys.executable, "-I", "-X", "utf8", "-u", *args, "--stop-file", stop]
        else:
            cmd = [
                JAVA,
                "-Xmx512m",
                "-XX:TieredStopAtLevel=1",
                "-XX:ActiveProcessorCount=2",
                "-Dfile.encoding=UTF-8",
                f"-Duser.home={home}",
                f"-Dmercury.m5.child={marker}",
                *args,
                "--spring.application.admin.enabled=true",
            ]
        start = time.monotonic()
        with log.open("wb") as fd:
            p = psutil.Popen(
                cmd,
                cwd=home,
                env=env,
                stdout=fd,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self.jobs[label] = (p, marker, stop, log, port, start, python)
        self.logs.append((label, log))
        self.event(
            "start",
            label=label,
            pid=p.pid,
            created=p.create_time(),
            cwd=label,
            marker=marker,
            port=port,
        )
        return p

    async def ready(self, label):
        p, _, _, _, port, start, _ = self.jobs[label]

        async def check():
            assert p.poll() is None, (label, p.returncode)
            if port in listeners():
                owners = [p.pid] + [c.pid for c in p.children(recursive=True)]
                ports = {k: v for k, v in listeners().items() if v in owners}
                assert port in ports, (label, port, ports)
                bound = [
                    (c.laddr.ip, c.laddr.port, c.pid)
                    for c in psutil.net_connections("tcp")
                    if c.status == "LISTEN" and c.pid in owners
                ]
                self.event(
                    "listen",
                    label=label,
                    ports=ports,
                    addresses=bound,
                    ms=elapsed(start),
                )
                return True

        await until(check, 110, label)

    async def stop(self, label, mode="normal"):
        p, marker, stop, log, port, start, py = self.jobs[label]
        if label == "nacos" and mode == "normal":
            mode = "registry-stop"
        t = time.monotonic()
        if p.poll() is None:
            assert Path(p.cwd()).resolve() == stop.parent.resolve()
            if label == "nacos":
                assert (stop.parent / "data").is_dir() and any(
                    "nacos.home=" in a and str(stop.parent) in a for a in p.cmdline()
                )
            if mode in ("crash", "registry-stop"):
                # Explicit fault injection on the owned instance, including venv launcher's interpreter.
                children = (
                    [
                        c
                        for c in p.children(recursive=True)
                        if c.name().lower() == "python.exe"
                    ]
                    if py
                    else []
                )
                if children:
                    for c in children:
                        assert marker in " ".join(c.cmdline())
                        c.kill()
                else:
                    p.kill()
            elif mode in ("normal", "disconnected"):
                if mode == "disconnected":
                    assert py and "nacos" not in self.jobs and 8848 not in listeners()
                if py:
                    stop.touch()
                else:
                    assert f"-Dmercury.m5.child={marker}" in p.cmdline()
                    try:
                        await command(
                            [
                                JAVA,
                                "-cp",
                                TEST,
                                "demo.mercury.gateway.StopM5Child",
                                str(p.pid),
                                marker,
                            ],
                            stop.parent,
                            log.with_suffix(".shutdown"),
                            timeout=45,
                        )
                    except AssertionError:
                        if "java.rmi.UnmarshalException" not in text(
                            log.with_suffix(".shutdown")
                        ):
                            raise
                        labrc = await asyncio.to_thread(p.wait, 8)
                        assert labrc == 0
                        self.event("jmx-close-race", label=label, code=labrc)
        elif mode != "rejected":
            raise AssertionError((label, "unexpected exit", p.returncode))
        rc = await asyncio.to_thread(p.wait, 65)
        del self.jobs[label]
        self.event(
            "exit",
            label=label,
            pid=p.pid,
            mode=mode,
            code=rc,
            ms=elapsed(t),
            lifeMs=elapsed(start),
        )
        assert (rc == 0) == (mode == "normal"), (label, rc)
        if mode == "disconnected":
            # Registration.close propagates a failed deregistration even after local cleanup.
            assert rc == 1 and elapsed(t) < 20000
            assert "RuntimeError: Instance cleanup failed (NacosException)" in text(log)
            self.event(
                "deregistration-failure", label=label, reason="NacosException", code=rc
            )
        assert port not in listeners(), label
        if py:
            assert not re.search(
                r"Task was destroyed|was never awaited|Unclosed client|Task exception was never retrieved",
                text(log),
            )

    async def close(self):
        errors = []
        # On recovery Nacos is the newest child but must still close last.
        rank = {"gateway": 1, "entrance": 2, "admin": 3, "nacos": 4}
        for label in sorted(
            reversed(list(self.jobs)), key=lambda name: rank.get(name, 0)
        ):
            try:
                await self.stop(label)
            except Exception as e:
                errors.append((label, type(e).__name__))
                if label in self.jobs and self.jobs[label][0].poll() is None:
                    self.event("cleanup_failure", label=label)
                    # Only clean up a failed owned fixture. Never count this as a successful stop.
                    p = self.jobs[label][0]
                    try:
                        for c in p.children(recursive=True):
                            c.kill()
                        if p.poll() is None:
                            p.kill()
                    except psutil.NoSuchProcess:
                        pass
                    p.wait(20)
        await self.http.aclose()
        for k in (
            "MERCURY_GATEWAY_PRIVATE_KEY",
            "MERCURY_GATEWAY_PUBLIC_KEY",
            "MERCURY_AUDIT_KEY_FILE",
        ):
            Path(self.keys[k]).unlink(missing_ok=True)
        left = sorted(PORTS.intersection(listeners()))
        self.event("cleanup", portsRemaining=left, errors=errors)
        assert not errors and not left, (errors, left)

    async def nacos(self):
        home = self.dir / "nacos"
        if not home.exists():
            await isolate(self)
            for file in ("conf/nacos-logback.xml", "target/nacos-server.jar"):
                dest = home / file
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.release / file, dest)
            (home / "conf/application.properties").write_text(
                "\n".join(
                    [
                        "db.pool.config.connectionTimeout=30000",
                        "server.address=127.0.0.1",
                        "nacos.server.main.port=8848",
                        "nacos.console.port=8083",
                        "nacos.core.auth.enabled=false",
                        "nacos.core.auth.admin.enabled=false",
                        "nacos.core.auth.console.enabled=false",
                        "nacos.core.auth.server.identity.key=m7",
                        "nacos.core.auth.server.identity.value="
                        + secrets.token_hex(20),
                        "nacos.core.auth.plugin.nacos.token.secret.key="
                        + base64.b64encode(secrets.token_bytes(36)).decode(),
                    ]
                ),
                "ascii",
            )
        self.spawn(
            "nacos",
            8848,
            [
                f"-Dloader.path={(self.dir / 'local-spi').as_posix()}/",
                "-Dnacos.standalone=true",
                "-Dnacos.server.ip=127.0.0.1",
                "-Dnacos.inetutils.ip-address=127.0.0.1",
                "-Dnacos.deployment.type=merged",
                "-Dnacos.remote.grpc.listen.ip=127.0.0.1",
                f"-Dnacos.home={home}",
                f"-Dspring.config.additional-location=file:{home.as_posix()}/conf/",
                f"-Dlogging.config={home}/conf/nacos-logback.xml",
                "-jar",
                home / "target/nacos-server.jar",
            ],
            nacos=True,
        )
        await self.ready("nacos")

        async def check():
            r = await self.http.get(N + "/core/state")
            return (
                r.status_code == 200
                and r.json()["data"]["version"] == "3.1.0"
                and 9848 in listeners()
                and (
                    await self.http.get(
                        N + "/ai/mcp/list?namespaceId=public&pageNo=1&pageSize=10"
                    )
                ).status_code
                == 200
            )

        await until(check, 90, "Nacos 3.1.0")
        self.event(
            "nacos-ready",
            ports={
                k: v for k, v in listeners().items() if v == self.jobs["nacos"][0].pid
            },
            ms=elapsed(self.jobs["nacos"][5]),
        )

        pid = self.jobs["nacos"][0].pid
        bound = {
            c.laddr.port: c.laddr.ip
            for c in psutil.net_connections("tcp")
            if c.pid == pid and c.status == "LISTEN"
        }
        self.event("isolation", bound=bound)
        assert bound.get(7848) == "127.0.0.1" and set(bound.values()) == {"127.0.0.1"}

    async def catalog(self):
        return (
            (await self.http.get(G + "/tools", headers=self.gheaders))
            .raise_for_status()
            .json()
        )

    async def admin(self, path, method="GET", body=None):
        r = await self.http.request(
            method,
            A + path,
            headers={"Authorization": "Bearer " + self.keys["MERCURY_ADMIN_TOKEN"]},
            json=body,
        )
        assert r.status_code == 200, (path, r.status_code, r.text[:180])
        return r.json()

    async def gateway(self, mode):
        self.spawn(
            "gateway",
            19000,
            ["-jar", jar("mcp-gateway"), "--mercury.mcp.catalog.refresh-ms=1000"],
            [
                "MERCURY_INTERNAL_KEY",
                "MERCURY_CATALOG_KEY",
                "MERCURY_AUDIT_KEY_FILE",
                "MERCURY_GATEWAY_PRIVATE_KEY",
                "MERCURY_ADMIN_PULL_KEY",
            ],
            {
                "MERCURY_MCP_PERMISSION_MODE": mode,
                "MERCURY_PERMISSIONS_FILE": str(self.dir / "policy.yml"),
            },
        )
        await self.ready("gateway")
        await self.catalog()

    async def platform(self, mode="ADMIN"):
        await self.nacos()
        self.spawn(
            "admin",
            19090,
            ["-jar", jar("admin-server")],
            [
                "MERCURY_ADMIN_TOKEN",
                "MERCURY_CATALOG_KEY",
                "MERCURY_INTERNAL_KEY",
                "MERCURY_ADMIN_PULL_KEY",
                "MERCURY_AUDIT_KEY_FILE",
            ],
        )
        self.spawn(
            "entrance",
            8080,
            ["-jar", jar("entrance-gateway")],
            ["MERCURY_INTERNAL_KEY"],
        )
        await asyncio.gather(
            self.ready("admin"), self.ready("entrance"), self.gateway(mode)
        )
