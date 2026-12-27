"""Human-reviewed publication. No access to the local index or client settings."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from .access import reviewed_read_only, upstream
from .catalog import portable
from .storage import (
    MAX_FILE,
    SECRET,
    atomic,
    config,
    digest,
    encode,
    ensure_private,
    exclusive,
    private_json,
    read_bytes,
    read_member,
    safe_string,
    write_json,
)

MAX_RELEASE = 32 * 1024 * 1024
IDENTITY = re.compile(
    rb"(?i)(?:/(?:Users|Volumes|home|volume\d+)/|[a-z]:[\\/]Users[\\/]|\.ts\.net\b|\.local(?:host)?\b"
    rb"|(?:\b192\.168\.|\b10\.\d{1,3}\.|\b172\.(?:1[6-9]|2\d|3[01])\.)\d{1,3}\.\d{1,3}\b"
    rb"|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})"
)
NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"
REVISION = r"[0-9a-f]{16}"
MODES = ("discover", "direct", "combined", "code", "single")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inspect(data):
    check(
        not SECRET.search(data) and not IDENTITY.search(data),
        "A credential, personal address, network or machine path may be present. Review the source.",
    )


def package(name, record, base):
    check(
        re.fullmatch(NAME, name)
        and len(name) <= 64
        and set(record) <= {"path", "group", "files", "tags"},
        "Check skill name and registry fields",
    )
    group = record.get("group", "general")
    check(len(group) <= 64 and re.fullmatch(NAME, group), "Invalid collection name")
    tags = record.get("tags", [])
    check(
        isinstance(tags, list)
        and len(tags) <= 24
        and all(safe_string(t, 64) for t in tags),
        "Invalid search tags",
    )
    inspect(encode(tags))
    directory = (base / Path(record["path"]).expanduser()).absolute()
    check(
        not directory.is_symlink()
        and directory.is_dir()
        and directory.resolve() == Path(os.path.normpath(directory)),
        "Choose a physical skill folder",
    )
    selected = record.get("files", [])
    check(
        isinstance(selected, list)
        and len(selected) < 128
        and len(set(selected)) == len(selected)
        and "SKILL.md" not in selected,
        "List extra files once, excluding SKILL.md",
    )
    files = {}
    for member in ["SKILL.md", *sorted(selected)]:
        inspect(member.encode())
        data = read_member(directory.resolve(strict=True), member)
        if member == "SKILL.md":
            data = portable(data)
        inspect(data)
        check(0 < len(data) <= MAX_FILE, "Skill file is empty or too large")
        files[member] = base64.b64encode(data).decode("ascii")
    return {"group": group, "tags": tags, "files": files}


def address(server, value):
    parsed = urlsplit(value)
    check(
        re.fullmatch(r"[a-z][a-z0-9]{0,18}", server)
        and parsed.scheme == "https"
        and parsed.hostname
        and parsed.username is None
        and parsed.port in (None, 443)
        and not parsed.query
        and not parsed.fragment
        and "\\" not in value
        and all(32 < ord(x) < 127 for x in value),
        "Pin an HTTPS endpoint without embedded credentials, query or fragment",
    )
    inspect(value.encode())


def selection(items):
    return {n: (r["url"], sorted(r["tools"])) for n, r in items.items()}


def registry(path):
    data = config(path)
    check(
        isinstance(data, dict) and set(data) <= {"skills", "servers"} and data,
        "Use [skills] and [servers] in a dedicated registry",
    )
    providers = data.get("servers", {})
    for name, provider in providers.items():
        check(
            set(provider) == {"url", "tools"},
            "Use only url and tools in a server declaration",
        )
        address(name, provider["url"])
        tools = provider["tools"]
        check(
            isinstance(tools, list)
            and 0 < len(tools) <= 256
            and len(set(tools)) == len(tools)
            and all(
                re.fullmatch(r"[A-Za-z0-9_-]+", n) and len(n) + len(name) <= 62
                for n in tools
            ),
            "Select explicit, distinct tool names",
        )
    return data


async def capture(providers, credentials=None):
    limit = asyncio.Semaphore(4)

    async def get(name, item):
        url = item["url"]
        secret = credentials / (name + ".auth.json") if credentials else None
        async with limit, asyncio.timeout(25), upstream(url, secret) as remote:
            advertised = await remote.list_tools()
        selected = {}
        for key in sorted(item["tools"]):
            matches = [a for a in advertised if a.name == key]
            check(
                len(matches) == 1 and reviewed_read_only(url, matches[0]),
                "Select only available, unambiguous, read-only tools with annotations",
            )
            tool = matches[0]
            entry = {
                "parameters": tool.input_schema,
                "description": tool.description or key,
            }
            check(len(encode(entry)) <= 131072, "Oversized tool metadata")
            inspect(encode(entry))
            selected[key] = entry
        return name, {"url": url, "tools": selected}

    return dict(await asyncio.gather(*(get(k, v) for k, v in providers.items())))


def freeze(data, root, servers):
    from .gateway import Release

    check(
        selection(data.get("servers", {})) == selection(servers),
        "Selection changed. Run plan --refresh to review fresh schemas.",
    )
    skills = {k: package(k, r, root) for k, r in sorted(data.get("skills", {}).items())}
    body = {"skills": skills, "servers": servers}
    rev = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    result = {
        **body,
        "revision": rev,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    content = encode(result)
    check(len(content) <= MAX_RELEASE, "Release too large")
    Release(content)
    return result


def manifest(snapshot):
    items = {}
    for name, skill in snapshot.get("skills", {}).items():
        items["skill:" + name] = digest(skill)
        for member, body in skill["files"].items():
            items["file:" + name + "/" + member] = hashlib.sha256(
                base64.b64decode(body, validate=True)
            ).hexdigest()
    for server, provider in snapshot.get("servers", {}).items():
        for name, tool in provider["tools"].items():
            items["tool:" + server + "__" + name] = digest([provider["url"], tool])
    return items


def diff(old, new):
    a, b = manifest(old), manifest(new)
    return {
        "added": sorted(b.keys() - a.keys()),
        "removed": sorted(a.keys() - b.keys()),
        "changed": sorted(k for k in a.keys() & b.keys() if a[k] != b[k]),
    }


class Publisher:
    """Separate approvals and history per destination, private keys outside the shared mount."""

    def __init__(self, state: Path, directory: Path, *, private=False):
        self.directory = directory.absolute()
        check(not self.directory.is_symlink(), "Refusing a linked destination")
        self.target = self.directory / "catalog.json"
        self.private = private
        self.folder = (
            state / "releases" / digest([str(self.directory.resolve()), private])[:24]
        )
        check(
            not state.resolve().is_relative_to(self.directory.resolve()),
            "State and history must be outside the serving directory",
        )
        ensure_private(state)
        ensure_private(self.folder)
        self.history_dir = self.folder / "history"
        ensure_private(self.history_dir)
        self.lock = self.folder / "publisher.lock"
        self.pending = self.folder / "review.json"

    def current(self):
        if not self.target.exists():
            return {}
        from .gateway import Release

        content = read_bytes(self.target, MAX_RELEASE, private=self.private)
        Release(content)
        return json.loads(content)

    def plan(self, path, refresh=False):
        with exclusive(self.lock):
            current = self.current()
            spec = registry(path)
            providers = spec.get("servers", {})
            servers = {
                k: r for k, r in current.get("servers", {}).items() if k in providers
            }
            if refresh:
                servers = asyncio.run(
                    capture(providers, self.directory if self.private else None)
                )
            proposed = freeze(spec, path.resolve().parent, servers)
            details = {
                "before": current.get("revision"),
                "revision": proposed["revision"],
                "private": self.private,
                "changes": diff(current, proposed),
                "manifest": manifest(proposed),
            }
            write_json(
                self.pending,
                {
                    "before": details["before"],
                    "catalog": proposed,
                    "registry": digest(spec),
                },
            )
            return details

    def review(self):
        data = private_json(self.pending)
        check(data is not None, "Run plan first")
        snapshot = data["catalog"]
        decoded = {
            n: {
                p: base64.b64decode(content, validate=True).decode()
                for p, content in item["files"].items()
            }
            for n, item in snapshot["skills"].items()
        }
        return {
            "revision": snapshot["revision"],
            "files": decoded,
            "servers": snapshot["servers"],
        }

    def publish(self, path, approved):
        with exclusive(self.lock):
            review = private_json(self.pending)
            check(
                review
                and re.fullmatch(REVISION, approved)
                and review["catalog"]["revision"] == approved,
                "Approve exactly the reviewed revision",
            )
            spec = registry(path)
            check(digest(spec) == review["registry"], "Registry changed. Plan again.")
            current = self.current()
            check(
                current.get("revision") == review["before"],
                "Destination changed. Plan again.",
            )
            fresh = freeze(spec, path.resolve().parent, review["catalog"]["servers"])
            check(
                fresh["revision"] == approved,
                "Source files changed. Review a new plan.",
            )
            if current and current["revision"] == approved:
                return {"revision": approved, "changed": False}
            return self._activate(current, fresh)

    def _activate(self, current, catalog):
        fresh = not self.directory.exists()
        self.directory.mkdir(
            exist_ok=True, parents=True, mode=0o700 if self.private else 0o755
        )
        if fresh and not self.private:
            self.directory.chmod(0o755)
        if self.private:
            ensure_private(self.directory)
            check(
                (self.directory / "profile.json").is_file(),
                "Initialize a private profile first",
            )
        else:
            check(
                not (self.directory / "profile.json").exists()
                and not any(self.directory.glob("*.auth.json")),
                "A private profile must stay private",
            )
        for item in [current, catalog]:
            if item:
                check(re.fullmatch(REVISION, item["revision"]), "Bad revision")
                write_json(self.history_dir / (item["revision"] + ".json"), item)
        atomic(self.target, encode(catalog), mode=0o600 if self.private else 0o644)
        return {
            "revision": catalog["revision"],
            "changed": True,
            "changes": diff(current, catalog),
        }

    def history(self):
        current = self.current().get("revision")
        return [
            {
                "revision": p.stem,
                "active": current == p.stem,
                "created": private_json(p)["created"],
            }
            for p in sorted(
                self.history_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        ]

    def rollback(self, revision):
        from .gateway import Release

        check(re.fullmatch(REVISION, revision), "Invalid revision")
        with exclusive(self.lock):
            data = private_json(self.history_dir / (revision + ".json"))
            check(
                data and Release(encode(data)).revision == revision,
                "Unknown or invalid revision",
            )
            return self._activate(self.current(), data)


def create_profile(directory, key_file, mode):
    check(
        mode in MODES
        and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", directory.name)
        and directory.name != "shared",
        "Choose a named profile and supported mode",
    )
    check(
        not key_file.resolve().is_relative_to(directory.resolve()),
        "Store the client key separately",
    )
    ensure_private(directory)
    dest = directory / "profile.json"
    check(
        not dest.exists() and not (directory / "catalog.json").exists(),
        "Choose a new profile",
    )
    value = secrets.token_urlsafe(36)
    fd = os.open(key_file, os.O_CREAT | os.O_WRONLY | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value + "\n")
    write_json(
        dest, {"mode": mode, "key_sha256": hashlib.sha256(value.encode()).hexdigest()}
    )
    return {"profile": directory.name, "mode": mode, "key_written": True}
