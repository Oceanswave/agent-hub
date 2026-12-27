# Connect trusted local clients

The stdio service runs as the local user. Treat every attached agent as a reader of the entire enabled local library, including any cloud model behind that agent. A client label influences search ranking. It never authenticates a caller. For separate trust domains, use separate operating-system users or reviewed HTTP profiles.

## Registration

From the checkout, run `uv sync --locked --python 3.12`. The commands below assume `.venv/bin` is on your path. Use `agent-hub connect` to print the absolute installed command and arguments. Keep the environment at that path. A missing explicit settings file is an error.

| Client | Generate the entry | Where it goes |
| --- | --- | --- |
| Codex | `agent-hub connect --format toml --client Codex` | Merge the named table into `~/.codex/config.toml`. |
| Claude Code | `agent-hub connect --client "Claude Code"` | Register the command and arguments with Claude’s MCP settings or CLI. |
| Claude Desktop | `agent-hub connect --client "Claude Desktop"` | Merge the entry into the desktop MCP configuration. Restart the desktop app. |
| Antigravity | `agent-hub connect --client Antigravity` | Merge the entry into the client’s active MCP settings. |
| Grok Bot | `agent-hub connect --client "Grok Bot"` | Use a **local computer** command connection when available. Use the printed command and each argument separately. A cloud command cannot see your laptop. |
| Cursor or Gemini CLI | `agent-hub connect --client Cursor` or `agent-hub connect --client "Gemini CLI"` | Merge just the `agent-hub` entry under `mcpServers`. |
| VS Code | `agent-hub connect --client "VS Code" --format vscode` | Merge under `servers`. |
| OpenCode | `agent-hub connect --client OpenCode --format opencode` | Merge under `mcp`. |

Agent Hub does not rewrite or uninstall any existing server. If another server already uses the name `agent-hub`, review the existing entry before making a change. Avoid registering both the anonymous and local interfaces under the same name. To disconnect, remove only the entry you added.

For the HTTP catalog alone, open the dashboard and select **Connect an agent**. Use the Streamable HTTP endpoint shown. Native clients vary by release, so check the active configuration path in the client. The [Grok Bot MCP overview](https://docs.grok.com/grok-bot/mcp) describes its cloud transport and authentication constraints.

For [private calls](private-calls.md), give each agent its own exact client label and use the same trusted state directory. Open new connections after upgrading. Two clients can use `listen` and `call` directly. On a Mac, add `--mac-direct` to `connect` or the generated `serve` arguments to offer reviewed delivery when no owner is listening. Run `agent-hub prepare-mac` once for the optional desktop helper. Older registrations keep their original behavior for `request`. The legacy `--mac-review` option and `--mac-direct` are mutually exclusive.

## Source selection

`agent-hub init` creates `~/.config/agent-hub/settings.toml` only when absent. A configuration file is optional. Pass `--config PATH` **before** the subcommand for a separate view. The environment also accepts `AGENT_HUB_CONFIG` and `AGENT_HUB_HOME` for the settings file and state directory. Use a different private state directory for different views. Relative paths are resolved beside the settings file. Restart connected clients after changing Agent Hub settings. Changes inside an already configured agent source are automatic.

```toml
[hub]
builtin = true
projects = ["~/work/trusted-project"]
exclude_clients = ["Goose"]
exclude_names = ["internal-only"]
poll_seconds = 2
rescan_seconds = 24
watch = true
# gateway = "https://gateway.example.org"

[skills]
Team = ["~/trusted-library/skills"]

[[connectors]]
client = "Other client"
path = "~/.config/other/mcp.json"
key = "mcpServers"

[imports]
"Cloud catalog" = "~/.local/state/agent-hub/imports/cloud.json"

[prefer]
release-notes = "Codex"
```

Do not use a project directory as the state directory. With `builtin = false` the user-level adapters are off. Configured source directories, imports and explicit projects still work. [The complete source table](../agenthub/sources.py) also covers shared Agent Skills folders, Codex system skills, active plugin directories, Copilot, Windsurf and Grok CLI. File adapters are tested with synthetic fixtures. A detected client is not a guarantee of compatibility with every native version.

The default reader looks for immediate subfolders containing `SKILL.md`. It indexes supporting files recursively. A top-level link can resolve inside another explicitly trusted skill root. Hidden files, hard-linked files, links within packages, private filenames, unsupported extensions and files over 1 MiB are omitted. Files with credential-like content are withheld. Restricted packages are displayed as native references. Filter rules are conservative and can produce false positives. Only scan directories that are already safe to share among your trusted agents.

## Discovery and refresh

Selected tool names in [Codex](https://github.com/openai/codex/blob/main/codex-rs/core/config.schema.json) (`enabled_tools`, `disabled_tools`), [Antigravity](https://antigravity.google/docs/mcp/) (`enabledTools`, `disabledTools`) and [Gemini CLI](https://github.com/google-gemini/gemini-cli/blob/main/docs/reference/configuration.md) (`includeTools`, `excludeTools`) are searchable. A denial wins within the same client registration, including when an older export still lists the method. A configured name establishes neither availability nor permission. Another app can have its own independent route to the same method.

- The first search reconciles the catalog. One process holds the observer lock and other clients read the same atomic generations. A surviving client can become the observer when the leader closes.
- Directory notifications are coalesced. Reconciliation catches replacement files, some editor saves, new plugin installations, missed events and filesystems that lack notifications. The intervals above are targets. Large directories and host load affect latency.
- A malformed source leaves the last complete generation of the same view searchable with a notice. Changing which folders, clients, account or names are included invalidates that fallback. Missing explicit settings files and malformed source selections stop discovery. `agent-hub status` shows the last check. Fix the source and run `agent-hub scan` for an immediate retry. A file that no longer matches its stored hash cannot be opened from a stale result.
- Identical packages collapse into one result. A differing package of the same name retains its own ID. Use `open_item` to see `other_versions`, or supply `source` when searching. Exclusions are discovery settings. They do not revoke independent access in the native app.
- The private cache stores local paths, descriptions, file digests, connector labels, method names, registration fingerprints and explicitly reviewed schemas. It does not cache private skill bodies or client arguments. Protect the state directory with mode `0700`. Each private file must be owned by the current user and have mode `0600` or tighter.

## Cloud-only catalogs

A connector may be visible only inside the owner’s application. Agent Hub does not inspect session cookies or use private authentication APIs. The Grok Bot adapter reads supported local catalog entries and rejects ambiguous account scopes and invalidated entries. Cloud changes become available when the client refreshes its local cache or an approved export lands on this machine.

Use the [name-only format](../examples/export.json) for an approved export. Configure `[imports]` as above. Save a complete replacement as a private JSON file, then run the following.

```sh
agent-hub import "Cloud catalog" /path/to/reviewed-export.json
```

The importer accepts version 1, a list of connector objects, unique names, optional method-name arrays and simple statuses. Supported states are `connected`, `configured`, `disabled`, `offline`, `requires sign-in` and `unverified`. Extra fields, URLs and malformed method entries are rejected. A client can also replace the configured file atomically itself. Export private workflow folders under a trusted skill root separately. Do not place exports in the HTTP data directory.

## Call a local read-only route

New connectors are visible for handoff without executing them. To make a credential-free HTTPS method callable **only through local stdio**, an operator can bind it once to the originating registration. A client configuration with headers, environment overrides, executable commands, client-side authorization or extra options is not eligible. Never approve a provider whose public address embeds a secret or whose access depends on ambient network privileges.

```sh
agent-hub route plan --client Codex --server handbook --url https://docs.example.org/mcp --tool search
agent-hub route approve --approve REVIEW_DIGEST
agent-hub route list
agent-hub route revoke --client Codex --server handbook
```

Substitute your own trusted endpoint and review the returned schema, description and approval digest. The plan contacts the exact registered endpoint to list tools. Only the approve command activates the selection. The next search exposes a `local:` ID. Pass the full ID to `call_tool`. This route never enters the HTTP catalog or Code Mode. Each call rereads the source, checks the grant and verifies the pinned method. A changed or disabled definition pauses calls. Restoring the identical definition can restore eligibility, so revoke the grant to permanently remove access. Native accounts and writes remain in the original client.
