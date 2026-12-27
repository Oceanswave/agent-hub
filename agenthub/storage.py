"""Small, private, crash-safe files. No pickle, evaluation, shell expansion or stdout."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import tempfile
import tomllib
from pathlib import Path

MAX_CONFIG = 8 * 1024 * 1024
MAX_INDEX = 64 * 1024 * 1024
MAX_FILE = 1024 * 1024
SECRET = re.compile(
    rb"(?i)(?:-----BEGIN (?:[^\r\n]* )?PRIVATE KEY|(?:sk-|gh[pousr]_|github_pat_|tskey-|xox[bpars]-|AIza|glpat-|npm_)[a-z0-9_-]{15,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|Bearer\s+\S{8,}|https?://[^ /\n]+:[^ /\n]+@"
    rb"|[?&](?:key|api_key|token|access_token|signature|sig)=[^\s&#]{6,}"
    rb"|eyJ[0-9a-z_-]{12,}\.[0-9a-z_-]{12,}\.[0-9a-z_-]{10,}"
    rb'|(?:api[_-]?key|password|secret|access[_-]?token|authorization|refresh[_-]?token|private[_-]?key)["\x27]?\s*[:=]\s*["\x27]?[^\s"\x27,{}]{6,})'
)
PRIVATE_NAMES = re.compile(
    r"(?i)(?:^|[._-])(?:id_rsa|id_ed25519|credentials?|auth|secrets?|tokens?|passw(?:or)?d|cookies?|sessions?|keychain|keys?|env)(?:$|[._-])"
)
SKIP = {
    ".git",
    "node_modules",
    "vendor",
    "venv",
    "__pycache__",
    "dist",
    "build",
    "target",
}
TEXT = {
    ".md",
    ".mdx",
    ".txt",
    ".rst",
    ".yaml",
    ".yml",
    ".toml",
    ".csv",
    ".json",
    ".js",
    ".ts",
    ".mjs",
    ".py",
    ".sh",
    ".html",
    ".css",
    ".swift",
    ".xml",
    ".tsx",
    ".jsx",
    ".srt",
}


def safe_string(name, limit=100):
    return (
        isinstance(name, str)
        and 0 < len(name) <= limit
        and name.isprintable()
        and not SECRET.search(name.encode())
    )


def valid_name(name):
    return safe_string(name, 120) and bool(re.fullmatch(r"[a-zA-Z0-9_.:@-]+", name))


def ensure_private(folder: Path):
    folder.mkdir(exist_ok=True, parents=True, mode=0o700)
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Select a private local directory")
    info = folder.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(
            "State must be owned by the current user with directory mode 0700"
        )


def read_bytes(path: Path, size=MAX_CONFIG, *, private=False):
    """Require a stable file. Reopen if an atomic refresh unlinked the old inode."""

    def validate(info):
        if not stat.S_ISREG(info.st_mode) or info.st_size > size:
            raise ValueError("Expected a size-bounded regular file")
        if private and (
            info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink > 1
        ):
            raise ValueError(
                "Expected a private regular file owned by the current user"
            )

    for _ in range(3):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            before = os.fstat(fd)
            validate(before)
            if not before.st_nlink:
                continue
            data = f.read(size + 1)
            after = os.fstat(fd)
            validate(after)
            if not after.st_nlink:
                continue
            if (
                len(data) != before.st_size
                or before.st_size != after.st_size
                or after.st_mtime_ns != before.st_mtime_ns
            ):
                raise ValueError("File changed during read")
            return data
    raise ValueError("File was repeatedly replaced during read")


def private_json(path: Path, default=None):
    try:
        return json.loads(
            read_bytes(path, MAX_INDEX, private=True), object_pairs_hook=unique_object
        )
    except FileNotFoundError:
        return default


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate object key")
    return result


def config(path: Path):
    raw = read_bytes(path).decode("utf-8-sig")
    if not raw.strip():
        raise ValueError("Incomplete settings file")
    if path.suffix == ".toml":
        return tomllib.loads(raw)
    try:
        return json.loads(raw, object_pairs_hook=unique_object)
    except json.JSONDecodeError:
        if path.suffix in {".jsonc", ".json5"} or path.name in {
            "mcp.json",
            "settings.json",
        }:
            import json5

            return json5.loads(raw, allow_duplicate_keys=False)
        raise


def atomic(path: Path, data: bytes, *, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing a linked output")
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, prefix=".pending-"
    ) as temporary:
        name = Path(temporary.name)
        try:
            os.fchmod(temporary.fileno(), mode)
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def encode(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def write_json(path: Path, data):
    raw = encode(data)
    if len(raw) > MAX_INDEX:
        raise ValueError("Index too large")
    atomic(path, raw)


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def stamp(path: Path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)


@contextlib.contextmanager
def exclusive(path: Path, *, wait=True):
    import fcntl

    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        s = os.fstat(fd)
        if s.st_uid != os.getuid() or not stat.S_ISREG(s.st_mode) or s.st_mode & 0o077:
            raise ValueError("Expected a private lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def relative_member(name):
    return (
        safe_string(name, 480)
        and not name.startswith("/")
        and "\\" not in name
        and all(
            part and not part.startswith(".") and part not in SKIP
            for part in name.split("/")
        )
    )


def read_regular_member(root: Path, name: str):
    """Open each segment relative to a verified directory, without following links."""
    if not relative_member(name) or root.resolve(strict=True) != root:
        raise ValueError("Invalid member")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    current = os.open(root, flags)
    try:
        for part in name.split("/")[:-1]:
            nxt = os.open(part, flags, dir_fd=current)
            os.close(current)
            current = nxt
        fd = os.open(
            name.split("/")[-1],
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=current,
        )
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > MAX_FILE
            ):
                raise ValueError("Only bounded regular files")
            data = f.read(MAX_FILE + 1)
            if len(data) > MAX_FILE or os.fstat(fd).st_mtime_ns != info.st_mtime_ns:
                raise ValueError("Unstable file")
    finally:
        os.close(current)
    return data


def read_member(root: Path, name: str, *, binary=False):
    if any(PRIVATE_NAMES.search(p) for p in name.split("/")):
        raise ValueError("Private filename")
    if Path(name).suffix.lower() not in (TEXT | ({".png"} if binary else set())):
        raise ValueError("Unsupported member")
    data = read_regular_member(root, name)
    if SECRET.search(data):
        raise ValueError("Sensitive example")
    if not (binary and name.endswith(".png") and data.startswith(b"\x89PNG\r\n\x1a\n")):
        data.decode("utf-8")
        if b"\0" in data:
            raise ValueError("Binary file")
    return data
