"""Verify distributions against the release tree before uploading them."""

import hashlib
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
ASSETS = {
    "agenthub/site/" + n for n in ("app.js", "index.html", "style.css", "icon.svg")
} | {
    "agenthub/native_delivery.swift",
    "agenthub/native_delivery.py",
    "agenthub/native_ready.py",
}
BLOCKED = {
    "private",
    "data",
    "profiles",
    "state",
    ".env",
    ".git",
    ".venv",
    ".agent-hub",
    "__pycache__",
    "catalog.json",
    "servers.lock.json",
    "node_modules",
}


def verify(name, content):
    path = PurePosixPath(name)
    assert not (path.is_absolute() or set(path.parts) & (BLOCKED | {".."}))
    assert not name.endswith((".auth.json", ".pem", ".key", ".pyc", ".log"))
    if (
        path.parts[0] == "agenthub"
        or name not in {"PKG-INFO"}
        and ".dist-info/" not in name
    ):
        original = ROOT / name
        assert (
            original.is_file()
            and not original.is_symlink()
            and original.read_bytes() == content
        ), name


def main():
    [wheel] = DIST.glob("*.whl")
    [source] = DIST.glob("*.tar.gz")
    with zipfile.ZipFile(wheel) as archive:
        names = {n for n in archive.namelist() if not n.endswith("/")}
        assert ASSETS <= names and any(n.endswith("/licenses/LICENSE") for n in names)
        for name in names:
            assert name.startswith("agenthub/") or ".dist-info/" in name
            verify(name, archive.read(name))
    with tarfile.open(source, "r:gz") as archive:
        files = set()
        for member in archive:
            if member.isdir():
                continue
            assert member.isfile()
            name = member.name.partition("/")[2]
            verify(name, archive.extractfile(member).read())
            files.add(name)
        assert (
            ASSETS
            | {
                "LICENSE",
                "Dockerfile",
                "compose.yaml",
                "examples/registry.toml",
                "runner/isolate.js",
            }
            <= files
        )
    for path in (wheel, source):
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name, sep="  ")


if __name__ == "__main__":
    main()
