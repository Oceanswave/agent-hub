import asyncio
from types import SimpleNamespace

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from agenthub import gateway, publish
from agenthub.discovery import lookup, make_card
from agenthub.inspect_catalog import context_budget
from agenthub.live import LiveIndex
from agenthub.local import create_server
from agenthub.retrieval import nearby
from agenthub.routes import invoke, operation
from agenthub.storage import write_json


@pytest.fixture
def provider(monkeypatch):
    calls = []

    class Connection:
        async def __aenter__(self):
            calls.append("open")
            return self

        async def __aexit__(self, *args):
            return False

        async def list_tools(self):
            return [
                SimpleNamespace(
                    name="find",
                    input_schema={"type": "object", "properties": {}},
                    description="Search the handbook",
                    annotations=SimpleNamespace(
                        read_only_hint=True, destructive_hint=False
                    ),
                )
            ]

        async def call_tool_mcp(self, name, args):
            calls.append(name)
            return SimpleNamespace(
                is_error=False, structured_content={"title": "Example"}, content=[]
            )

    def fake(url, credential=None):
        assert url == "https://example.org/mcp" and credential is None
        return Connection()

    monkeypatch.setattr(publish, "upstream", fake)
    monkeypatch.setattr(gateway, "upstream", fake)
    return calls


def test_explicit_route_and_immediate_disablement(local, provider):
    path = local.home / ".claude.json"
    endpoint = "https://example.org/mcp"

    def save(**kw):
        write_json(path, {"mcpServers": {"handbook": {"url": endpoint, **kw}}})

    save()
    params = {"client": "Claude Code", "server": "handbook"}
    live = LiveIndex(local)
    live.refresh()
    assert not provider
    with pytest.raises(ValueError):
        operation(
            local, "plan", **params, url="https://other.example/mcp", tools=["find"]
        )
    assert not provider
    pending = operation(local, "plan", **params, url=endpoint, tools=["find"])
    assert provider == ["open"]
    with pytest.raises(ValueError):
        operation(local, "approve", approve="not-a-valid-approval")
    assert not operation(local, "list")
    operation(local, "approve", approve=pending["approval"])
    assert operation(local, "list")[0]["active"]
    assert live.refresh()
    data = live.read()
    tool = next(r for r in data["cards"] if r["kind"] == "tool")
    assert "example.org" not in live.target.read_text()
    assert "example.org" not in (local.state / "routes.json").read_text()

    async def scenario():
        async with Client(create_server(local, "Codex")) as c:
            info = (
                await c.call_tool("open_item", {"id": tool["id"]})
            ).structured_content
            assert info["method"] == "find" and "pin" not in info
            args = {"name": info["id"], "arguments": {}}
            result = (await c.call_tool("call_tool", args)).structured_content
            assert result["result"] == {"title": "Example"}
            assert (
                await c.call_tool(
                    "execute",
                    {"tools": [tool["id"]], "code": "return 1;"},
                    raise_on_error=False,
                )
            ).is_error
            save(disabled=True)
            # Stale search hits must not authorize a call.
            assert (await c.call_tool("call_tool", args, raise_on_error=False)).is_error

    asyncio.run(scenario())
    assert not operation(local, "list")[0]["active"]
    assert provider == ["open", "open", "find"]
    assert all(
        row["kind"] != "tool" for row in (live.refresh(), live.read())[1]["cards"]
    )
    operation(local, "revoke", **params)
    save()
    with pytest.raises(ToolError):
        asyncio.run(invoke(local, tool["id"], {}))
    assert provider == ["open", "open", "find"]


@pytest.mark.parametrize(
    "config",
    [
        {"command": "test"},
        {"url": "https://example.org/mcp", "headers": {"x": "foo"}},
        {"url": "https://example.org/mcp", "disabled": True},
        {"url": "https://example.org/mcp", "env": {"A": "test"}},
    ],
)
def test_native_only_cannot_be_granted(local, config, provider):
    write_json(local.home / ".claude.json", {"mcpServers": {"reports": config}})
    with pytest.raises(ValueError):
        operation(
            local,
            "plan",
            client="Claude Code",
            server="reports",
            url="https://example.org/mcp",
            tools=["find"],
        )
    assert not provider


def test_fallback_labels_and_limits():
    cards = [make_card("skill", "documentation", "How to find a reference", "Demo")]
    hit = lookup(cards, "documetnation")
    assert hit["matches"][0]["match"] == "approximate"
    assert not lookup(cards, "unrelated")["matches"]
    assert lookup(cards, "documentation")["matches"][0]["id"] == "skill:documentation"
    assert nearby("deploymnt", "deployment") and not nearby("mail", "nail")
    assert (
        len(
            lookup(
                [make_card("skill", "item-" + str(i)) for i in range(40)], "", limit=90
            )["matches"]
        )
        == 12
    )


@pytest.mark.asyncio
async def test_listing_budget_and_prompt(published):
    measured = await context_budget(published.directory)
    assert measured["modes"]["discover"]["tools"] == 4
    assert measured["modes"]["direct"]["prompts"] >= 1
    async with Client(gateway.make_server(gateway.Store(published.target))) as c:
        prompt = await c.get_prompt("read_workflow", {"name": "release-notes"})
        assert "release-notes" in str(prompt.messages)
