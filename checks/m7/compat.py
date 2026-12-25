import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from host import BIN, JAVA, jar


def check(base):
    # Model a future incompatible superclass in a separate JVM. Never alter an installed jar.
    with TemporaryDirectory(dir=base) as temp:
        cwd = Path(temp)
        with ZipFile(jar("examples/order-mcp-server")) as z:
            for path in z.namelist():
                if path.startswith("BOOT-INF/lib/") and path.endswith(".jar"):
                    (cwd / Path(path).name).write_bytes(z.read(path))
        stub = cwd / "NacosMcpOperationService.java"
        stub.write_text(
            """package com.alibaba.cloud.ai.mcp.nacos.service;
public class NacosMcpOperationService {
    public NacosMcpOperationService(java.util.Properties p) {}
}
""",
            encoding="ascii",
        )
        main = cwd / "Unsupported.java"
        main.write_text(
            """package demo.mercury.starter;
public class Unsupported {
    public static void main(String[] args) throws Exception {
        try {
            new MercuryRegistryOperations(new java.util.Properties(), null, java.util.List.of());
            throw new AssertionError("adapter opened");
        } catch (IllegalStateException failure) {
            if (!"Unsupported Alibaba registry client".equals(failure.getMessage())) throw failure;
            System.out.println("PASS missing NamingService rejected before registration");
        }
    }
}
""",
            encoding="ascii",
        )
        cp = "." + os.pathsep + "*"
        subprocess.run(
            [BIN / "javac.exe", "-proc:none", "-cp", cp, "-d", ".", stub, main], cwd=cwd, check=True
        )
        subprocess.run(
            [JAVA, "-cp", cp, "demo.mercury.starter.Unsupported"], cwd=cwd, check=True, timeout=20
        )


if __name__ == "__main__":
    import sys

    check(Path(sys.argv[1]))
