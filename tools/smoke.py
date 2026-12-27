"""Exercise the demo HTTP deployment. Use only the fixture catalog or an equivalent clone."""

import argparse
import asyncio
import json
from urllib.request import urlopen

from fastmcp import Client


def initial(origin):
    for path in ("healthz", "readyz", "catalog.json"):
        with urlopen(origin + "/" + path, timeout=8) as r:
            state = json.load(r)
        if path == "healthz":
            assert state["ok"] and state["worker"]
        if path == "catalog.json":
            assert sorted(x["name"] for x in state["skills"]) == [
                "release-notes",
                "service-health",
            ]


async def check(origin):
    await asyncio.to_thread(initial, origin)
    basics = {"get_skill", "list_servers", "search_skills"}
    handlers = {"execute", "search", "get_schema"}
    expected = {
        "/discover/mcp": {"search", "execute", "open_item", "call_tool"},
        "/direct/mcp": basics,
        "/mcp": basics | handlers,
        "/code/mcp": handlers,
        "/single/mcp": {"code"},
    }
    for path, names in expected.items():
        async with Client(origin + path, init_timeout=15, timeout=40) as client:
            listed = {t.name for t in await client.list_tools()}
            assert listed == names
            if path == "/discover/mcp":
                assert not await client.list_resources()
                result = (
                    await client.call_tool("search", {"query": "incident"})
                ).structured_content
                assert result["matches"][0]["id"] == "skill:service-health"
                doc = (
                    await client.call_tool(
                        "open_item",
                        {
                            "id": "skill:service-health",
                            "path": "references/checklist.md",
                        },
                    )
                ).structured_content
                assert "Checklist" in doc["text"]
            if "execute" in names or "code" in names:
                operation = "code" if "code" in names else "execute"
                args = {
                    "code": 'return (await codemode.get_skill({name:"release-notes"})).name;'
                }
                if operation == "execute":
                    args["tools"] = ["get_skill"]
                result = (await client.call_tool(operation, args)).structured_content
                assert result == {"result": "release-notes"}
            print(path, len(listed), "passed")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("origin", nargs="?", default="http://127.0.0.1:8765")
    asyncio.run(check(p.parse_args().origin.rstrip("/")))
