"""Optional local call-through for individually reviewed, credential-free HTTPS tools.

This module never launches a configured program or imports a client's HTTP headers.
A changed source is immediately ineligible, even before the next background scan.
"""

from __future__ import annotations

import asyncio
import re

from fastmcp.exceptions import ToolError

from .storage import digest, ensure_private, exclusive, private_json, write_json


def approved_file(settings):
    return settings.state / "routes.json"


def identity(client, server):
    return digest([client, server])[:12]


def index_routes(settings, plan):
    """Join review records to the exact enabled, unambiguous source in memory."""
    path = approved_file(settings)
    plan.files.add(path)
    records = private_json(path, {})
    for key, row in sorted(records.items()):
        source = row["client"], row["server"]
        candidates = plan.candidates.get(source, [])
        if (
            len(candidates) != 1
            or candidates[0][0] != row["source"]
            or key != identity(*source)
        ):
            plan.issues.append(
                "A reviewed route is paused. Check its source and review again."
            )
            continue
        for name, spec in row["tools"].items():
            plan.routed.append(
                {
                    "kind": "tool",
                    "id": f"local:{key}:{name}",
                    "name": name,
                    "source": row["client"] + " · " + row["server"],
                    "description": spec["description"],
                    "inputSchema": spec["parameters"],
                    "native": False,
                    "status": "Approved local route",
                    "pin": digest(row),
                }
            )


def select(settings, client, server):
    from .sources import discover

    plan = discover(settings)
    matches = plan.candidates.get((client, server), [])
    if len(matches) != 1:
        raise ValueError(
            "Expected one enabled, credential-free HTTPS definition. Other connectors stay native."
        )
    return matches[0]


def operation(
    settings, action, *, client=None, server=None, url=None, tools=(), approve=None
):
    from .controls import validator
    from .publish import address, capture, check

    ensure_private(settings.state)
    path = approved_file(settings)
    pending = settings.state / "route-review.json"
    with exclusive(settings.state / "route.lock"):
        active = private_json(path, {})
        if action == "list":
            from .sources import discover

            plan = discover(settings)
            return [
                {
                    "client": row["client"],
                    "server": row["server"],
                    "tools": sorted(row["tools"]),
                    "active": any(r["pin"] == digest(row) for r in plan.routed),
                }
                for row in active.values()
            ]
        if action == "approve":
            row = private_json(pending)
            check(
                row and digest(row) == approve,
                "Review and approve exactly one pending route",
            )
            source, _ = select(settings, row["client"], row["server"])
            check(source == row["source"], "Source changed. Review again.")
            active[identity(row["client"], row["server"])] = row
            write_json(path, active)
            pending.unlink()
            return {"approved": True, "tools": sorted(row["tools"])}
        if action == "revoke":
            k = identity(client, server)
            check(k in active, "No matching route")
            del active[k]
            write_json(path, active)
            pending.unlink(missing_ok=True)
            return {"revoked": True}
        check(
            action == "plan" and bool(client and server and url and tools),
            "Choose source, HTTPS URL and individual methods",
        )
        source, actual = select(settings, client, server)
        check(url == actual, "Endpoint differs from the active source")
        address("local", url)
        check(
            len(tools) <= 64
            and len(set(tools)) == len(tools)
            and all(re.fullmatch(r"[A-Za-z0-9_-]{1,56}", t) for t in tools),
            "Select short, unique tool names",
        )
        found = asyncio.run(capture({"local": {"url": url, "tools": tools}}))
        for spec in found["local"]["tools"].values():
            validator(spec["parameters"])
        row = {
            "source": source,
            "client": client,
            "server": server,
            "tools": found["local"]["tools"],
        }
        write_json(pending, row)
        return {
            "client": client,
            "server": server,
            "tools": row["tools"],
            "approval": digest(row),
        }


def describe(row):
    return {
        k: row[k] for k in ("id", "source", "description", "inputSchema", "status")
    } | {
        "name": row["id"],
        "method": row["name"],
        "execution": "Call this exact local: id with call_tool. Approved HTTPS provider receives arguments. Unavailable in Code Mode.",
    }


async def invoke(settings, tool_id, arguments):
    from .codemode import unpack
    from .controls import validator
    from .gateway import RemoteTool
    from .sources import discover

    if not re.fullmatch(r"local:[0-9a-f]{12}:[A-Za-z0-9_-]{1,56}", tool_id):
        raise ToolError("Use the exact approved local tool ID.")
    try:
        # Re-read configuration and grants at the point of use. Never authorize from the search cache.
        plan = await asyncio.to_thread(discover, settings)
        card = next(r for r in plan.routed if r["id"] == tool_id)
        _, key, method = tool_id.split(":")
        row = private_json(approved_file(settings))[key]
        if digest(row) != card["pin"]:
            raise ValueError("Stale approval")
        [(source, url)] = plan.candidates[row["client"], row["server"]]
        if source != row["source"]:
            raise ValueError("Stale source")
        remote = RemoteTool(
            name="local__" + method,
            remote_name=method,
            parameters=card["inputSchema"],
            checked=validator(card["inputSchema"]),
            description=card["description"],
            endpoint=url,
        )
        return {"result": unpack(await remote.run(arguments))}
    except ToolError:
        raise
    except Exception:
        raise ToolError(
            "Local route is unavailable. Review the source and its approval."
        ) from None
