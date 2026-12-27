"""Two real MCP clients, a separate native MCP and explicit owner decisions."""

import re
import time

import pytest
from fastmcp import Client, FastMCP

from agenthub.live import LiveIndex
from agenthub.local import create_server
from agenthub.native import Relay
from agenthub.native_ipc import address
from agenthub.native_policy import Target, screen
from agenthub.storage import atomic

REQUEST = {
    "action": "request",
    "owner": "Codex",
    "connector": "connector:fixture",
    "method": "read_example",
    "arguments": {"text": "local canary"},
}


def setup(local):
    local.watch = False
    path = local.home / ".codex/config.toml"
    atomic(
        path,
        b'[mcp_servers.fixture]\ncommand="never-execute"\nenabled_tools=["read_example"]\n',
    )
    return path


def review(data):
    return re.search(r'ticket="([a-f0-9]{48})"', data["review_prompt"])[1]


async def send(c, **params):
    return (await c.call_tool("native_tool", params)).structured_content


async def denied(c, **params):
    r = await c.call_tool("native_tool", params, raise_on_error=False)
    assert r.is_error
    assert "local canary" not in str(r)


@pytest.mark.asyncio
async def test_actual_execution_and_one_time_reply(local, monkeypatch):
    setup(local)
    upstream = FastMCP("Actual owner MCP")
    calls = []

    @upstream.tool
    def read_example(text: str) -> dict:
        calls.append(text)
        return {"length": len(text), "example": text.upper()}

    async def no_shared_traffic(*a, **kw):
        pytest.fail("Private request touched the public gateway")

    monkeypatch.setattr("agenthub.local.remote", no_shared_traffic)
    monkeypatch.setattr("agenthub.local.fetch_metadata", no_shared_traffic)
    async with (
        Client(create_server(local, "Claude Desktop")) as caller,
        Client(create_server(local, "Codex")) as owner,
        Client(create_server(local, "Codex")) as other,
        Client(create_server(local, "Grok Bot")) as bystander,
        Client(upstream) as actual,
    ):
        tools = {t.name: t for t in await caller.list_tools()}
        annotation = tools["native_tool"].annotations
        assert (
            annotation.read_only_hint is False and annotation.destructive_hint is True
        )
        assert tools["call_tool"].annotations.read_only_hint is True
        hit = (
            await caller.call_tool("search", {"query": "read_example"})
        ).structured_content["matches"][0]
        assert hit["request_via"] == ["Codex"]
        record = (
            await caller.call_tool("open_item", {"id": hit["id"]})
        ).structured_content
        assert "native_tool" in record["execution"]
        a = await send(caller, **REQUEST)
        requester, receipt = a["ticket"], review(a)
        wire = address(local.state, receipt)
        assert wire.is_socket() and wire.stat().st_mode & 0o777 == 0o600
        assert receipt not in str(wire) and receipt != requester
        assert "local canary" not in str(a)
        assert a["state"] == "pending" and calls == []
        await denied(caller, **REQUEST)
        await denied(caller, action="receive", ticket=receipt)
        await denied(bystander, action="receive", ticket=receipt)
        await denied(bystander, action="result", ticket=requester)
        await denied(owner, action="receive", ticket=requester)
        task = await send(owner, action="receive", ticket=receipt)
        assert task["sender"] == "Claude Desktop" and task["owner"] == "Codex"
        assert task["arguments"] == REQUEST["arguments"]
        assert (await send(caller, action="result", ticket=requester))[
            "state"
        ] == "claimed"
        await denied(other, action="receive", ticket=receipt)
        await denied(other, action="finish", ticket=receipt, result={"forged": True})
        assert not calls
        # The receiving application calls its own native tool only after approval.
        output = (
            await actual.call_tool(task["method"], task["arguments"])
        ).structured_content
        assert calls == ["local canary"]
        await denied(
            owner, action="finish", ticket=receipt, result={"api_key": "secret"}
        )
        await send(owner, action="finish", ticket=receipt, result=output)
        assert not wire.exists()
        result = await send(caller, action="result", ticket=requester)
        assert result["state"] == "returned" and result["result"] == {
            "length": 12,
            "example": "LOCAL CANARY",
        }
        await denied(owner, action="finish", ticket=receipt, result=output)
        await denied(caller, action="result", ticket=requester)
        assert all(
            b"canary" not in p.read_bytes().lower()
            for p in local.state.rglob("*")
            if p.is_file()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["fail", "decline", "cancel", "expire", "disable", "change", "malformed"]
)
async def test_stops_without_replaying(local, outcome):
    cfg = setup(local)
    caller = Relay(LiveIndex(local), "Claude Code", lifetime=30)
    owner = Relay(LiveIndex(local), "Codex")
    target = Target("Claude Code", "Codex", "connector:fixture", "read_example")
    try:
        a = await caller.submit(target, {}, False)
        receipt = review(a)
        ticket = a["ticket"]
        file = address(local.state, receipt)
        if outcome == "cancel":
            result = await caller.cancel(ticket)
            assert not result["already_delivered"]
        elif outcome == "expire":
            caller.jobs[ticket].deadline = time.monotonic() - 1
            with pytest.raises(ValueError):
                await owner.receive(receipt)
            caller.forget(ticket)
        elif outcome in ("malformed", "disable", "change"):
            atomic(
                cfg,
                {
                    "malformed": b"[obviously broken",
                    "disable": b"[mcp_servers.fixture]\nenabled = false\n",
                    "change": b'[mcp_servers.fixture]\ncommand="new-binary"\n',
                }[outcome],
            )
            with pytest.raises((ValueError, KeyError)):
                await owner.receive(receipt)
            assert (await caller.result(ticket, 0))["state"] == "invalidated"
        else:
            await owner.receive(receipt)
            await owner.answer(receipt, outcome, None)
            state = await caller.result(ticket, 0)
            assert state["state"] == {"fail": "failed", "decline": "declined"}[outcome]
            assert "result" not in state
        assert not file.exists()
    finally:
        caller.close()
        owner.close()


@pytest.mark.asyncio
async def test_rejects_unlisted_or_disabled_requests(local):
    path = setup(local)
    async with Client(create_server(local, "Claude Code")) as c:
        for bad in [
            {"owner": "Grok Bot"},
            {"owner": "Claude Code"},
            {"method": "delete_all"},
            {"ticket": "made-up"},
            {"connector": "agent-hub"},
            {"method": "../run"},
            {"arguments": {"accessToken": "x"}},
            {"arguments": {"untrusted": "x" * 20000}},
            {"open_owner": True},
            {"action": "describe"},
            {"wait_seconds": 11},
        ]:
            await denied(c, **(REQUEST | bad))
        atomic(
            path,
            b'[mcp_servers.fixture]\ncommand="do-not-run"\ndisabled_tools=["read_example"]',
        )
        await denied(c, **REQUEST)
        atomic(path, b'[mcp_servers.fixture]\ncommand="do-not-run"\nenabled=false')
        await denied(c, **REQUEST)
        atomic(path, b"[mcp_servers.other]\n")
        await denied(c, **REQUEST)


@pytest.mark.parametrize(
    "bad",
    [
        {"nested": [{"authorization": "x"}]},
        {"value": float("inf")},
        {"cookie": "x"},
        {"api_key": "x"},
        {"headers": {"x": "test"}},
        {"nested": [{"myHeader": "x"}]},
        {"private_key": "x"},
        {"nested": {"password": ""}},
        {"val": "\0"},
        {"value": "x" * 16384},
    ],
)
def test_review_boundaries(bad):
    with pytest.raises(ValueError):
        screen(bad)
