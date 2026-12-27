"""Resolve exact native owners. These records support review, never direct execution."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .sources import EXCLUDED, discover, label_ok, slug
from .storage import SECRET, digest, valid_name

# Different inventory sources sometimes describe one interactive client.
ALIASES = {
    "Codex CLI": "Codex",
    "Codex Desktop": "Codex",
    "Claude.ai via Claude Code": "Claude Code",
}
BLOCKED = re.compile(
    r"\b(disabled|failed|offline|unlinked|disconnected|sign-in|needs authentication|"
    r"authentication required|setup incomplete|unavailable|unverified|definition changed|"
    r"skills only|inconclusive|not connected|login required)\b",
    re.IGNORECASE,
)
SENSITIVE = re.compile(
    r"(?:secret|password|passwd|passphrase|authorization|cookie|credential|"
    r"headers?|apikey|privatekey|bearer|sessionid|sessionkey|"
    r"(?:access|refresh|auth|id|session|api|oauth|csrf|security)?token)s?$",
    re.IGNORECASE,
)


def principal(label):
    return ALIASES.get(label, label)


def screen(payload, *, limit=16_384):
    """Bound JSON before retaining it. A pattern check cannot replace human review."""
    if not isinstance(payload, dict):
        raise TypeError("Expected an object")
    raw = json.dumps(
        payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    if len(raw) > limit or SECRET.search(raw):
        raise ValueError("Unsafe payload")

    def visit(value, depth):
        if depth > 15:
            raise ValueError("Payload too deep")
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str) or SENSITIVE.search(
                    re.sub("[^a-zA-Z]", "", key)
                ):
                    raise ValueError("Sensitive field")
                visit(item, depth + 1)
        elif isinstance(value, list):
            for element in value:
                visit(element, depth + 1)
        elif isinstance(value, str):
            if SECRET.search(value.encode()) or "\x00" in value:
                raise ValueError("Sensitive value")
        elif value is not None and type(value) not in (float, int, bool):
            raise ValueError("Expected JSON")

    visit(payload, 0)
    return json.loads(raw)


def available(row):
    if (
        row.get("kind") != "connector"
        or not row.get("native")
        or row.get("status")
        in {"Native skills", "Disabled", "Needs attention", "Check connection"}
        or row["id"].split(":", 1)[-1] in EXCLUDED
    ):
        return {}
    owners = {}
    blocked = set()
    for entry in row["routes"]:
        label = entry["client"]
        app = principal(label)
        if not label_ok(app) or BLOCKED.search(entry["status"]):
            blocked.add(app)
        else:
            owners.setdefault(app, set()).add(label)
    return {k: v for k, v in owners.items() if k not in blocked}


def choices(row, method="", sender=""):
    active = available(row)
    if method:
        sources = set(row.get("method_clients", {}).get(method, []))
        active = {k: v for k, v in active.items() if v.intersection(sources)}
    return sorted(k for k in active if k != principal(sender))


def annotate(row, data, sender):
    """Attach bounded instructions, without conferring any authority."""
    if row.get("kind") != "connector":
        return data
    method = data.get("matched_method", "")
    owners = choices(row, method, sender)
    if owners:
        data["request_via"] = owners
        data["execution"] = (
            "Use native_tool(action=request, connector=this id, owner=one request_via app, "
            "method=exact name, arguments={...}). The owner must run it under its own permissions. "
            "No method list? Use action=describe first. A pending request is not a result."
        )
    else:
        data["execution"] = (
            "Use your own enabled native route or check the original app's connection."
        )
    return data


@dataclass(frozen=True)
class Target:
    sender: str
    owner: str
    connector: str
    method: str
    describe: bool = False


def resolve(live, target):
    """Refresh without the debounce shortcut. Never dispatch from fallback or stale data."""
    if (
        not label_ok(target.sender)
        or not label_ok(target.owner)
        or principal(target.owner) != target.owner
        or principal(target.sender) == target.owner
        or target.owner in live.settings.hidden
        or target.sender in live.settings.hidden
        or not re.fullmatch(r"connector:[a-z0-9-]{1,130}", target.connector)
        or (not target.describe and not valid_name(target.method))
        or (target.describe and target.method)
    ):
        raise ValueError("Invalid target")
    live.refresh(wait=True)
    check = live.health()
    data = live.read()
    if not check.get("ok") or not data or check.get("inputs") != data.get("inputs"):
        raise ValueError("Unhealthy source")
    row = next((r for r in data["cards"] if r["id"] == target.connector), None)
    if not row:
        raise ValueError("No such connector")
    sources = available(row).get(target.owner)
    if not sources:
        raise ValueError("No enabled route")
    key = target.connector.removeprefix("connector:")
    if key in live.settings.ignore or key in EXCLUDED:
        raise ValueError("Private selection")
    plan = discover(live.settings)
    visible = sources | {target.owner}
    if any(a in live.settings.hidden for a in visible):
        raise ValueError("Excluded source")
    if not target.describe:
        named = {
            n
            for n, values in row.get("method_clients", {}).items()
            if sources.intersection(values)
        }
        if named and target.method not in named:
            raise ValueError("Not an advertised method")
        for client in visible:
            if target.method not in plan.filtered(client, key, [target.method]):
                raise ValueError("Method disabled")
        if any(
            target.method.lower().startswith(p)
            for p in ("mcp__agent-hub__", "mcp__agent_hub__")
        ):
            raise ValueError("No recursive requests")
    signatures = sorted(
        (label, path, value)
        for (label, name, path), value in plan.signatures.items()
        if name == key and label in visible
    )
    if any(
        r["status"] == "disabled" and slug(r["name"]) == key and r["client"] in visible
        for r in plan.connectors
    ):
        raise ValueError("Registration disabled")
    # The owner and sender must agree on the same view and route throughout.
    # Unrelated edits to a skill do not invalidate a pending approval.
    return digest([live.settings.view(), row, signatures])
