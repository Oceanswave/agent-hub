"""Measure protocol payloads for a snapshot without contacting providers."""

from fastmcp import Client

from .gateway import Store, make_server, surface
from .storage import encode


async def context_budget(directory):
    store = Store(directory / "catalog.json")
    direct = make_server(store)
    metrics = {}
    for name in ("discover", "direct", "combined", "code", "single"):
        server = surface(name, direct, store)
        async with Client(server) as client:
            tools = [
                t.model_dump(mode="json", by_alias=True, exclude_none=True)
                for t in await client.list_tools()
            ]
            resources = [
                r.model_dump(mode="json", by_alias=True, exclude_none=True)
                for r in await client.list_resources()
            ]
            prompts = [
                p.model_dump(mode="json", by_alias=True, exclude_none=True)
                for p in await client.list_prompts()
            ]
            metrics[name] = {
                "tools": len(tools),
                "tool_bytes": len(encode(tools)),
                "resources": len(resources),
                "resource_bytes": len(encode(resources)),
                "prompts": len(prompts),
                "prompt_bytes": len(encode(prompts)),
            }
    revision = store.get().revision
    return {
        "revision": revision,
        "unit": "UTF-8 bytes in compact JSON arrays, excluding transport framing",
        "modes": metrics,
    }
