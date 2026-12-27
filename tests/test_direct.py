"""No prompts or shared calls are needed between two active private stdio clients."""

import asyncio
import json

import pytest
from fastmcp import Client

from agenthub.live import LiveIndex
from agenthub.local import create_server
from agenthub.native import DeliveryBlocked, Relay
from agenthub.native_ipc import address
from agenthub.native_policy import Target, resolve
from agenthub.native_ready import marker
from agenthub.storage import atomic

REQUEST = {
    "action": "call",
    "owner": "Codex",
    "connector": "connector:fixture",
    "method": "lookup",
    "arguments": {"text": "confidential query"},
}


def config(local):
    local.watch = False
    path = local.home / ".codex/config.toml"
    atomic(
        path,
        b'[mcp_servers.fixture]\ncommand="do-not-execute"\nenabled_tools=["lookup"]\n',
    )
    return path


async def send(c, action, **params):
    response = await c.call_tool("native_tool", {"action": action, **params})
    return response.structured_content


async def armed(local, sender="Claude Code", owner="Codex"):
    path = marker(local.state, sender, owner)
    async with asyncio.timeout(8):
        while not path.exists():  # noqa: ASYNC110 - observe a cross-process filesystem marker
            await asyncio.sleep(0.01)
    return path


def test_fresh_routes_do_not_rescan_skill_folders(local, monkeypatch):
    cfg = config(local)
    live = LiveIndex(local)
    target = Target("Claude Code", "Codex", "connector:fixture", "lookup")
    initial = resolve(live, target)
    with monkeypatch.context() as check:
        check.setattr(live, "prepare", lambda: pytest.fail("Walked unrelated skills"))
        assert resolve(live, target) == initial
    # An unchanged name cannot keep a grant valid across a selection change.
    atomic(cfg, b'[mcp_servers.fixture]\ncommand="changed"\nenabled_tools=["lookup"]\n')
    assert resolve(live, target) != initial
    atomic(
        cfg, b'[mcp_servers.fixture]\ncommand="changed"\ndisabled_tools=["lookup"]\n'
    )
    with pytest.raises(ValueError):
        resolve(live, target)


def test_custom_route_refresh_cannot_authorize_a_broken_source(local, monkeypatch):
    config(local)
    live = LiveIndex(local)
    target = Target("Claude Code", "Codex", "connector:fixture", "lookup")
    initial = resolve(live, target)

    def custom(data):
        from agenthub.sources import discover

        return discover(local), data["cards"]

    monkeypatch.setattr(live, "native_connectors", custom, raising=False)
    assert resolve(live, target) == initial

    def broken(data):
        raise ValueError("Invalid local state")

    monkeypatch.setattr(live, "native_connectors", broken)
    with pytest.raises(ValueError, match="Invalid local state"):
        resolve(live, target)


@pytest.mark.asyncio
async def test_waiting_owner_takes_priority_and_waits_for_result(local, monkeypatch):
    config(local)

    async def unexpected(*args, **kwargs):
        pytest.fail("Unexpected app launch or network call")

    monkeypatch.setattr("agenthub.local.remote", unexpected)
    monkeypatch.setattr("agenthub.local.fetch_metadata", unexpected)
    async with (
        Client(create_server(local, "Codex")) as owner,
        Client(create_server(local, "Claude Code", direct=unexpected)) as sender,
        Client(create_server(local, "Grok Bot")) as wrong,
    ):
        receive = asyncio.create_task(send(owner, "listen", sender="Claude Code"))
        path = await armed(local)
        assert path.stat().st_mode & 0o777 == 0o600
        assert type(json.loads(path.read_bytes())) is int
        other = await send(wrong, **REQUEST)
        assert other["state"] == "unavailable" and "ticket" not in other
        assert path.exists()
        pending = asyncio.create_task(send(sender, **REQUEST, wait_seconds=8))
        envelope = await receive
        assert not path.exists()
        assert envelope["state"] == "claimed"
        assert (
            envelope["sender"] == "Claude Code"
            and envelope["arguments"] == REQUEST["arguments"]
        )
        assert not pending.done()
        assert "approval" in envelope["review"]
        await send(owner, "finish", ticket=envelope["ticket"], result={"answer": 42})
        reply = await pending
        assert reply["state"] == "returned" and reply["result"] == {"answer": 42}
        assert not {"review_prompt", "ticket"}.intersection(reply)
        assert envelope["ticket"] not in str(reply)
        assert not address(local.state, envelope["ticket"]).exists()
        assert not any(
            b"confidential query" in p.read_bytes()
            or envelope["ticket"].encode() in p.read_bytes()
            for p in local.state.rglob("*")
            if p.is_file()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["decline", "fail", "disabled"])
async def test_all_owner_decisions_stay_in_effect(local, case):
    path = config(local)
    async with (
        Client(create_server(local, "Codex")) as owner,
        Client(create_server(local, "Claude Code")) as sender,
    ):
        receive = asyncio.create_task(send(owner, "listen", sender="Claude Code"))
        await armed(local)
        response = await send(sender, **REQUEST)
        assert "review_prompt" not in response and response["state"] in {
            "pending",
            "claimed",
        }
        envelope = await receive
        assert envelope["ticket"] != response["ticket"]
        if case == "disabled":
            atomic(path, b"[mcp_servers.fixture]\nenabled=false\n")
            error = await owner.call_tool(
                "native_tool",
                {
                    "action": "finish",
                    "ticket": envelope["ticket"],
                    "result": {"value": "discard"},
                },
                raise_on_error=False,
            )
            assert error.is_error
        else:
            await send(owner, case, ticket=envelope["ticket"])
        reply = await send(sender, "result", ticket=response["ticket"])
        assert (
            reply["state"]
            == {"decline": "declined", "fail": "failed", "disabled": "invalidated"}[
                case
            ]
            and "result" not in reply
        )


@pytest.mark.asyncio
async def test_idle_expiry_limits_and_cleanup(local):
    config(local)
    first = Relay(LiveIndex(local), "Codex")
    second = Relay(LiveIndex(local), "Codex")
    try:
        for bad in ["Codex", "Codex CLI", "", "bad\nsender"]:
            with pytest.raises(ValueError):
                await first.listen(bad, 0.01)
        receive = asyncio.create_task(first.listen("Claude Code", 1))
        path = await armed(local)
        with pytest.raises(ValueError):
            await second.listen("Claude Code", 1)
        assert (await receive)["state"] == "idle" and not path.exists()
        receive = asyncio.create_task(first.listen("Claude Code", 8))
        await armed(local)
        first.close()
        with pytest.raises(asyncio.CancelledError):
            await receive
        assert not path.exists()
    finally:
        first.close()
        second.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["cancel", "blocked", "stale", "success", "metadata"])
async def test_adapter_direct_call_never_returns_a_draft(local, case):
    path = config(local)
    launched = []
    async with Client(create_server(local, "Codex")) as owner:

        async def launch(target, ticket, state, validate):
            launched.append(ticket)
            assert state == local.state and "confidential query" not in str(target)
            if case == "cancel":
                return False
            if case == "blocked":
                raise DeliveryBlocked("Owner is busy")
            if case == "stale":
                atomic(path, b"[mcp_servers.fixture]\nenabled=false\n")
            await validate()
            envelope = await send(owner, "receive", ticket=ticket)
            assert envelope["describe"] is (case == "metadata")
            if case == "metadata":
                assert not envelope["arguments"] and "Do not invoke" in envelope["task"]
            await send(owner, "finish", ticket=ticket, result={"ok": True})
            return "Delivered."

        async with Client(create_server(local, "Claude Code", direct=launch)) as sender:
            payload = (
                REQUEST
                if case != "metadata"
                else {
                    "action": "describe",
                    "connector": "connector:fixture",
                    "owner": "Codex",
                }
            )
            result = await sender.call_tool(
                "native_tool", payload, raise_on_error=False
            )
            assert len(launched) == 1
            assert not address(local.state, launched[0]).exists()
            assert "review_prompt" not in str(result) and launched[0] not in str(result)
            if case == "stale":
                assert result.is_error
            else:
                assert result.structured_content["state"] == {
                    "blocked": "unavailable",
                    "cancel": "declined",
                }.get(case, "returned")


@pytest.mark.asyncio
async def test_explicit_call_never_uses_old_draft_presenter(local):
    config(local)

    async def forbidden(*args):
        pytest.fail("A direct call used a draft")

    async with Client(create_server(local, "Claude Code", presenter=forbidden)) as c:
        reply = await send(c, **REQUEST)
        assert reply["state"] == "unavailable" and "review_prompt" not in reply
        for bad in [
            REQUEST | {"sender": "Other"},
            REQUEST | {"wait_seconds": 21},
            {"action": "listen", "sender": "Codex", "method": "read"},
            {"action": "listen", "sender": "Codex", "arguments": {"x": 4}},
        ]:
            assert (
                await c.call_tool("native_tool", bad, raise_on_error=False)
            ).is_error
