"""Review is interactive. A request never carries a shell command or a permission override."""

import asyncio
import re
import shlex
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastmcp import Client

from agenthub import native_mac
from agenthub.live import LiveIndex
from agenthub.local import create_server
from agenthub.native import Relay
from agenthub.native_ipc import address, token
from agenthub.native_policy import Target, choices, screen
from agenthub.storage import atomic


def target(owner="Codex"):
    return Target("Claude Desktop", owner, "connector:example", "read")


@pytest.mark.parametrize("owner", native_mac.APP_LINKS)
def test_metadata_drafts_do_not_request_execution(owner):
    key = token()
    args, command = native_mac.launch_args(owner, key, describe=True)
    assert command is None
    message = list(parse_qs(urlsplit(args[-1]).query).values())[0][0]
    assert "Metadata only" in message and "Do not invoke" in message
    assert "exact native MCP once" not in message
    assert key in message and len(message) < 1000


def test_non_object_input_rejected():
    with pytest.raises(TypeError):
        screen(["hello"])


@pytest.mark.parametrize("owner", [*native_mac.APP_LINKS, *native_mac.COMMANDS])
def test_mac_launch_has_only_opaque_ticket(monkeypatch, owner):
    binary = Path("/fake/a b'c/interactive")
    monkeypatch.setattr(native_mac, "executable", lambda _: binary)
    key = token()
    args, cmd = native_mac.launch_args(owner, key)
    if owner in native_mac.APP_LINKS:
        assert args[:3] == ["/usr/bin/open", "-b", native_mac.APP_LINKS[owner][0]]
        assert cmd is None
        url = urlsplit(args[-1])
        prompt = list(parse_qs(url.query).values())[0][0]
        assert len(prompt) <= 1000
        assert url.scheme in {"grokbot", "claude"}
    else:
        assert args[:4] == ["/usr/bin/osascript", "-l", "JavaScript", "-e"]
        parsed = shlex.split(cmd)
        assert parsed[:5] == ["cd", "--", str(Path.home()), "&&", str(binary)]
        assert parsed[5:-1] == (
            ["--prompt-interactive"] if owner == "Antigravity" else []
        )
        prompt = parsed[-1]
    assert key in prompt and "receive" in prompt and "not approval" in prompt
    assert "connector:example" not in prompt and len(prompt) < 1000
    with pytest.raises(ValueError):
        native_mac.launch_args(owner, "not a ticket")


@pytest.mark.asyncio
@pytest.mark.parametrize("accept", [False, True])
async def test_human_review_is_required_before_launch(monkeypatch, accept):
    calls = []

    async def runner(args, data):
        calls.append((args, data))
        return ("review" if accept else "cancel") if len(calls) == 1 else "opened"

    monkeypatch.setattr(native_mac.sys, "platform", "darwin")
    monkeypatch.setattr(native_mac, "run", runner)
    monkeypatch.setattr(native_mac, "executable", lambda _: Path("/trusted/app"))
    key = token()
    ok = await native_mac.present(target(), key)
    assert bool(ok) is accept
    assert len(calls) == (2 if accept else 1)
    assert key not in str(calls[0])
    assert "connector:example" in str(calls[0][1]) and "Claude Desktop" in str(
        calls[0][1]
    )


@pytest.mark.asyncio
async def test_launch_cancel_and_disconnect_clean_up(local):
    path = local.home / ".codex/config.toml"
    atomic(path, b'[mcp_servers.example]\ncommand="do-not-start"')
    local.watch = False
    capture = []

    async def cancel(t, ticket):
        capture.append((t, ticket))
        return False

    async with Client(create_server(local, "Claude Desktop", presenter=cancel)) as c:
        reply = await c.call_tool(
            "native_tool",
            {
                "action": "request",
                "connector": "connector:example",
                "owner": "Codex",
                "method": "read",
                "open_owner": True,
                "arguments": {"id": "sensitive sample"},
            },
        )
        assert reply.structured_content["state"] == "declined"
        assert "ticket" not in reply.structured_content
        assert not address(local.state, capture[0][1]).exists()
        assert "sensitive sample" not in str(capture)
        result = (
            await c.call_tool(
                "native_tool",
                {
                    "action": "describe",
                    "connector": "connector:example",
                    "owner": "Codex",
                },
            )
        ).structured_content
        key = re.search(r'ticket="([a-f0-9]{48})"', result["review_prompt"])[1]
        assert "Metadata only" in result["review_prompt"]
        assert address(local.state, key).exists()
    assert not address(local.state, key).exists()


@pytest.mark.asyncio
async def test_changed_route_after_claim_never_returns_payload(local):
    path = local.home / ".codex/config.toml"
    atomic(path, b'[mcp_servers.example]\ncommand="do-not-start"')
    caller = Relay(LiveIndex(local), "Claude Desktop")
    owner = Relay(LiveIndex(local), "Codex")
    try:
        reply = await caller.submit(target(), {}, False)
        key = re.search(r'ticket="([a-f0-9]{48})"', reply["review_prompt"])[1]
        await owner.receive(key)
        atomic(path, b"[mcp_servers.example]\nenabled=false")
        with pytest.raises((ValueError, OSError, asyncio.IncompleteReadError)):
            await owner.answer(key, "finish", {"value": "discard-me"})
        out = await caller.result(reply["ticket"], 0)
        assert out["state"] == "invalidated" and "discard-me" not in str(out)
    finally:
        caller.close()
        owner.close()


def test_alias_and_disabled_state():
    row = {
        "id": "connector:calendar",
        "native": True,
        "kind": "connector",
        "status": "Partial connection",
        "routes": [
            {"client": "Codex", "status": "Disabled"},
            {"client": "Codex Desktop", "status": "Desktop tools advertised"},
            {"client": "Claude.ai via Claude Code", "status": "Connected"},
            {"client": "Grok Bot", "status": "Connection failed"},
        ],
        "method_clients": {
            "list": ["Claude.ai via Claude Code", "Codex Desktop", "Grok Bot"]
        },
    }
    assert choices(row, "list") == ["Claude Code"]
    assert choices(row, "list", "Claude Code") == []
    assert choices(row, "delete") == []


def test_private_address_refuses_links(local):
    local.state.mkdir(mode=0o700)
    check = address(local.state, "c" * 48)
    assert check.parent.stat().st_mode & 0o777 == 0o700
    check.parent.rmdir()
    check.parent.symlink_to(local.home)
    try:
        with pytest.raises(ValueError):
            address(local.state, "c" * 48)
    finally:
        check.parent.unlink()
