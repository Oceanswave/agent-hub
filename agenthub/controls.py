"""Bound HTTP traffic and upstream work. Metrics never contain user input or IP labels."""

from __future__ import annotations

import asyncio
import os
import time
from collections import Counter, OrderedDict
from functools import lru_cache
from typing import Any

from fastmcp.exceptions import ToolError
from jsonschema import Draft202012Validator

from .storage import encode


def setting(key, default, high):
    value = int(os.getenv(key, str(default)))
    if not 1 <= value <= high:
        raise ValueError("Check HTTP policy limits")
    return value


class Traffic:
    """Per-service process, per-profile, bounded token buckets."""

    def __init__(self):
        self.counts = Counter()
        self.buckets = OrderedDict()
        self.limits = {}

    def allow(self, profile, client, rate):
        now = time.monotonic()
        key = profile, client
        last, count = self.buckets.pop(key, (now, rate))
        count = min(rate, count + max(0, now - last) * rate / 60)
        allowed = count >= 1
        self.buckets[key] = (now, count - int(allowed))
        if len(self.buckets) > 2048:
            self.buckets.popitem(last=False)
        self.counts[profile, "accepted" if allowed else "rate_limited"] += 1
        return allowed

    def increment(self, profile, kind, amount=1):
        self.counts[profile, kind] += amount

    def render(self, profile):
        names = [
            "accepted",
            "rate_limited",
            "completed",
            "failed",
            "elapsed_ms",
            "retried",
            "circuit_open",
            "schema_rejected",
        ]
        return "".join(
            f"# TYPE agent_hub_{n}_total counter\nagent_hub_{n}_total {self.counts[profile, n]}\n"
            for n in names
        )


TRAFFIC = Traffic()


class Circuit:
    """Count consecutive provider failures. Probe once after a short cooldown."""

    def __init__(self, threshold=3, cooldown=20.0):
        self.threshold = threshold
        self.cooldown = cooldown
        self.failed = 0
        self.until = 0.0
        self.testing = False

    def enter(self):
        if self.until:
            if self.testing or time.monotonic() < self.until:
                raise ToolError("This provider is cooling down. Try again shortly.")
            self.testing = True

    def finish(self, successful):
        self.testing = False
        if successful:
            self.failed = 0
            self.until = 0
            return
        self.failed += 1
        if self.failed >= self.threshold:
            self.until = time.monotonic() + self.cooldown


@lru_cache(maxsize=512)
def circuit(profile, endpoint, method):
    return Circuit()


def validator(schema: dict[str, Any]):
    if (
        not isinstance(schema, dict)
        or schema.get("type") != "object"
        or len(encode(schema)) > 131072
    ):
        raise ValueError("Expected a bounded object schema")

    def verify(value, depth=0):
        if depth > 32:
            raise ValueError("Schema nesting limit exceeded")
        if isinstance(value, list):
            for child in value:
                verify(child, depth + 1)
        elif isinstance(value, dict):
            for key, child in value.items():
                if (
                    key in {"$id", "$dynamicRef", "$recursiveRef"}
                    or key == "$ref"
                    and not str(child).startswith("#/")
                ):
                    raise ValueError("Only local schema definitions are allowed")
                verify(child, depth + 1)

    verify(schema)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_input(checked, arguments):
    if (
        not isinstance(arguments, dict)
        or len(encode(arguments)) > 65536
        or not checked.is_valid(arguments)
    ):
        raise ToolError("Invalid arguments. Check the pinned input schema.")


async def resilient(profile, endpoint, method, operation):
    gate = circuit(profile, endpoint, method)
    try:
        gate.enter()
    except ToolError:
        TRAFFIC.increment(profile, "circuit_open")
        raise
    ok = False
    dispatched = False

    def sending():
        nonlocal dispatched
        dispatched = True

    try:
        async with asyncio.timeout(25):
            for attempt in range(2):
                try:
                    result = await operation(sending)
                    ok = True
                    return result
                except (TimeoutError, OSError):
                    # Only connection or discovery can be retried. Never replay a sent call.
                    if dispatched or attempt:
                        raise
                    TRAFFIC.increment(profile, "retried")
                    await asyncio.sleep(0.15)
    finally:
        gate.finish(ok)
