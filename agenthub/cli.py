"""CLI for the private stdio service and the separate release builder."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from pathlib import Path

from .live import LiveIndex
from .sources import Plan, Settings, exported, label_ok
from .storage import ensure_private, private_json, write_json


def parser():
    p = argparse.ArgumentParser(
        prog="agent-hub",
        description="Search local skills and MCP registrations. Share only reviewed snapshots.",
    )
    p.add_argument(
        "--config",
        type=Path,
        help="Local settings TOML. Defaults to ~/.config/agent-hub/settings.toml",
    )
    p.add_argument("--version", action="version", version="%(prog)s 0.3.0")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "init", help="Create local settings without replacing an existing file"
    )
    commands.add_parser("scan", help="Reconcile the private index once")
    commands.add_parser("watch", help="Watch in the foreground (also built into serve)")
    commands.add_parser(
        "status", help="Show the last completed scan, without scanning again"
    )
    commands.add_parser(
        "doctor", help="Check local permissions, duplicates and native-only entries"
    )
    for name in ("serve", "connect", "search", "open"):
        c = commands.add_parser(
            name,
            help={
                "serve": "Start a private MCP server on stdio",
                "connect": "Print a registration for an MCP client",
                "search": "Find matching items on this computer",
                "open": "Inspect a listed id",
            }[name],
        )
        c.add_argument(
            "--client",
            default="Local",
            help="Client label such as Codex or Claude Code",
        )
        if name in {"connect", "serve"}:
            delivery = c.add_mutually_exclusive_group()
            delivery.add_argument(
                "--mac-review",
                action="store_true",
                help="Enable interactive owner review on a trusted Mac",
            )
            delivery.add_argument(
                "--mac-direct",
                action="store_true",
                help="Permit one reviewed pickup in the named Mac client without manual forwarding",
            )
        if name == "connect":
            c.add_argument(
                "--format",
                choices=("json", "toml", "vscode", "opencode"),
                default="json",
            )
        if name == "search":
            c.add_argument("query", nargs="?", default="")
            c.add_argument("--kind", default="all")
            c.add_argument("--limit", type=int, default=6)
            c.add_argument("--source", default="")
        if name == "open":
            c.add_argument("id")
            c.add_argument("--path", default="SKILL.md")
        if name in ("search", "open"):
            c.add_argument("--offset", type=int, default=0)
    commands.add_parser(
        "prepare-mac",
        help="Build the optional desktop delivery helper locally without opening an app",
    )
    c = commands.add_parser(
        "import", help="Validate and replace a configured private connector export"
    )
    c.add_argument("client")
    c.add_argument("snapshot", type=Path)
    commands.add_parser(
        "gateway", help="Run the HTTP gateway with HUB_DATA, HUB_BIND and HUB_DOMAIN"
    )
    c = commands.add_parser(
        "profile", help="Provision a separate keyed profile for the HTTP gateway"
    )
    c.add_argument("directory", type=Path)
    c.add_argument("--key-file", required=True, type=Path)
    c.add_argument(
        "--mode",
        default="discover",
        choices=("discover", "direct", "code", "single", "combined"),
    )
    for name, desc in {
        "plan": "Stage a candidate and inspect the change list",
        "review": "Read the exact contents staged for approval",
        "publish": "Activate a reviewed revision",
        "history": "List released revisions",
        "rollback": "Restore a released revision",
    }.items():
        c = commands.add_parser(name, help=desc)
        c.add_argument(
            "--data",
            type=Path,
            default=Path("data"),
            help="Only serve this dedicated release directory",
        )
        c.add_argument(
            "--private",
            action="store_true",
            help="Use an initialized private profile directory",
        )
        if name in ("plan", "publish"):
            c.add_argument("--registry", type=Path, default=Path("registry.toml"))
        if name == "plan":
            c.add_argument(
                "--refresh",
                action="store_true",
                help="Connect to the registry's explicitly listed HTTPS providers to pin definitions",
            )
        if name in ("publish", "rollback"):
            c.add_argument("--approve", required=True, metavar="REVISION")
    c = commands.add_parser("route", help="Review a local credential-free HTTPS route")
    c.add_argument("action", choices=("plan", "approve", "list", "revoke"))
    c.add_argument("--client")
    c.add_argument("--server")
    c.add_argument("--url")
    c.add_argument("--tool", action="append", default=[])
    c.add_argument("--approve")
    commands.add_parser("changes", help="Show the private last-generation delta by ID")
    c = commands.add_parser(
        "context",
        help="Measure serialized MCP listing sizes against a published snapshot",
    )
    c.add_argument("--data", type=Path, default=Path("data"))
    return p


def summarize(live, doctor=False):
    report = live.read()
    health = live.health()
    result = {
        "generation": report.get("generation", 0),
        "updated": report.get("created"),
        "checked": health.get("checked"),
        "ok": bool(health.get("ok") and report),
        "counts": report.get("counts", {}),
        "methods": report.get("method_count", 0),
        "changes": {k: len(v) for k, v in report.get("changes", {}).items()},
        "issues": report.get("issues", []),
    }
    if not result["ok"]:
        result["status"] = (
            "Check discovery settings and source files"
            if health
            else "Run scan to build the index"
        )
    if doctor:
        cards = report.get("cards", [])
        result.update(
            native_only=sum(bool(r["native"]) for r in cards),
            omitted_files=sum(
                int(r.get("omitted", 0)) for r in report.get("cache", {}).values()
            ),
            conflicting_names=sorted(
                {r["name"] for r in cards if r.get("alternatives")}
            ),
            connectors_by_state=dict(
                Counter(r["status"] for r in cards if r["kind"] == "connector")
            ),
            gateway_configured=bool(live.settings.gateway),
            watch_enabled=live.settings.watch,
            anonymous_publication=False,
        )
    return result


def registration(args):
    command = str(Path(sys.executable).parent / "agent-hub")
    if not label_ok(args.client):
        raise ValueError("Invalid client name")
    options = []
    if args.config:
        options.extend(["--config", str(args.config.expanduser().absolute())])
    options.extend(["serve", "--client", args.client])
    if args.mac_review:
        options.append("--mac-review")
    if args.mac_direct:
        options.append("--mac-direct")
    entry = {"command": command, "args": options}
    if args.format == "toml":
        return (
            "[mcp_servers.agent-hub]\ncommand = "
            + json.dumps(command, ensure_ascii=False)
            + "\nargs = "
            + json.dumps(options, ensure_ascii=False)
        )
    if args.format == "vscode":
        return {"servers": {"agent-hub": {"type": "stdio", **entry}}}
    if args.format == "opencode":
        return {"mcp": {"agent-hub": {"type": "local", "command": [command, *options]}}}
    return {"mcpServers": {"agent-hub": entry}}


async def query(settings, args):
    from .local import Library

    lib = Library(settings, args.client)
    await lib.update()
    if args.command == "open":
        return await lib.open(args.id, args.path, args.offset)
    return lib.matches(args.query, args.kind, args.limit, args.offset, args.source)


def run(args):
    mode = args.command
    if mode == "gateway":
        from .gateway import run_gateway

        return run_gateway()
    if mode == "init":
        path = (
            args.config
            or Path(os.getenv("AGENT_HUB_CONFIG", "~/.config/agent-hub/settings.toml"))
        ).expanduser()
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(
                '[hub]\nbuiltin = true\nwatch = true\nprojects = []\n# gateway = "http://127.0.0.1:8765"\n'
            )
        return {"created": True}
    if args.config is None and "AGENT_HUB_CONFIG" in os.environ:
        args.config = Path(os.environ["AGENT_HUB_CONFIG"])
    if args.config and not args.config.expanduser().is_file():
        raise ValueError("Explicit settings file missing")
    if mode == "connect":
        return registration(args)
    if mode == "profile":
        from .publish import create_profile

        return create_profile(args.directory, args.key_file, args.mode)
    config = Settings.load(args.config)
    if mode == "route":
        from .routes import operation

        return operation(
            config,
            args.action,
            client=args.client,
            server=args.server,
            url=args.url,
            tools=args.tool,
            approve=args.approve,
        )
    if mode == "context":
        from .inspect_catalog import context_budget

        return asyncio.run(context_budget(args.data))
    if mode == "changes":
        live = LiveIndex(config)
        live.refresh()
        data = live.read()
        return {
            "generation": data["generation"],
            "changes": data["changes"],
            "ok": live.health().get("ok", False),
        }
    if mode == "prepare-mac":
        from .native import DeliveryBlocked
        from .native_delivery import compile_sender

        try:
            compile_sender(config.state)
        except DeliveryBlocked as error:
            raise ValueError(str(error)) from None
        return {"prepared": True, "opened_apps": False}
    if mode in {"serve", "search", "open"}:
        if mode == "serve":
            from .local import create_server

            presenter = direct = None
            if args.mac_review:
                from .native_mac import present

                presenter = present
            elif args.mac_direct:
                from .native_delivery import dispatch

                direct = dispatch
            create_server(config, args.client, presenter=presenter, direct=direct).run(
                transport="stdio", show_banner=False
            )
            return None
        return asyncio.run(query(config, args))
    if mode in {"plan", "publish", "review", "rollback", "history"}:
        from .publish import Publisher

        operator = Publisher(config.state, args.data, private=args.private)
        if mode == "plan":
            return operator.plan(args.registry, args.refresh)
        if mode == "review":
            return operator.review()
        if mode == "publish":
            return operator.publish(args.registry, args.approve)
        if mode == "rollback":
            return operator.rollback(args.approve)
        return operator.history()
    live = LiveIndex(config)
    if mode == "import":
        path = config.imports.get(args.client)
        if not path or args.client in config.hidden or not args.snapshot.is_file():
            raise ValueError("Select a configured import and a private export")
        ensure_private(path.parent)
        data = private_json(args.snapshot)
        # Validate exactly the bytes we are going to promote.
        candidate = config.state / "import-candidate.json"
        from .storage import exclusive

        with exclusive(config.state / "import.lock"):
            try:
                write_json(candidate, data)
                exported(Plan(), args.client, candidate)
                write_json(path, data)
            finally:
                candidate.unlink(missing_ok=True)
    if mode != "status":
        live.refresh()
    if mode == "watch":
        asyncio.run(live.watch(asyncio.Event()))
        return None
    return summarize(live, mode == "doctor")


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        result = run(args)
        if result is not None:
            print(
                result
                if isinstance(result, str)
                else json.dumps(result, indent=2, ensure_ascii=False)
            )
            if isinstance(result, dict) and result.get("ok") is False:
                return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        # Do not echo untrusted client settings, URLs, command arguments or upstream errors.
        message = "Review the selected inputs, permissions and installed dependencies."
        if isinstance(exc, FileExistsError):
            message = "Destination already exists. Existing files were left intact."
        elif isinstance(exc, FileNotFoundError):
            message = "Required file or directory missing."
        elif type(exc) in {ValueError, RuntimeError} and exc.__traceback__:
            tb = exc.__traceback__
            while tb.tb_next:
                tb = tb.tb_next
            if tb.tb_frame.f_globals.get("__name__", "").startswith("agenthub."):
                message = str(exc)[:180]
        print(f"Agent Hub ({type(exc).__name__}) — {message}", file=sys.stderr)
        return 1
    return 0
