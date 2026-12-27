"""One short-lived, owner-only Unix socket per request. No TCP, queue file or daemon."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import secrets
import socket
import stat
from pathlib import Path

from .storage import digest, ensure_private, unique_object

WIRE_LIMIT = 80 * 1024
TIMEOUT = 45
TICKET = re.compile(r"[0-9a-f]{48}")


def token():
    return secrets.token_hex(24)


def address(state: Path, ticket: str) -> Path:
    if not TICKET.fullmatch(ticket):
        raise ValueError("Invalid ticket")
    ensure_private(state)
    # Do not expose a usable ticket through a directory listing. Use a short
    # pathname even when the installation lives in a deep home directory.
    folder = state / "ipc"
    suffix = "n-" + digest(ticket)[:28]
    if len(os.fsencode(folder / suffix)) > 102:
        root = Path("/tmp").resolve(strict=True)
        st = root.stat()
        if st.st_uid != 0 or (st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX):
            raise ValueError("Unsafe runtime directory")
        folder = root / f".agent-hub-{os.getuid()}-{digest(str(state.resolve()))[:20]}"
    if len(os.fsencode(folder / suffix)) > 102:
        raise ValueError("Unix socket path too long")
    ensure_private(folder)
    return folder / suffix


def identity(path):
    info = path.lstat()
    if (
        not stat.S_ISSOCK(info.st_mode)
        or info.st_mode & 0o077
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
    ):
        raise ValueError("Not a private socket")
    return info.st_dev, info.st_ino


def frame(data):
    raw = json.dumps(
        data, allow_nan=False, ensure_ascii=False, separators=(",", ":")
    ).encode()
    if len(raw) > WIRE_LIMIT:
        raise ValueError("Message too large")
    return len(raw).to_bytes(4, "big") + raw


async def read(reader):
    length = int.from_bytes(await reader.readexactly(4), "big")
    if not 1 < length <= WIRE_LIMIT:
        raise ValueError("Invalid message length")
    data = json.loads(await reader.readexactly(length), object_pairs_hook=unique_object)
    if not isinstance(data, dict):
        raise TypeError("Expected an object")
    return data


async def exchange(state, ticket, data):
    path = address(state, ticket)
    original = identity(path)
    async with asyncio.timeout(TIMEOUT):
        reader, writer = await asyncio.open_unix_connection(path)
        try:
            if identity(path) != original:
                raise ValueError("Endpoint changed")
            writer.write(frame(dict(data, ticket=ticket)))
            await writer.drain()
            reply = await read(reader)
            if reply.get("ok") is not True or not isinstance(
                reply.get("response"), dict
            ):
                raise ValueError("Unavailable")
            return reply["response"]
        finally:
            writer.close()


class Endpoint:
    """Never unlink a preexisting path, even if an older process exited abruptly."""

    def __init__(self, state, ticket):
        self.path = address(state, ticket)
        self.inode = None
        self.server = None
        self.pending = set()

    async def listen(self, handle):
        async def respond(reader, writer):
            task = asyncio.current_task()
            if len(self.pending) >= 4 or not self.server:
                writer.close()
                return
            self.pending.add(task)
            try:
                # No exception or payload is printed to an MCP server log.
                async with asyncio.timeout(TIMEOUT):
                    try:
                        result = await handle(await read(reader))
                        data = frame({"ok": True, "response": result})
                    except Exception:  # noqa: BLE001 - untrusted input and diagnostics must remain private
                        data = frame({"ok": False})
                    writer.write(data)
                    await writer.drain()
            except OSError:
                # Timeouts and disconnected local clients have no safe reply channel.
                return
            finally:
                self.pending.discard(task)
                writer.close()

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(os.fspath(self.path))
            os.chmod(self.path, 0o600)
            self.inode = identity(self.path)
            sock.setblocking(False)
            # Supply a bound socket. Passing a path to asyncio can delete an
            # existing socket. On 3.13 use our inode check for cleanup.
            self.server = await asyncio.start_unix_server(
                respond, sock=sock, backlog=4, **cleanup_options()
            )
        except BaseException:
            sock.close()
            self.close()
            raise

    def close(self):
        if self.server:
            self.server.close()
            self.server = None
        for task in tuple(self.pending):
            if task is not asyncio.current_task():
                task.cancel()
        with contextlib.suppress(OSError, ValueError):
            if self.inode and self.inode == identity(self.path):
                self.path.unlink()
        self.inode = None


def cleanup_options():
    import sys

    return {"cleanup_socket": False} if sys.version_info >= (3, 13) else {}
