"""Twenty directions through private clients with five genuine synthetic MCP servers."""

import asyncio
import itertools
import re
import secrets
from contextlib import AsyncExitStack

import pytest
from fastmcp import Client, FastMCP

from agenthub.local import create_server
from agenthub.native_ready import marker
from agenthub.storage import write_json

CLIENTS = ["Codex", "Antigravity", "Claude Code", "Claude Desktop", "Grok Bot"]


def example_server(owner, audit):
    server = FastMCP(owner)

    @server.tool
    def read_sample(question: str) -> dict:
        reply = secrets.token_hex(12)
        audit.append((owner, question, reply))
        return {"response": reply, "answering_app": owner}

    return server


async def invoke(client, action, **params):
    r = await client.call_tool("native_tool", {"action": action, **params})
    return r.structured_content


@pytest.mark.asyncio
@pytest.mark.parametrize("direct", [True, False])
async def test_every_direction_with_owner_tool_call(local, direct):
    local.watch = False
    calls = []
    clients = {}
    owners = {}
    names = {owner: f"source-{i}" for i, owner in enumerate(CLIENTS)}
    for owner, name in names.items():
        path = local.home / "imports" / (name + ".json")
        write_json(
            path,
            {
                "version": 1,
                "connectors": [
                    {"name": name, "methods": ["read_sample"], "status": "connected"}
                ],
            },
        )
        local.imports[owner] = path
    async with AsyncExitStack() as resources:
        for label in CLIENTS:
            clients[label] = await resources.enter_async_context(
                Client(create_server(local, label))
            )
            owners[label] = await resources.enter_async_context(
                Client(example_server(label, calls))
            )
        for sender, owner in itertools.permutations(CLIENTS, 2):
            caller = clients[sender]
            host = clients[owner]
            question = secrets.token_hex(16)
            if direct:
                inbox = asyncio.create_task(invoke(host, "listen", sender=sender))
                path = marker(local.state, sender, owner)
                async with asyncio.timeout(6):
                    while not path.exists():  # noqa: ASYNC110 - a file shared across process boundaries
                        await asyncio.sleep(0.01)
            job = await invoke(
                caller,
                "call" if direct else "request",
                owner=owner,
                connector="connector:" + names[owner],
                method="read_sample",
                arguments={"question": question},
            )
            assert question not in str(job)
            if direct:
                assert "review_prompt" not in job
                instruction = await inbox
                letter = instruction["ticket"]
                assert letter not in str(job)
            else:
                letter = re.search(r'ticket="([a-f0-9]{48})"', job["review_prompt"])[1]
                instruction = await invoke(host, "receive", ticket=letter)
            assert (instruction["sender"], instruction["owner"]) == (sender, owner)
            assert instruction["method"] == "read_sample" and instruction[
                "arguments"
            ] == {"question": question}
            assert instruction["connector"] == "connector:" + names[owner]
            # Fixture owner approves this one exact operation within its own host.
            result = (
                await owners[owner].call_tool(
                    instruction["method"], instruction["arguments"]
                )
            ).structured_content
            answer, _ = await asyncio.gather(
                invoke(caller, "result", ticket=job["ticket"], wait_seconds=5),
                invoke(host, "finish", ticket=letter, result=result),
            )
            assert answer["state"] == "returned"
            assert calls[-1] == (owner, question, answer["result"]["response"])
            assert answer["result"]["answering_app"] == owner
    assert len(calls) == 20
    assert len({nonce for _owner, _question, nonce in calls}) == 20
