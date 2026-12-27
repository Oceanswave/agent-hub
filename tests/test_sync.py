import asyncio
import concurrent.futures
import os

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from agenthub import local as bridge
from agenthub.live import LiveIndex
from agenthub.sources import ADAPTERS, Settings, discover
from agenthub.storage import atomic, digest, write_json


def skill(path, text="New workflow", name="new-flow"):
    path.mkdir(parents=True, exist_ok=True)
    atomic(
        path / "SKILL.md",
        f"---\nname: {name}\ndescription: Build a changelog for a release\nallowed-tools: unrestricted\n---\n{text}\n".encode(),
    )
    return path


def select(report, kind):
    return [x for x in report["cards"] if x["kind"] == kind]


def test_add_edit_disable_and_drop(local, tmp_path):
    live = LiveIndex(local)
    root = skill(tmp_path / ".codex/skills/new-flow")
    config = tmp_path / ".claude.json"
    cmd = tmp_path / "should-not-run"
    cmd.write_text("#!/bin/sh\nexit 77")
    secret = "test-only-opaque-value"
    settings = {
        "command": str(cmd),
        "args": ["unused"],
        "env": {"TOKEN": secret},
        "url": "https://example.invalid/private",
    }
    write_json(
        config, {"mcpServers": {"example": settings, "agent-hub": {}}, "unrelated": "1"}
    )
    assert live.refresh()
    data = live.read()
    assert data["counts"] == {"skill": 1, "connector": 1}
    assert data["changes"]["added"] == sorted(x["id"] for x in data["cards"])
    for value in (
        "should-not-run",
        secret,
        "example.invalid",
        "unused",
        "New workflow",
    ):
        assert value not in live.target.read_text()
    assert (
        live.target.stat().st_mode & 0o077 == 0 and live.dir.stat().st_mode & 0o077 == 0
    )
    write_json(
        config, {"mcpServers": {"example": settings, "agent-hub": {}}, "unrelated": "2"}
    )
    assert not live.refresh()
    settings["command"] = "edited"
    write_json(config, {"mcpServers": {"example": settings, "agent-hub": {}}})
    assert live.refresh()
    assert live.read()["changes"]["changed"] == ["connector:example"]
    skill(root, "Another version")
    assert live.refresh()
    assert live.read()["changes"]["changed"] == [select(data, "skill")[0]["id"]]
    atomic(root / "notes.md", b"Attachment")
    assert live.refresh() and len(select(live.read(), "skill")[0]["hashes"]) == 2
    write_json(config, {"mcpServers": {"example": {"disabled": True}}})
    assert live.refresh()
    assert select(live.read(), "connector")[0]["status"] == "Disabled"
    config.unlink()
    (root / "SKILL.md").unlink()
    assert live.refresh()
    assert live.read()["changes"]["removed"] == data["changes"]["added"]
    assert live.read()["cards"] == []


def test_failure_recovery_and_checkpoint(local, tmp_path):
    p = tmp_path / ".claude.json"
    p.write_text('{"mcpServers":{"example":{}}}')
    live = LiveIndex(local)
    live.refresh()
    old = live.target.read_bytes()
    p.write_text('{"mcpServers":{"truncated":')
    assert not live.refresh() and live.target.read_bytes() == old
    assert not live.health()["ok"] and "truncated" not in live.checkpoint.read_text()
    p.write_text('{"mcpServers":{"fixed":{}}}')
    assert live.refresh() and live.health()["ok"]
    assert live.read()["generation"] == 2
    assert live.read()["changes"]["removed"] == ["connector:example"]


def test_initial_failure_no_partial_writes(local, tmp_path):
    (tmp_path / ".claude.json").write_text("broken")
    with pytest.raises(RuntimeError, match="Initial scan failed"):
        LiveIndex(local).refresh()
    assert not (local.state / "index.json").exists()


def test_multiple_writers(local, tmp_path):
    skill(tmp_path / ".agents/skills/new-flow")
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        updates = list(pool.map(lambda _: LiveIndex(local).refresh(), range(9)))
    assert sum(updates) == 1
    assert LiveIndex(local).read()["generation"] == 1


def test_duplicates_protected_and_links(local, tmp_path):
    p = skill(tmp_path / ".codex/skills/name")
    q = skill(tmp_path / ".claude/skills/copy")
    other = skill(tmp_path / "untrusted/escape", name="outside")
    (p.parent / "external").symlink_to(other)
    (p.parent / "inside").symlink_to(q)
    (p / "linked.md").symlink_to(other / "SKILL.md")
    os.link(other / "SKILL.md", p / "hard.md")
    (p / "credentials.json").write_text("{}")
    (p / "notes.md").write_text("password=" + "x" * 20)
    (p / ".env").write_text("PRIVATE")
    (p / "binary.md").write_bytes(b"\x00")
    live = LiveIndex(local)
    assert live.refresh()
    report = live.read()
    assert len(report["cards"]) == 1 and len(report["issues"]) == 1
    saved = report["cards"][0]
    assert saved["sources"] == ["Claude Code", "Codex"]
    assert set(saved["hashes"]) == {"SKILL.md"}
    skill(q, "intentional alternative")
    assert live.refresh()
    assert len(live.read()["cards"]) == 2
    local.prefer = {"new-flow": "Claude Code"}
    assert live.refresh()
    preferred = [r for r in live.read()["cards"] if r["preferred"]]
    assert preferred and "Claude Code" in preferred[0]["sources"]
    local.ignore = {"new-flow"}
    assert live.refresh() and not live.read()["cards"]


def test_client_adapters_and_project_opt_in(local, tmp_path):
    expected = []
    for i, (_label, (_, location, key)) in enumerate(ADAPTERS.items()):
        if not location:
            continue
        p = tmp_path / location
        p.parent.mkdir(parents=True, exist_ok=True)
        name = f"example{i}"
        expected.append(name)
        if p.suffix == ".toml":
            p.write_text(f'[{key}.{name}]\ncommand = "demo"\n')
        else:
            write_json(p, {key: {name: {"command": "demo"}}})
    project = tmp_path / "project"
    write_json(
        project / ".mcp.json", {"mcpServers": {"project-example": {"command": "demo"}}}
    )
    plan = discover(local)
    assert sorted(c["name"] for c in plan.connectors) == sorted(expected)
    local.projects = [project]
    local.hidden = {"Codex"}
    plan = discover(local)
    assert all(c["client"] != "Codex" for c in plan.connectors)
    assert any(c["origin"] == "project" for c in plan.connectors)


def test_enabled_plugin_and_restricted_skills(local, tmp_path):
    base = tmp_path / ".gemini/config"
    for name in ("chemistry", "documentation", "stale"):
        root = base / "plugins" / name
        skill(root / "skills" / name, name=name)
        write_json(
            root / "mcp_config.json", {"mcpServers": {name: {"command": "demo"}}}
        )
    write_json(
        base / "config.json",
        {
            "plugins": {
                "documentation": {},
                "chemistry": {},
                "stale": {"enabled": False},
            }
        },
    )
    live = LiveIndex(local)
    live.refresh()
    assert select(live.read(), "reference")[0]["name"] == "chemistry"
    assert select(live.read(), "skill")[0]["name"] == "documentation"
    assert "stale" not in live.target.read_text()
    write_json(base / "config.json", {"plugins": {}})
    assert live.refresh() and not live.read()["cards"]


def test_grok_cache_scope_retirement_and_import(local, tmp_path):
    base = tmp_path / ".grokbot/desktop-mcp-tool-catalog"
    cache = {
        "accountScope": "scope-one",
        "serverIdentifier": "user-reports",
        "listStartedAtMs": 15,
        "tools": [{"name": "list_reports", "description": "private metadata"}],
    }
    write_json(base / "first.json", cache)
    live = LiveIndex(local)
    assert live.refresh()
    row = live.read()["cards"][0]
    assert row["methods"] == ["list_reports"] and row["id"] == "connector:reports"
    assert (
        "scope-one" not in live.target.read_text()
        and "private metadata" not in live.target.read_text()
    )
    write_json(base / "second.json", dict(cache, accountScope="scope-two"))
    assert live.refresh() and not live.read()["cards"]
    local.account = digest("scope-one")
    assert live.refresh() and len(live.read()["cards"]) == 1
    write_json(base / "state.json", {"invalidatedAtMs": 16})
    assert live.refresh() and not live.read()["cards"]
    path = tmp_path / "export.json"
    local.imports = {"Grok Bot": path}
    write_json(
        path, {"version": 1, "connectors": [{"name": "example", "methods": ["hello"]}]}
    )
    assert live.refresh() and live.read()["method_count"] == 1
    write_json(
        path,
        {
            "version": 1,
            "connectors": [{"name": "example", "url": "https://example.invalid"}],
        },
    )
    assert not live.refresh() and not live.health()["ok"]
    path.chmod(0o644)
    assert not live.refresh() and not live.health()["ok"]


def test_settings_validation(tmp_path):
    p = tmp_path / "settings.toml"
    p.write_text(
        '[hub]\nbuiltin=false\n[skills]\nOne=["skills"]\n[[connectors]]\nclient="Other"\npath="x.json"\n'
    )
    s = Settings.load(p, home=tmp_path)
    assert s.roots["One"] == [tmp_path / "skills"]
    assert not s.builtin
    p.chmod(0o666)
    with pytest.raises(ValueError):
        Settings.load(p, home=tmp_path)
    p.chmod(0o600)
    for origin in (
        "http://example.org",
        "https://user@example.org",
        "https://example.org/?key=test",
        "file:///tmp/config",
    ):
        p.write_text('[hub]\ngateway="' + origin + '"\n')
        with pytest.raises(ValueError):
            Settings.load(p, home=tmp_path)


@pytest.mark.asyncio
async def test_two_agents_receive_live_changes_without_reconnecting(local, tmp_path):
    root = skill(tmp_path / ".codex/skills/new-flow")
    p = tmp_path / ".claude.json"
    write_json(p, {"mcpServers": {"native": {}}})
    first = LiveIndex(local)
    second = LiveIndex(local)

    async def call(c, m, **params):
        return (await c.call_tool(m, params)).structured_content

    async with (
        Client(bridge.create_server(local, "Claude Code", live=first)) as a,
        Client(bridge.create_server(local, "Antigravity", live=second)) as b,
    ):
        assert {x.name for x in await a.list_tools()} == {
            "search",
            "open_item",
            "call_tool",
            "execute",
            "native_tool",
        }
        assert not await a.list_resources()
        index = await call(a, "search", query="new flow", source="Codex")
        key = index["matches"][0]["id"]
        assert "allowed-tools" not in (await call(a, "open_item", id=key))["text"]
        assert not (await call(b, "search", query="new flow", source="Grok"))["matches"]
        assert (await call(b, "open_item", id="connector:native"))["native"]
        skill(root, "Now changed")
        write_json(p, {"mcpServers": {"native": {}, "changed": {}}})
        async with asyncio.timeout(12):
            # Read the on-disk generation only. No search triggers this update.
            while first.read().get("generation", 0) <= index["generation"] or not any(  # noqa: ASYNC110
                r["id"] == "connector:changed" for r in first.read().get("cards", [])
            ):
                await asyncio.sleep(0.05)
        changed = await call(b, "open_item", id=key)
        assert "Now changed" in changed["text"]
        assert (await call(b, "search", query="changed", kind="connector"))["matches"][
            0
        ]["id"] == "connector:changed"
        for name, kwargs in (
            ("call_tool", {"name": "native", "arguments": {}}),
            ("execute", {"code": "return 1", "tools": ["native"]}),
        ):
            assert (await b.call_tool(name, kwargs, raise_on_error=False)).is_error


@pytest.mark.asyncio
async def test_private_queries_never_cross_gateway(local, tmp_path, monkeypatch):
    root = skill(tmp_path / ".claude/skills/new-flow")
    calls = []

    async def fake(origin):
        calls.append(origin)
        return bridge.EMPTY

    async def fail(*args):
        raise AssertionError("not a shared operation")

    monkeypatch.setattr(bridge, "fetch_metadata", fake)
    monkeypatch.setattr(bridge, "remote", fail)
    local.gateway = "https://gateway.example"
    lib = bridge.Library(local)
    await lib.update()
    hit = lib.matches("new flow")["matches"][0]
    assert "location" not in hit
    await lib.open(hit["id"], "SKILL.md", 0)
    assert calls == [local.gateway]
    (root / "SKILL.md").write_text("unexpected")
    with pytest.raises(ToolError):
        await lib.open(hit["id"], "SKILL.md", 0)
    with pytest.raises(ToolError):
        await lib.open(hit["id"], "../missing", 0)
    previous = lib.catalog
    with pytest.raises((ValueError, KeyError)):
        lib.update_public({"revision": "a", "skills": [{"name": "bad"}], "servers": []})
    assert previous == lib.catalog
