"""Deny-by-default, separately keyed profiles. No credential is needed for the public catalog."""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import time
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path

from fastmcp.server.middleware import Middleware
from starlette.responses import JSONResponse

from .controls import TRAFFIC, setting
from .storage import read_bytes

LOG = logging.getLogger("uvicorn.error")
CALLER = ContextVar("caller", default="unattributed")
PROFILE = ContextVar("profile", default="shared")
REQUEST = ContextVar("trace", default="-")


def digest(value):
    return sha256(
        json.dumps(value, default=str, sort_keys=True, ensure_ascii=True).encode()
    ).hexdigest()


class Audit(Middleware):
    async def on_call_tool(self, context, call_next):
        start = time.monotonic()
        arguments = context.message.arguments or {}
        result = None
        try:
            result = await call_next(context)
            return result
        finally:
            event = {
                "event": "tool",
                "request": REQUEST.get(),
                "caller": CALLER.get(),
                "profile": PROFILE.get(),
                "tool": context.message.name
                if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", context.message.name)
                and result is not None
                else "unresolved",
                "ok": result is not None and not result.is_error,
                "ms": round(1000 * (time.monotonic() - start)),
            }
            TRAFFIC.increment(PROFILE.get(), "completed" if event["ok"] else "failed")
            TRAFFIC.increment(PROFILE.get(), "elapsed_ms", event["ms"])
            if os.getenv("HUB_AUDIT_HASHES") == "1":
                event["input_sha256"] = digest(arguments)
                if result is not None:
                    event["result_sha256"] = digest(result.model_dump(mode="json"))
            LOG.info("%s", json.dumps(event, separators=(",", ":")))


class Boundary:
    """Authentication is per outer HTTP request, including skill resources and tool discovery."""

    def __init__(self, app, profile="shared", key_hash=None):
        self.app = app
        self.profile = profile
        self.key_hash = key_hash
        self.rpm = setting("HUB_REQUESTS_PER_MINUTE", 600, 100000)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        if self.key_hash is not None:
            auth = headers.get(b"authorization", b"")
            if (
                sum(key == b"authorization" for key, _ in scope["headers"]) != 1
                or not auth.startswith(b"Bearer ")
                or len(auth) < 39
                or not hmac.compare_digest(self.key_hash, sha256(auth[7:]).hexdigest())
            ):
                return await JSONResponse(
                    {"error": "Unauthorized"},
                    401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
        peer = (scope.get("client") or ("local",))[0]
        if scope.get("method") == "POST" and not TRAFFIC.allow(
            self.profile, peer, self.rpm
        ):
            return await JSONResponse(
                {"error": "Too many requests"},
                429,
                headers={"Retry-After": str(1 + 60 // self.rpm)},
            )(scope, receive, send)
        # Tailscale Serve may supply a login name. It labels audit rows only, never grants access.
        who = headers.get(b"tailscale-user-login", b"")
        label = "ts:" + sha256(who).hexdigest()[:16] if who else "anonymous"
        import secrets

        trace = REQUEST.set(secrets.token_hex(8))
        caller = CALLER.set(label)
        profile = PROFILE.set(self.profile)
        try:
            return await self.app(scope, receive, send)
        finally:
            REQUEST.reset(trace)
            CALLER.reset(caller)
            PROFILE.reset(profile)


def profiles(root):
    """Optional private manifests, mounted only on the gateway. No inheritance from shared."""
    for p in sorted(Path(root).glob("*/profile.json")):
        profile = p.parent.name
        if not re.fullmatch("[a-z][a-z0-9-]{0,31}", profile) or profile == "shared":
            raise ValueError("Invalid profile")
        if p.parent.is_symlink() or p.is_symlink():
            raise ValueError("Refusing linked profiles")
        settings = json.loads(read_bytes(p, 16384))
        if not re.fullmatch("[a-f0-9]{64}", settings["key_sha256"]):
            raise ValueError("Invalid key hash")
        if settings["mode"] not in ("direct", "combined", "code", "single", "discover"):
            raise ValueError("Unknown mode")
        yield profile, p.parent, settings


def reviewed_read_only(url, tool):
    if tool.annotations is None:
        return False
    return bool(
        tool.annotations.read_only_hint and not tool.annotations.destructive_hint
    )


def upstream(url, credential=None):
    """Open a fresh client with a host-only credential bound to one exact URL."""
    from urllib.parse import urlsplit

    import httpx2
    from fastmcp import Client
    from fastmcp.client.auth import ClientCredentialsOAuthProvider
    from fastmcp.client.transports.http import StreamableHttpTransport

    def restricted(**kwargs):
        kwargs.update(follow_redirects=False, trust_env=False)
        kwargs.setdefault("timeout", 20)
        return httpx2.AsyncClient(**kwargs)

    headers = {}
    auth = None
    if credential is not None and credential.exists():
        if credential.is_symlink() or credential.stat().st_mode & 0o077:
            raise ValueError("Mount regular credential files with mode 0600 or 0400")
        conf = json.loads(read_bytes(credential, 65536, private=True))
        if conf["url"] != url or urlsplit(url).scheme != "https":
            raise ValueError("Credential endpoint mismatch")
        if conf["kind"] == "bearer":
            auth = conf["token"]
            if not auth or auth == "oauth":
                raise ValueError("Invalid token")
        elif conf["kind"] == "api_key":
            headers["X-API-Key"] = conf["key"]
        elif conf["kind"] == "oauth_client_credentials":
            if urlsplit(conf["issuer"]).scheme != "https":
                raise ValueError("An HTTPS issuer must be pinned")
            auth = ClientCredentialsOAuthProvider(
                client_id=conf["client_id"],
                client_secret=conf["client_secret"],
                scopes=conf.get("scopes"),
                issuer=conf["issuer"],
            )
        else:
            raise ValueError("Unsupported upstream authentication")
    return Client(
        StreamableHttpTransport(
            url, headers=headers, auth=auth, httpx_client_factory=restricted
        ),
        timeout=18,
        init_timeout=6,
    )
