"""One-shot calls between two already participating stdio connections.

A recipient explicitly waits for one named sender. The only discovery metadata
is a timestamp in a user-owned directory. The pickup ticket travels in memory.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import time

from .native_ipc import TICKET, Endpoint, address, exchange, identity
from .storage import digest, ensure_private, exclusive, private_json, write_json


def marker(state, sender, owner):
    folder = state / "ready"
    ensure_private(folder)
    return folder / (digest(["v1", sender, owner]) + ".json")


def locator(path, stamp):
    if type(stamp) is not int or not 0 < stamp < 2**64:
        raise ValueError("Invalid private rendezvous")
    return digest([path.name, stamp])[:48]


async def offer(state, sender, owner, pickup):
    """Return False only when there is no receiver. Never try a second path on uncertain delivery."""
    path = marker(state, sender, owner)
    stamp = private_json(path)
    if stamp is None:
        return False
    with exclusive(path.with_suffix(".lock"), wait=False) as unused:
        if unused:
            # The waiting process exited before removing its routing marker.
            return False
    ref = locator(path, stamp)
    identity(address(state, ref))
    reply = await exchange(
        state,
        ref,
        {"action": "offer", "sender": sender, "owner": owner, "pickup": pickup},
    )
    if reply != {"accepted": True}:
        raise ValueError("Request was not accepted")
    return True


class Receiver:
    def __init__(self, state, sender, owner):
        self.sender = sender
        self.owner = owner
        self.path = marker(state, sender, owner)
        self.created = time.monotonic_ns()
        self.ref = locator(self.path, self.created)
        self.endpoint = Endpoint(state, self.ref)
        self.ready = asyncio.get_running_loop().create_future()

    async def handle(self, packet):
        if (
            self.ready.done()
            or not secrets.compare_digest(packet["ticket"], self.ref)
            or packet["action"] != "offer"
            or packet["sender"] != self.sender
            or packet["owner"] != self.owner
            or not TICKET.fullmatch(packet["pickup"])
        ):
            raise ValueError("Unexpected delivery")
        self.ready.set_result(packet["pickup"])
        return {"accepted": True}

    def close(self):
        self.ready.cancel()
        self.endpoint.close()

    async def wait(self, seconds):
        with exclusive(self.path.with_suffix(".lock"), wait=False) as acquired:
            if not acquired:
                raise ValueError(
                    "Another connection is already waiting for this sender"
                )
            try:
                await self.endpoint.listen(self.handle)
                write_json(self.path, self.created)
                try:
                    return await asyncio.wait_for(self.ready, seconds)
                except TimeoutError:
                    return None
                finally:
                    with contextlib.suppress(FileNotFoundError):
                        if private_json(self.path) == self.created:
                            self.path.unlink()
            finally:
                self.close()
