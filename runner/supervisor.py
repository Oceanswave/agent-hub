"""A single-job, network-disabled worker. No skill directory, secrets or host mounts."""

import asyncio
import contextlib
import json
import os
import resource
import shutil
import tempfile
from pathlib import Path

SOCKET = Path(os.getenv("HUB_SOCKET", "/ipc/worker.sock"))
RUNTIME = shutil.which("deno")
SCRIPT = Path(__file__).resolve().with_name("isolate.js")
FLAGS = [
    "run",
    "--no-prompt",
    "--no-remote",
    "--no-npm",
    "--no-config",
    "--no-lock",
    "--no-code-cache",
    "--deny-net",
    "--deny-env",
    "--deny-read",
    "--deny-write",
    "--deny-run",
    "--deny-sys",
    "--deny-import",
    "--deny-ffi",
    "--v8-flags=--max-old-space-size=64",
]
SLOT = asyncio.Lock()


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))


async def frame(reader, limit):
    msg = await reader.readline()
    if not msg or not msg.endswith(b"\n") or len(msg) > limit:
        raise ValueError("Frame too large or empty")
    return msg


async def exchange(reader, writer):
    first = await frame(reader, 32768)
    with tempfile.TemporaryDirectory() as root:
        proc = await asyncio.create_subprocess_exec(
            RUNTIME,
            *FLAGS,
            str(SCRIPT),
            cwd=root,
            env={"DENO_DIR": root, "DENO_NO_UPDATE_CHECK": "1", "HOME": root},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            preexec_fn=limits,
            limit=65536,
        )
        try:
            proc.stdin.write(first)
            await proc.stdin.drain()
            for _ in range(9):
                packet = await frame(proc.stdout, 65536)
                writer.write(packet)
                await writer.drain()
                if "call" not in json.loads(packet):
                    return
                proc.stdin.write(await frame(reader, 524288))
                await proc.stdin.drain()
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            await proc.communicate()


async def client(reader, writer):
    try:
        try:
            await asyncio.wait_for(SLOT.acquire(), timeout=3)
        except TimeoutError:
            writer.write(b'{"error":"Worker busy"}\n')
            await writer.drain()
            return
        try:
            async with asyncio.timeout(26):
                await exchange(reader, writer)
        finally:
            SLOT.release()
    except (ValueError, TypeError, TimeoutError, OSError, RecursionError):
        pass
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()


async def main():
    if not RUNTIME:
        raise SystemExit("Deno missing")
    os.umask(0o077)
    if SOCKET.is_socket():
        SOCKET.unlink()
    async with await asyncio.start_unix_server(
        client, path=SOCKET, limit=524288, backlog=8
    ) as server:
        print("Code Mode worker ready")
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
