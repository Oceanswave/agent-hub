"""Exercise the five client layouts against synthetic data in a temporary home."""

import asyncio
import json
from contextlib import AsyncExitStack

import pytest
from fastmcp import Client

from agenthub.local import create_server
from agenthub.sources import Settings
from agenthub.storage import atomic, write_json

OWNERS = ["Codex", "Antigravity", "Claude Code", "Claude Desktop", "Grok Bot"]
APP = "Library/Application Support/Claude"


def fixture(home, version):
    roots = [
        ".codex/skills",
        ".gemini/config/skills",
        ".claude/skills",
        APP + "/installed/sample/skills",
        ".grokbot/skills",
    ]
    for number, root in enumerate(roots):
        name = f"fixture-workflow-{number}"
        p = home / root / name / "SKILL.md"
        if version:
            atomic(
                p,
                (
                    f"---\nname: {name}\ndescription: Fixture number {number}\nallowed-tools: example\n---\nSample revision {version}.\n"
                ).encode(),
            )
        else:
            p.unlink(missing_ok=True)
    names = [f"fixture-provider-{n}" for n in range(5)]
    enabled = version == 1
    cfg = f'[mcp_servers.{names[0]}]\ncommand="do-not-execute"\nenabled={str(enabled).lower()}\n'
    atomic(
        home / ".codex/config.toml", (cfg if version else "[mcp_servers]\n").encode()
    )
    for n, filename in enumerate(
        [
            ".gemini/config/mcp_config.json",
            ".claude.json",
            APP + "/claude_desktop_config.json",
        ],
        1,
    ):
        row = {
            "command": "do-not-execute",
            "disabled": not enabled,
            "args": ["private-canary-argument"],
            "env": {"EXAMPLE": "sample-only"},
        }
        write_json(home / filename, {"mcpServers": {names[n]: row} if version else {}})
    plugins = (
        [{"enabled": True, "installPath": str(home / APP / "installed/sample")}]
        if version
        else []
    )
    write_json(
        home / APP / "plugin-list/space/profile/plugins.json", {"plugins": plugins}
    )
    obj = {
        "name": names[4],
        "methods": ["lookup_fixture"],
        "status": "connected" if enabled else "disabled",
    }
    write_json(
        home / "imports/grok.json",
        {"version": 1, "connectors": [obj] if version else []},
    )


async def call(c, tool, **args):
    result = await c.call_tool(tool, args)
    return result.structured_content


@pytest.mark.asyncio
async def test_changes_across_five_agent_layouts(tmp_path):
    home = tmp_path.resolve()
    settings = Settings(
        home,
        home / "state",
        delay=0.16,
        fallback=0.7,
        imports={"Grok Bot": home / "imports/grok.json"},
    )
    hub = home / "state/index.json"
    async with AsyncExitStack() as scope:
        readers = []
        for owner in OWNERS:
            c = await scope.enter_async_context(
                Client(create_server(settings, client=owner), timeout=60)
            )
            readers.append(c)
            assert {t.name for t in await c.list_tools()} == {
                "search",
                "open_item",
                "call_tool",
                "execute",
                "native_tool",
            }
            assert not await c.list_resources()
            assert not (await call(c, "search", query="fixture"))["matches"]
        opened = {}
        for version in (1, 2, 0):
            fixture(home, version)
            # No client query should be needed to activate the current generation.
            async with asyncio.timeout(60):
                for _ in range(500):
                    data = json.loads(hub.read_bytes())
                    rows = data["cards"]
                    workflows = [r for r in rows if r["kind"] == "skill"]
                    providers = [r for r in rows if r["kind"] == "connector"]
                    if not version and not rows:
                        break
                    if (
                        version
                        and len(workflows) == len(providers) == 5
                        and all(
                            (r["status"] == "Disabled") == (version == 2)
                            for r in providers
                        )
                    ):
                        from agenthub.catalog import open_private

                        try:
                            if all(
                                f"revision {version}."
                                in open_private(r, "SKILL.md", 0)["text"]
                                for r in workflows
                            ):
                                break
                        except ValueError:
                            pass
                    await asyncio.sleep(0.1)
                else:
                    raise AssertionError("Did not converge")
            assert (
                "do-not-execute" not in hub.read_text()
                and "private-canary-argument" not in hub.read_text()
            )
            assert "sample-only" not in hub.read_text()
            for i, reader in enumerate(readers):
                for j, owner in enumerate(OWNERS):
                    for kind, prefix in (
                        ("skill", "workflow"),
                        ("connector", "provider"),
                    ):
                        query = f"fixture-{prefix}-{j}"
                        hits = (
                            await call(
                                reader, "search", query=query, source=owner, kind=kind
                            )
                        )["matches"]
                        if not version:
                            assert not hits, (i, j, kind, hits)
                            continue
                        assert len(hits) == 1, (i, j, kind, hits)
                        hit = hits[0]
                        if version == 1:
                            opened[i, j, kind] = hit["id"]
                        assert opened[i, j, kind] == hit["id"]
                        item = await call(reader, "open_item", id=hit["id"])
                        if kind == "skill":
                            assert f"revision {version}." in item["text"]
                            assert "allowed-tools" not in item["text"]
                        else:
                            assert item["native"] and item["source"] == owner
                            assert (item["status"] == "Disabled") == (version == 2)
                            if version == 2:
                                assert not item.get("method_names")


@pytest.mark.parametrize("phase", ["before_stat", "after_read"])
@pytest.mark.asyncio
async def test_atomic_replacement_during_search(tmp_path, local, monkeypatch, phase):
    import os

    from agenthub.live import LiveIndex
    from agenthub.local import Library

    write_json(tmp_path / ".claude.json", {"mcpServers": {"example": {}}})
    live = LiveIndex(local)
    live.refresh()
    lib = Library(local, live=live)
    # Arrange for the MCP reader to open the last health record while a
    # second client commits a complete replacement. No timing assumptions.
    live._next = float("inf")
    checkpoint = live.checkpoint
    replacement = tmp_path / "checkpoint.json"
    write_json(replacement, {**live.health(), "ok": False})
    original_stat = os.fstat
    target = checkpoint.stat()
    checks = 0

    def swap(fd):
        nonlocal checks
        s = original_stat(fd)
        if os.path.samestat(s, target):
            checks += 1
            if checks == (1 if phase == "before_stat" else 2):
                os.replace(replacement, checkpoint)
        return original_stat(fd)

    monkeypatch.setattr(os, "fstat", swap)
    await lib.update()
    result = lib.matches("example")
    assert "notice" in result
    assert result["matches"][0]["id"] == "connector:example"
    assert not replacement.exists()


def test_concurrent_swap_still_checks_permissions(tmp_path, monkeypatch):
    import os

    from agenthub.storage import private_json

    target = tmp_path / "visible.json"
    replacement = tmp_path / "wrong-mode.json"
    write_json(target, {"ok": True})
    write_json(replacement, {"ok": False})
    replacement.chmod(0o644)
    original = os.open

    def swap(p, *args, **kwargs):
        fd = original(p, *args, **kwargs)
        if p == target and replacement.exists():
            os.replace(replacement, target)
        return fd

    monkeypatch.setattr(os, "open", swap)
    with pytest.raises(ValueError, match="private regular file"):
        private_json(target)
