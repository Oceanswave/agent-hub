"""Discovery never promotes a source, grant or unscoped cache implicitly."""

from dataclasses import replace

import pytest

from agenthub.cli import parser, run
from agenthub.live import LiveIndex
from agenthub.local import Library
from agenthub.sources import Plan, Settings, discover, exported
from agenthub.storage import atomic, write_json


@pytest.mark.parametrize(
    "data",
    [
        '[hub]\nprojects = "/unintended"',
        '[skills]\nExample = "/unintended"',
        '[hub]\nexclude_clients = "Codex"',
        '[hub]\nexclude_names = "local"',
        '[hub]\nwatch = "yes"',
        '[hub]\ngrok_account_hash = "example"',
        "[hub]\nrescan_seconds = nan",
        '[hub]\nprojects = [""]',
        '[hub]\nstate = "data"\nprojects = ["data"]',
        '[hub]\nstate = "data"\n[imports]\nLocal = "data/routes.json"',
        '[imports]\nA = "i/a.json"\nB = "i/../i/a.json"',
        '[[connectors]]\nclient="Example"\npath="a"\nunknown="x"',
        '[[connectors]]\nclient="Example"\npath="a"\nkey=""',
        "[prefer]\nreview = 3",
    ],
)
def test_malformed_source_selections_rejected(tmp_path, data):
    p = tmp_path / "settings.toml"
    p.write_text(data)
    with pytest.raises((ValueError, TypeError)):
        Settings.load(p, home=tmp_path)


def test_explicit_settings_pinned_for_desktop(tmp_path, monkeypatch):
    p = tmp_path / "settings.toml"
    monkeypatch.setenv("AGENT_HUB_CONFIG", str(p))
    with pytest.raises(ValueError):
        Settings.load(home=tmp_path)
    p.write_text("[hub]\nbuiltin = false\n")
    entry = run(parser().parse_args(["connect", "--client", "Codex"]))
    assert entry["mcpServers"]["agent-hub"]["args"][:2] == ["--config", str(p)]
    assert not Settings.load(home=tmp_path).builtin


@pytest.mark.asyncio
async def test_narrow_view_cannot_reuse_an_earlier_index(local, tmp_path):
    write_json(tmp_path / ".claude.json", {"mcpServers": {"sample": {}}})
    first = LiveIndex(local)
    assert first.refresh()
    assert first.read()["cards"]
    narrow = replace(local, hidden={"Claude Code"})
    view = LiveIndex(narrow)
    assert view.read() == {} and not view.health()
    consumer = Library(narrow, live=view)
    assert not consumer.local
    path = tmp_path / ".codex/config.toml"
    atomic(path, b"[mcp_servers.")
    with pytest.raises(RuntimeError, match="Initial scan"):
        view.refresh()
    assert not view.read()
    atomic(path, b"[mcp_servers]\n")
    assert view.refresh()
    await consumer.update()
    assert consumer.matches("sample")["matches"] == []
    assert not first.read()


@pytest.mark.parametrize(
    ("client", "allow", "deny"),
    [
        ("Codex", "enabled_tools", "disabled_tools"),
        ("Gemini CLI", "includeTools", "excludeTools"),
        ("Antigravity", "enabledTools", "disabledTools"),
    ],
)
def test_tool_selections_intersect_with_older_exports(
    local, tmp_path, client, allow, deny
):
    local.builtin = False
    file = tmp_path / "client.json"
    source = tmp_path / "exports/client.json"
    local.configs = [(client, file, "mcpServers")]
    local.imports = {client: source}

    def set_policy(**policy):
        write_json(
            file, {"mcpServers": {"docs": {"url": "https://example.org/mcp", **policy}}}
        )

    def indexed():
        plan = discover(local)
        return {m for c in plan.connectors for m in c["methods"]}

    set_policy(**{allow: ["search", "update"], deny: ["update"]})
    assert indexed() == {"search"} and not discover(local).candidates
    write_json(
        source,
        {
            "version": 1,
            "connectors": [{"name": "docs", "methods": ["search", "open", "update"]}],
        },
    )
    assert indexed() == {"search"}
    set_policy(**{deny: ["update"]})
    assert indexed() == {"search", "open"}
    set_policy(**{allow: []})
    assert indexed() == set()
    set_policy(disabled=True)
    assert indexed() == set()


def test_latest_scoped_cache_replaces_retired_methods(local, tmp_path):
    folder = tmp_path / ".grokbot/desktop-mcp-tool-catalog"

    def cache(name, method, ts, owner="scope"):
        write_json(
            folder / name,
            {
                "serverIdentifier": "user-docs",
                "accountScope": owner,
                "listStartedAtMs": ts,
                "tools": [{"name": method}],
            },
        )

    cache("new.json", "current", 3)
    cache("old.json", "retired", 2)
    cache("other.json", "retired", 1, "other")
    write_json(folder / "marker.json", {"invalidatedAtMs": 1})
    assert discover(local).connectors[0]["methods"] == ["current"]
    cache("conflict.json", "other", 3)
    assert discover(local).connectors == []
    cache("next.json", "latest", 4)
    assert discover(local).connectors[0]["methods"] == ["latest"]


@pytest.mark.parametrize(
    "payload",
    [
        b'{"version":true,"connectors":[]}',
        b'{"version":1,"connectors":[],"connectors":[]}',
        b'{"version":1,"connectors":[{"name":"docs","methods":["open","open"]}]}',
        b'{"version":1,"connectors":[{"name":"docs","status":"disabled","methods":["not a method"]}]}',
    ],
)
def test_invalid_import_shapes_are_not_silently_accepted(tmp_path, payload):
    source = tmp_path / "import.json"
    atomic(source, payload)
    with pytest.raises(ValueError):
        exported(Plan(), "Sample", source)


def test_project_parent_links_cannot_borrow_an_unlisted_library(local, tmp_path):
    project = tmp_path / "trusted"
    project.mkdir()
    outside = tmp_path / "elsewhere"
    atomic(outside / "skills/sample/SKILL.md", b"sample")
    atomic(outside / "config.toml", b"[mcp_servers.unlisted]\n")
    (project / ".codex").symlink_to(outside, target_is_directory=True)
    local.projects = [project]
    view = LiveIndex(local)
    assert view.refresh() and not view.read()["cards"]


def test_dashes_in_a_header_value_are_not_delimiters(local, tmp_path):
    atomic(
        tmp_path / ".codex/skills/notes/SKILL.md",
        b"---\nname: notes\ndescription: 'A---B'\n---\nUse the checklist.",
    )
    view = LiveIndex(local)
    assert view.refresh()
    assert view.read()["cards"][0]["description"] == "A---B"


@pytest.mark.asyncio
async def test_an_open_client_inherits_observer_without_search(local, tmp_path):
    import asyncio

    path = tmp_path / ".claude.json"
    write_json(path, {"mcpServers": {"first": {}}})
    loop = asyncio.get_running_loop()
    changed = asyncio.Event()

    def notify(_):
        loop.call_soon_threadsafe(changed.set)

    leader = LiveIndex(local, after=notify)
    standby = LiveIndex(local, after=notify)

    async def seen(index, name):
        async with asyncio.timeout(16):
            while True:
                changed.clear()
                if {r["name"] for r in index.read().get("cards", [])} == {name}:
                    return
                await changed.wait()

    # Both clients are live. The first owns the observer until it disconnects.
    first, second = asyncio.Event(), asyncio.Event()
    owner = asyncio.create_task(leader.watch(first))
    other = None
    try:
        await seen(leader, "first")
        other = asyncio.create_task(standby.watch(second))
        first.set()
        await asyncio.wait_for(owner, timeout=10)
        write_json(path, {"mcpServers": {"replacement": {}}})
        await seen(standby, "replacement")
        assert standby.read()["changes"]["removed"] == ["connector:first"]
        assert standby.watched
    finally:
        first.set()
        second.set()
        await asyncio.gather(owner, *([other] if other is not None else []))


def test_configured_method_is_labelled_and_does_not_grant_access(local, tmp_path):
    p = tmp_path / ".codex/config.toml"
    atomic(
        p,
        b'[mcp_servers.demo]\nurl="https://example.org/mcp"\nenabled_tools=["list_pages"]\n',
    )
    live = LiveIndex(local)
    assert live.refresh()
    [row] = live.read()["cards"]
    assert row["methods"] == ["list_pages"]
    assert row["routes"][0]["listing"] == "Configured names only"
    assert row["native"] and not discover(local).candidates
    atomic(
        p,
        b'[mcp_servers.demo]\nurl="https://example.org/mcp"\nenabled_tools=["list_topics"]\n',
    )
    assert live.refresh()
    [updated] = live.read()["cards"]
    assert updated["methods"] == ["list_topics"]
    assert live.read()["changes"]["changed"] == ["connector:demo"]
