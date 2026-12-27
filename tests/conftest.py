import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from agenthub.publish import Publisher
from agenthub.sources import Settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def independent(monkeypatch, tmp_path):
    # Tests must never scan the developer's or runner's real client settings.
    monkeypatch.setenv("HOME", str(tmp_path))
    for k in ("AGENT_HUB_HOME", "AGENT_HUB_CONFIG", "HUB_AUDIT_HASHES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HUB_PROFILES", str(tmp_path / "profiles"))


@pytest.fixture
def local(tmp_path):
    return Settings(tmp_path, tmp_path / "state", delay=0.13, fallback=1)


@pytest.fixture
def examples(tmp_path):
    p = tmp_path / "examples"
    shutil.copytree(ROOT / "examples", p)
    return p / "registry.toml"


@pytest.fixture
def publisher(tmp_path):
    return Publisher(tmp_path / "state", tmp_path / "data")


@pytest.fixture
def published(publisher, examples):
    planned = publisher.plan(examples)
    publisher.publish(examples, planned["revision"])
    return publisher


@pytest.fixture(scope="session")
def worker():
    from agenthub import codemode, gateway

    if not shutil.which("deno"):
        if os.getenv("REQUIRE_DENO"):
            pytest.fail("Install Deno to run worker tests")
        pytest.skip("No Deno runtime")
    with tempfile.TemporaryDirectory(prefix="ah-", dir="/tmp") as d:
        socket = Path(d) / "worker.sock"
        env = {"PATH": os.environ["PATH"], "HUB_SOCKET": str(socket)}
        proc = subprocess.Popen(
            [sys.executable, "-I", "-B", "runner/supervisor.py"], env=env, cwd=ROOT
        )
        old = codemode.SOCKET, gateway.SOCKET
        try:
            for _ in range(250):
                if socket.is_socket():
                    break
                assert proc.poll() is None
                time.sleep(0.04)
            assert socket.is_socket()
            codemode.SOCKET = gateway.SOCKET = socket
            yield socket
        finally:
            codemode.SOCKET, gateway.SOCKET = old
            proc.terminate()
            try:
                proc.wait(6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
