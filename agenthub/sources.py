"""Explicit source adapters. Configuration is data, never a command to execute."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .storage import config, digest, private_json, safe_string, valid_name

# Client, skill directories, MCP config, config field. Project roots are opt-in.
ADAPTERS = {
    "Shared": ([".agents/skills", ".config/agents/skills"], "", ""),
    "Codex": (
        [".codex/skills", ".codex/skills/.system"],
        ".codex/config.toml",
        "mcp_servers",
    ),
    "Claude Code": ([".claude/skills"], ".claude.json", "mcpServers"),
    "Claude Desktop": (
        [],
        "Library/Application Support/Claude/claude_desktop_config.json",
        "mcpServers",
    ),
    "Antigravity": (
        [
            ".gemini/config/skills",
            ".gemini/antigravity/global_skills",
            ".gemini/antigravity-ide/skills",
            ".gemini/antigravity-cli/skills",
        ],
        ".gemini/config/mcp_config.json",
        "mcpServers",
    ),
    "Gemini CLI": ([".gemini/skills"], ".gemini/settings.json", "mcpServers"),
    "Grok CLI": ([".grok/skills"], ".grok/config.toml", "mcp_servers"),
    "Grok Bot": ([".grokbot/skills"], "", ""),
    "Cursor": ([".cursor/skills"], ".cursor/mcp.json", "mcpServers"),
    "Copilot": ([".copilot/skills"], ".copilot/mcp-config.json", "mcpServers"),
    "OpenCode": ([".config/opencode/skills"], ".config/opencode/opencode.json", "mcp"),
    "VS Code": ([], "Library/Application Support/Code/User/mcp.json", "servers"),
    "Windsurf": (
        [".codeium/windsurf/skills"],
        ".codeium/windsurf/mcp_config.json",
        "mcpServers",
    ),
    "Goose": ([".config/goose/skills"], "", ""),
}
PROJECTS = {
    "Shared": (".agents/skills", "", ""),
    "Claude Code": (".claude/skills", ".mcp.json", "mcpServers"),
    "Antigravity": (".agent/skills", ".gemini/mcp_config.json", "mcpServers"),
    "Gemini CLI": (".gemini/skills", ".gemini/settings.json", "mcpServers"),
    "Codex": (".codex/skills", ".codex/config.toml", "mcp_servers"),
    "Grok CLI": (".grok/skills", ".grok/config.toml", "mcp_servers"),
    "Cursor": (".cursor/skills", ".cursor/mcp.json", "mcpServers"),
    "VS Code": (".github/skills", ".vscode/mcp.json", "servers"),
    "OpenCode": (".opencode/skills", "opencode.json", "mcp"),
    "Windsurf": (".windsurf/skills", "", ""),
}
EXCLUDED = {"agent-hub", "user-agent-hub", "agenthub", "agent-hub-mcp"}
SELECTORS = {
    "Antigravity": ("enabledTools", "disabledTools"),
    "Codex": ("enabled_tools", "disabled_tools"),
    "Gemini CLI": ("includeTools", "excludeTools"),
}
NATIVE_ONLY = {"structural-biology", "chemistry", "genomics"}
STATES = {
    "connected",
    "disabled",
    "offline",
    "requires sign-in",
    "configured",
    "unverified",
}


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower().replace("+", "-plus-")).strip("-")


def label_ok(name):
    return (
        safe_string(name, 95)
        and bool(re.fullmatch(r"[\w .+@:-]+", name))
        and bool(slug(name))
    )


def url_ok(url):
    p = urlsplit(url)
    local = p.hostname in {"127.0.0.1", "::1", "localhost"}
    return bool(
        p.hostname
        and (p.scheme == "https" or (p.scheme == "http" and local))
        and p.username is None
        and not p.query
        and not p.fragment
        and (not p.path or p.path == "/")
    )


def string_list(value, name):
    if not isinstance(value, list) or any(
        not isinstance(v, str) or not v.strip() or not v.isprintable() for v in value
    ):
        raise ValueError(f"Expected an array of strings for {name}")
    return value


def interval(raw, lower, upper):
    if type(raw) not in (float, int) or not math.isfinite(raw):
        raise ValueError("Expected a finite scan interval")
    return max(lower, min(upper, float(raw)))


@dataclass
class Settings:
    home: Path
    state: Path
    builtin: bool = True
    projects: list[Path] = field(default_factory=list)
    roots: dict[str, list[Path]] = field(default_factory=dict)
    configs: list[tuple[str, Path, str]] = field(default_factory=list)
    hidden: set[str] = field(default_factory=set)
    ignore: set[str] = field(default_factory=set)
    prefer: dict[str, str] = field(default_factory=dict)
    gateway: str = ""
    delay: float = 2.0
    fallback: float = 24
    watch: bool = True
    imports: dict[str, Path] = field(default_factory=dict)
    account: str = ""

    def view(self):
        """Bind cached metadata to the local selection that authorized its use."""
        return digest(
            {
                "home": str(self.home),
                "builtin": self.builtin,
                "projects": sorted(map(str, self.projects)),
                "roots": {
                    n: sorted(map(str, paths)) for n, paths in self.roots.items()
                },
                "configs": [(n, str(p), k) for n, p, k in self.configs],
                "imports": {n: str(p) for n, p in self.imports.items()},
                "hidden": sorted(self.hidden),
                "excluded": sorted(self.ignore),
                "account": self.account,
            }
        )

    @classmethod
    def load(cls, path=None, *, home=None):
        home = (home or Path.home()).resolve()
        explicit = path is not None or "AGENT_HUB_CONFIG" in os.environ
        path = Path(
            path
            or os.getenv("AGENT_HUB_CONFIG", home / ".config/agent-hub/settings.toml")
        ).expanduser()
        if explicit and not path.is_file():
            raise ValueError("Explicit settings file missing")
        if path.is_symlink():
            raise ValueError("The settings file must be local")
        if path.exists() and (
            path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o022
            or path.stat().st_nlink != 1
        ):
            raise ValueError("Do not allow other users to change discovery settings")
        conf = config(path) if path.exists() else {}
        if not isinstance(conf, dict) or any(
            not isinstance(conf.get(key, {}), dict)
            for key in ("hub", "skills", "imports", "prefer")
        ):
            raise ValueError("Expected settings tables")
        if set(conf) - {"hub", "skills", "connectors", "imports", "prefer"}:
            raise ValueError("Unknown settings section")

        def resolve(x):
            if not isinstance(x, str) or not x.strip() or not x.isprintable():
                raise ValueError("Expected a nonempty source path")
            p = Path(x).expanduser()
            return Path(os.path.abspath(p if p.is_absolute() else path.parent / p))

        h = conf.get("hub", {})
        if set(h) - {
            "state",
            "builtin",
            "projects",
            "exclude_clients",
            "exclude_names",
            "gateway",
            "poll_seconds",
            "rescan_seconds",
            "watch",
            "grok_account_hash",
        }:
            raise ValueError("Unknown hub setting")
        base = resolve(
            os.getenv(
                "AGENT_HUB_HOME", h.get("state", str(home / ".local/state/agent-hub"))
            )
        )
        if (
            base in {home, Path("/")}
            or path.exists()
            and base == path.parent.absolute()
        ):
            raise ValueError("Use a separate state directory")
        s = cls(home, base)
        for key in ("builtin", "watch"):
            if key in h and not isinstance(h[key], bool):
                raise TypeError("Expected a boolean setting")
            setattr(s, key, h.get(key, True))
        s.projects = [
            resolve(p) for p in string_list(h.get("projects", []), "projects")
        ]
        s.roots = {
            n: [resolve(v) for v in string_list(values, "skills")]
            for n, values in conf.get("skills", {}).items()
        }
        if base in s.projects or any(base in values for values in s.roots.values()):
            raise ValueError("Private state cannot be a project or skill root")
        connectors = conf.get("connectors", [])
        if not isinstance(connectors, list) or any(
            not isinstance(c, dict)
            or not {"client", "path"} <= c.keys() <= {"client", "path", "key"}
            or not valid_name(c.get("key", "mcpServers"))
            for c in connectors
        ):
            raise ValueError("Invalid connector layout")
        s.configs = [
            (c["client"], resolve(c["path"]), c.get("key", "mcpServers"))
            for c in connectors
        ]
        s.imports = {n: resolve(v) for n, v in conf.get("imports", {}).items()}
        if len(set(s.imports.values())) != len(s.imports) or any(
            p == path.absolute()
            or p.parent == base
            or p in {entry[1] for entry in s.configs}
            for p in s.imports.values()
        ):
            raise ValueError("Use dedicated import files outside the state root")
        if not all(
            slug(k) and safe_string(v, 160) for k, v in conf.get("prefer", {}).items()
        ):
            raise ValueError("Invalid preferred source")
        s.prefer = {slug(k): v for k, v in conf.get("prefer", {}).items()}
        s.hidden = set(string_list(h.get("exclude_clients", []), "exclude_clients"))
        s.ignore = {
            slug(n) for n in string_list(h.get("exclude_names", []), "exclude_names")
        }
        s.delay = interval(h.get("poll_seconds", 2), 0.25, 60)
        s.fallback = interval(h.get("rescan_seconds", 24), s.delay, 300)
        s.account = h.get("grok_account_hash", "")
        if (
            not isinstance(s.account, str)
            or s.account
            and not re.fullmatch(r"[a-f0-9]{64}", s.account)
        ):
            raise ValueError("Invalid local account selection")
        if not isinstance(h.get("gateway", ""), str):
            raise ValueError("Expected a gateway origin")
        s.gateway = h.get("gateway", "").rstrip("/")
        if s.gateway and not url_ok(s.gateway):
            raise ValueError(
                "The gateway must be an HTTPS origin or an HTTP loopback origin"
            )
        if not all(
            label_ok(k) for k in [*s.roots, *s.imports, *(c[0] for c in s.configs)]
        ):
            raise ValueError("Use simple source labels")
        return s


@dataclass
class Plan:
    roots: list[tuple[str, Path, bool]] = field(default_factory=list)
    connectors: list[dict] = field(default_factory=list)
    files: set[Path] = field(default_factory=set)
    issues: list[str] = field(default_factory=list)
    signatures: dict = field(default_factory=dict)
    candidates: dict = field(default_factory=dict, repr=False)
    routed: list[dict] = field(default_factory=list)
    excluded: set = field(default_factory=set)
    selectors: dict = field(default_factory=dict, repr=False)

    def filtered(self, client, name, methods):
        """Do not resurrect excluded names from a local cache or a second source."""
        allowed, denied = self.selectors.get((client, slug(name)), (None, set()))
        return sorted(
            n for n in set(methods) - denied if allowed is None or n in allowed
        )

    def selection(self, client, name, value, enabled):
        keys = SELECTORS.get(client.partition(" · ")[0])
        if not keys:
            return []
        include, exclude = keys
        if enabled and not {include, exclude}.intersection(value):
            return []
        allowed, denied = self.selectors.get((client, slug(name)), (None, set()))
        if not enabled:
            allowed = set()
        else:
            for key in keys:
                if key in value and not all(
                    valid_name(n) for n in string_list(value[key], key)
                ):
                    raise ValueError("Invalid tool selection")
            if include in value:
                chosen = set(value[include])
                allowed = chosen if allowed is None else allowed & chosen
            denied = denied.union(value.get(exclude, []))
        self.selectors[client, slug(name)] = allowed, denied
        return sorted(allowed - denied) if allowed else []

    def load(self, path):
        self.files.add(path)
        if not path.exists():
            return {}
        obj = config(path)
        if not isinstance(obj, dict):
            raise TypeError("Expected a configuration object")
        return obj

    def add(
        self,
        client,
        name,
        status="configured",
        methods=(),
        *,
        origin="settings",
        transport="native",
    ):
        if not label_ok(name) or slug(name) in self.excluded | EXCLUDED:
            return
        if status not in STATES:
            raise ValueError("Unexpected connector state")
        if status == "disabled":
            methods = []
        if not all(valid_name(n) for n in methods):
            raise ValueError("Unsafe method name")
        self.connectors.append(
            dict(
                client=client,
                name=name,
                status=status,
                origin=origin,
                transport=transport,
                methods=sorted(set(methods)),
            )
        )

    def register(self, client, path, key, *, raw=False, provider="settings"):
        conf = self.load(path)
        entries = conf.get(key, conf if raw else {})
        if not isinstance(entries, dict):
            raise TypeError("Expected server definitions")
        for name, value in entries.items():
            if not isinstance(value, dict):
                continue
            if not label_ok(name):
                self.issues.append(
                    client + " · unsupported or sensitive connector name"
                )
                continue
            enabled = value.get("enabled", True) is True and not value.get(
                "disabled", False
            )
            transport = (
                "stdio"
                if "command" in value
                else "remote"
                if "url" in value or "httpUrl" in value
                else "native"
            )
            names = self.selection(client, name, value, enabled)
            # Paths, secret material, URLs, headers, environment and arguments never enter the catalog.
            self.add(
                client,
                name,
                "configured" if enabled else "disabled",
                names,
                origin=provider,
                transport=transport,
            )
            self.signatures[client, slug(name), str(path)] = digest(value)
            # Store a credential-free URL in memory only. Discovery never contacts it.
            if slug(name) in self.excluded | EXCLUDED:
                continue
            endpoint = value.get("url", value.get("httpUrl"))
            if (
                enabled
                and isinstance(endpoint, str)
                and endpoint.startswith("https://")
                and len({"url", "httpUrl"} & set(value)) == 1
                and set(value) <= {"url", "httpUrl", "type", "enabled", "disabled"}
                and value.get("type", "http") in ("http", "streamable-http", "remote")
            ):
                source = digest([client, name, str(path.resolve()), value])
                self.candidates.setdefault((client, name), []).append(
                    (source, endpoint)
                )
        return conf


def plugin_dirs(s, plan, codex):
    home = s.home
    if "Claude Code" not in s.hidden:
        root = home / ".claude"
        enabled = plan.load(root / "settings.json").get("enabledPlugins", {})
        plugins = plan.load(root / "plugins/installed_plugins.json").get("plugins", {})
        for key, rows in plugins.items():
            if not enabled.get(key):
                continue
            for item in rows:
                if item.get("scope") != "user":
                    continue
                path = Path(item["installPath"]).resolve()
                if (
                    path.is_relative_to((root / "plugins").resolve())
                    and path.is_dir()
                    and label_ok(key)
                ):
                    yield "Claude Code", key.split("@")[0], path, ".mcp.json", False
    if "Antigravity" not in s.hidden:
        base = home / ".gemini/config"
        plugins = plan.load(base / "config.json").get("plugins", {})
        for directory in sorted((base / "plugins").glob("*")):
            if (
                directory.is_symlink()
                or not directory.is_dir()
                or not label_ok(directory.name)
            ):
                continue
            spec = plugins.get(directory.name, {})
            if directory.name in plugins and spec.get("enabled") is not False:
                yield (
                    "Antigravity",
                    directory.name,
                    directory,
                    "mcp_config.json",
                    directory.name in NATIVE_ONLY,
                )
    if "Codex" not in s.hidden:
        for k, v in codex.get("plugins", {}).items():
            name, _, vendor = k.partition("@")
            if not all(
                valid_name(t) and not t.startswith(".") for t in (name, vendor)
            ) or not v.get("enabled"):
                continue
            base = home / ".codex/plugins/cache" / vendor / name
            if (
                base.exists()
                and not base.is_symlink()
                and base.resolve().is_relative_to(home / ".codex/plugins")
            ):
                dirs = sorted(
                    (d for d in base.iterdir() if d.is_dir() and not d.is_symlink()),
                    key=lambda d: d.stat().st_mtime_ns,
                    reverse=True,
                )
                if dirs:
                    yield "Codex", name, dirs[0], ".mcp.json", False
    if "Claude Desktop" not in s.hidden:
        desktop = home / "Library/Application Support/Claude"
        for p in sorted((desktop / "plugin-list").glob("*/*/plugins.json")):
            for entry in plan.load(p).get("plugins", []):
                if entry.get("enabled"):
                    path = Path(entry["installPath"]).resolve()
                    if (
                        path.is_relative_to(desktop)
                        and path.is_dir()
                        and label_ok(path.name)
                    ):
                        yield "Claude Desktop", path.name, path, ".mcp.json", False
        for p in sorted((desktop / "Claude Extensions Settings").glob("*.json")):
            enabled = plan.load(p).get("isEnabled") is True
            manifest = desktop / "Claude Extensions" / p.stem / "manifest.json"
            meta = plan.load(manifest) if enabled else {}
            name = meta.get("name", p.stem)
            tools = [
                t["name"]
                for t in meta.get("tools", [])
                if isinstance(t, dict) and valid_name(t.get("name"))
            ]
            plan.add(
                "Claude Desktop",
                name,
                "configured" if enabled else "disabled",
                tools,
                origin="manifest",
            )


def computer_catalog(folder, plan, *, account_hash=""):
    """Read local method names only. Skip ambiguous, invalidated and unscoped caches."""
    now = {}
    invalidated = 0
    if folder.is_symlink():
        return
    for p in sorted(folder.glob("*.json")):
        plan.files.add(p)
        try:
            entry = config(p)
            if not isinstance(entry, dict):
                raise ValueError("Invalid catalog entry")
            if "invalidatedAtMs" in entry:
                invalidated = max(invalidated, int(entry["invalidatedAtMs"]))
            elif entry.get("accountScope") and isinstance(entry.get("tools"), list):
                entry["listStartedAtMs"] = int(entry.get("listStartedAtMs", 0))
                now[p] = entry
        except (OSError, ValueError, TypeError):
            plan.issues.append("Grok Bot · unreadable local catalog")
    active = [d for d in now.values() if d["listStartedAtMs"] > invalidated]
    scopes = {digest(d["accountScope"]) for d in active}
    if len(scopes) > 1 and not account_hash:
        plan.issues.append("Grok Bot · multiple accounts, select a local scope first")
        return
    latest = {}
    for row in active:
        if account_hash and digest(row["accountScope"]) != account_hash:
            continue
        name = row.get("serverIdentifier", "")
        if not label_ok(name) or re.fullmatch(r"[0-9a-f-]{24,}", name, re.I):
            continue
        prior = latest.get(name)
        if not prior or row["listStartedAtMs"] > prior[0]:
            latest[name] = (row["listStartedAtMs"], row)
        elif row["listStartedAtMs"] == prior[0] and row != prior[1]:
            latest[name] = (prior[0], None)
    for name, (_, row) in sorted(latest.items()):
        if row is None:
            plan.issues.append("Grok Bot · conflicting local catalog entries")
            continue
        tools = [
            t["name"]
            for t in row["tools"]
            if isinstance(t, dict) and valid_name(t.get("name"))
        ]
        plan.add(
            "Grok Bot",
            name.removeprefix("user-"),
            "unverified",
            tools,
            origin="local cache",
        )


def exported(plan, client, file):
    """A complete name-only snapshot from an app. Ignore no fields silently."""
    plan.files.add(file)
    if not file.exists():
        return
    data = private_json(file)
    if (
        not isinstance(data, dict)
        or data.keys() != {"version", "connectors"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["connectors"], list)
    ):
        raise ValueError("Invalid export")
    seen = set()
    for c in data["connectors"]:
        if (
            not isinstance(c, dict)
            or set(c) - {"name", "status", "methods"}
            or not label_ok(c.get("name"))
            or not isinstance(c.get("methods", []), list)
            or not all(valid_name(n) for n in c.get("methods", []))
            or len(c.get("methods", [])) != len(set(c.get("methods", [])))
            or slug(c["name"]) in seen
        ):
            raise ValueError("Invalid or duplicate connector entry")
        seen.add(slug(c["name"]))
        plan.add(
            client,
            c["name"],
            c.get("status", "unverified"),
            c.get("methods", []),
            origin="app export",
        )


def discover(s: Settings):
    plan = Plan(excluded=s.ignore)
    if s.builtin:
        codex = {}
        for client, (dirs, filename, key) in ADAPTERS.items():
            if client in s.hidden:
                continue
            plan.roots.extend((client, s.home / p, False) for p in dirs)
            if filename:
                path = s.home / filename
                if client in {"VS Code", "Claude Desktop"} and not path.exists():
                    app = (
                        "Code/User/mcp.json"
                        if client == "VS Code"
                        else "Claude/claude_desktop_config.json"
                    )
                    path = s.home / ".config" / app
                data = plan.register(client, path, key)
                if client == "Codex":
                    codex = data
        if "OpenCode" not in s.hidden:
            plan.register("OpenCode", s.home / ".config/opencode/opencode.jsonc", "mcp")
        if "Grok Bot" not in s.hidden:
            computer_catalog(
                s.home / ".grokbot/desktop-mcp-tool-catalog",
                plan,
                account_hash=s.account,
            )
        for client, name, root, config_name, restricted in plugin_dirs(s, plan, codex):
            plan.roots.append((client + " · " + name, root / "skills", restricted))
            plan.register(
                client,
                root / config_name,
                "mcpServers",
                raw=config_name == ".mcp.json",
                provider="plugin",
            )
    for project in s.projects:
        if (
            project.is_symlink()
            or not project.is_dir()
            or project == s.home
            or project == Path("/")
            or not safe_string(project.name)
        ):
            continue
        for client, (folder, filename, key) in PROJECTS.items():
            if client not in s.hidden:
                label = client + " · " + project.name
                if (project / folder).exists() and (
                    project / folder
                ).resolve().is_relative_to(project.resolve()):
                    plan.roots.append((label, project / folder, False))
                if (
                    filename
                    and (project / filename).is_file()
                    and (project / filename).resolve().is_relative_to(project.resolve())
                ):
                    plan.register(label, project / filename, key, provider="project")
    for client, folders in s.roots.items():
        if client not in s.hidden:
            plan.roots.extend((client, path, False) for path in folders)
    for client, path, key in s.configs:
        if client not in s.hidden:
            plan.register(client, path, key)
    for client, path in s.imports.items():
        if client not in s.hidden:
            exported(plan, client, path)
    for server in plan.connectors:
        server["methods"] = plan.filtered(
            server["client"], server["name"], server["methods"]
        )
    if (s.state / "routes.json").is_file():
        from .routes import index_routes

        index_routes(s, plan)
    return plan
