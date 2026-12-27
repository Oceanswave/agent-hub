"""Coalesced discovery. Any local client can take over after the first one exits."""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .sources import Plan, Settings, discover
from .storage import (
    SKIP,
    digest,
    ensure_private,
    exclusive,
    private_json,
    safe_string,
    stamp,
    write_json,
)

FORMAT = 3
MAX_ENTRIES = 100_000
MAX_DEPTH = 16


def utc():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass
class Package:
    path: Path
    labels: set[str]
    restricted: bool
    members: list[str]
    signature: str


@dataclass
class Inputs:
    registry: Plan
    packages: list[Package]
    fingerprint: str
    watched: set[Path]
    issues: list[str]


def walk(root, count):
    todo = [(root, "", 0)]
    info = []
    while todo:
        folder, prefix, depth = todo.pop()
        if depth > MAX_DEPTH:
            raise ValueError("Nested skill tree too deep")
        with os.scandir(folder) as entries:
            for entry in entries:
                if (
                    entry.name.startswith(".")
                    or entry.name in SKIP
                    or not safe_string(entry.name, 240)
                ):
                    continue
                count[0] += 1
                if count[0] > MAX_ENTRIES:
                    raise ValueError("Review the configured skill roots")
                rel = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    todo.append((Path(entry.path), rel + "/", depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    info.append(
                        (
                            rel,
                            stat.st_dev,
                            stat.st_ino,
                            stat.st_size,
                            stat.st_mtime_ns,
                            stat.st_ctime_ns,
                            stat.st_nlink,
                        )
                    )
    return sorted(info)


def inventory(plan: Plan, *, extra=None, link_roots=()):
    by_path = {}
    issues = plan.issues.copy()
    roots = {p.resolve() for p in link_roots if p.is_dir() and not p.is_symlink()}
    watched = {p for p in plan.files if p.is_file() and not p.is_symlink()}
    for _client, folder, _restricted in plan.roots:
        if folder.is_dir() and not folder.is_symlink():
            roots.add(folder.resolve())
    observed = set()
    for client, folder, restricted in plan.roots:
        if not folder.is_dir() or folder.is_symlink():
            continue
        root = folder.resolve()
        if root not in roots:
            continue
        watched.add(root)
        observed.add((client, str(root), restricted))
        for item in sorted(root.iterdir()):
            if (
                item.name.startswith(".")
                or item.name in SKIP
                or not safe_string(item.name)
            ):
                continue
            try:
                source = item.resolve(strict=True) if item.is_symlink() else item
            except (OSError, RuntimeError):
                issues.append(f"{client} · {item.name} has a broken link")
                continue
            if source.parent not in roots:
                if item.is_symlink():
                    issues.append(client + " · link outside allowed skill roots")
                continue
            entry = source / "SKILL.md"
            if entry.is_symlink() or not entry.is_file():
                continue
            if item.is_symlink():
                watched.add(source)
            labels, locked = by_path.get(source, (set(), False))
            labels.add(client)
            by_path[source] = (labels, restricted or locked)

    packages = []
    count = [0]
    for path, (clients, locked) in sorted(by_path.items()):
        values = (
            walk(path, count)
            if not locked
            else [("SKILL.md", stamp(path / "SKILL.md"))]
        )
        packages.append(
            Package(path, clients, locked, [v[0] for v in values], digest(values))
        )
    identity = {
        "version": FORMAT,
        "context": extra,
        "roots": sorted(observed),
        "issues": sorted(issues),
        "packages": [
            (str(x.path), sorted(x.labels), x.restricted, x.signature) for x in packages
        ],
        # Selected names are already in the registration digest. Keep that
        # identity stable as readers add support for additional selectors.
        "servers": sorted(
            (
                dict(r, methods=[])
                if r["origin"] in {"settings", "plugin", "project"}
                else r
                for r in plan.connectors
            ),
            key=digest,
        ),
        "routes": plan.routed,
        "registrations": sorted(plan.signatures.items()),
    }
    return Inputs(plan, packages, digest(identity), watch_roots(watched), issues)


def watch_roots(paths):
    """One recursive subscription covers its children, including atomic file changes."""
    return {p for p in paths if paths.isdisjoint(p.parents)}


def changes(old, new):
    def signatures(items):
        return {c["id"]: digest(c) for c in items.get("cards", [])}

    before = signatures(old)
    after = signatures(new)
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(
            k for k in after.keys() & before.keys() if before[k] != after[k]
        ),
    }


class LiveIndex:
    """One writer per private state directory. Readers see whole generations."""

    def __init__(
        self,
        settings: Settings,
        *,
        target=None,
        prepare=None,
        compile_index=None,
        after=None,
    ):
        self.settings = settings
        self.dir = settings.state
        ensure_private(self.dir)
        self.target = target or self.dir / "index.json"
        self.checkpoint = self.dir / "check.json"
        self.prepare = prepare or self._prepare
        self.scoped = prepare is None
        self.compile_index = compile_index or self._build
        self.after = after
        self.watched = set()
        self._next = 0.0
        self._gate = asyncio.Lock()

    def _prepare(self):
        s = self.settings
        return inventory(
            discover(s), extra=[s.prefer, sorted(s.ignore), sorted(s.hidden)]
        )

    def _build(self, inputs, previous):
        from .catalog import compile_index

        return compile_index(self.settings, inputs, previous)

    def health(self):
        return self.selected(self.checkpoint)

    def read(self):
        return self.selected(self.target)

    def selected(self, file):
        data = private_json(file, {})
        if self.scoped and data.get("view") != self.settings.view():
            return {}
        return data

    def refresh(self, *, force=False, wait=True, scheduled=False):
        with exclusive(
            self.dir / "writer.lock", wait=wait or not self.target.exists()
        ) as writer:
            if not writer:
                return False
            last = self.health()
            if (
                not force
                and scheduled
                and self.target.is_file()
                and 0 <= time.time() - last.get("checked_at", 0) < self.settings.delay
            ):
                return False
            try:
                inputs = self.prepare()
                self.watched = inputs.watched
                target_stamp = stamp(self.target)
                changed = (
                    force
                    or not target_stamp
                    or last.get("inputs") != inputs.fingerprint
                    or list(target_stamp) != last.get("target")
                )
                state = {
                    "checked_at": time.time(),
                    "checked": utc(),
                    "inputs": inputs.fingerprint,
                    "ok": True,
                }
                if self.scoped:
                    state["view"] = self.settings.view()
                if changed:
                    previous = self.read()
                    report = self.compile_index(inputs, previous)
                    ids = [r["id"] for r in report["cards"]]
                    if len(ids) != len(set(ids)):
                        raise ValueError("Conflicting item IDs")
                    report["created"] = utc()
                    report["generation"] = int(previous.get("generation", 0)) + 1
                    report["changes"] = changes(previous, report)
                    report["inputs"] = inputs.fingerprint
                    if self.scoped:
                        report["view"] = state["view"]
                    write_json(self.target, report)
                    if self.after is not None:
                        self.after(report)
                state["target"] = list(stamp(self.target))
                state["checked_at"] = time.time()
                state["checked"] = utc()
                write_json(self.checkpoint, state)
                return changed
            except Exception as error:
                # Parser messages and tracebacks can contain fragments of a file.
                state = {
                    **last,
                    "ok": False,
                    "checked": utc(),
                    "checked_at": time.time(),
                    "failure": type(error).__name__,
                }
                if self.scoped:
                    state["view"] = self.settings.view()
                write_json(self.checkpoint, state)
                if not self.target.is_file() or not self.read():
                    raise RuntimeError(
                        "Initial scan failed. Check file formats and source permissions."
                    ) from None
                return False

    async def update(self, force=False):
        if not force and time.monotonic() < self._next and self.target.is_file():
            return False
        async with self._gate:
            if not force and time.monotonic() < self._next and self.target.is_file():
                return False
            changed = await asyncio.to_thread(
                self.refresh, force=force, wait=force, scheduled=True
            )
            self._next = time.monotonic() + self.settings.delay
            return changed

    async def _lead(self, stop):
        from watchfiles import awatch

        while not stop.is_set():
            try:
                await asyncio.to_thread(self.refresh, wait=True)
                targets = sorted(str(p) for p in self.watched if p.exists())
                if targets:
                    fallback_at = time.monotonic() + self.settings.fallback
                    async for _events in awatch(
                        *targets,
                        stop_event=stop,
                        yield_on_timeout=True,
                        rust_timeout=450,
                        debounce=450,
                        step=130,
                        ignore_permission_denied=True,
                    ):
                        if stop.is_set():
                            return
                        if not _events and time.monotonic() < fallback_at:
                            continue
                        await asyncio.to_thread(self.refresh, wait=True)
                        fallback_at = time.monotonic() + self.settings.fallback
                        if set(targets) != {str(p) for p in self.watched if p.exists()}:
                            break
                    continue
            except (OSError, ValueError, RuntimeError):
                # A target may have been replaced or the host may not support
                # filesystem notifications. A full rescan is the fallback.
                pass
            await wait_stop(stop, self.settings.fallback)

    async def watch(self, stop):
        while not stop.is_set():
            with exclusive(self.dir / "observer.lock", wait=False) as leader:
                if leader:
                    await self._lead(stop)
                    return
            await wait_stop(stop, max(self.settings.delay, 2))

    @contextlib.asynccontextmanager
    async def lifespan(self, _server=None):
        stop = asyncio.Event()
        worker = asyncio.create_task(self.watch(stop)) if self.settings.watch else None
        try:
            yield {}
        finally:
            stop.set()
            if worker:
                try:
                    await asyncio.wait_for(asyncio.shield(worker), timeout=0.75)
                except TimeoutError:
                    worker.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await worker


async def wait_stop(stop, seconds):
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        return
