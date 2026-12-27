# Agent Hub

**One MCP connection per agent.** Search across your installed skills and servers, ask the app that owns a tool to run it and get the result back in the requesting session. The private connection advertises five tools. The shared discovery endpoint advertises four. Neither lists the entire catalog at startup.

[Quick start](#quick-start) · [Client setup](docs/clients.md) · [Operations](docs/operations.md) · [Security](SECURITY.md) · [Comparison of 79 projects](docs/comparison.md) · [Release notes](CHANGELOG.md) · [MIT](LICENSE)

| Where the information lives | What another agent can do |
| --- | --- |
| Local skill directories | Find and read a private skill, compare copies, and open supporting files through stdio. |
| A client’s MCP configuration | See a connector’s name, owner, enabled state and any available method names. Credentials, commands and environment values stay with the owner. |
| Another agent’s native connector | Call one method through `native_tool`. The owner reviews it with its existing permissions and returns an authorized result or a refusal. |
| Explicitly reviewed local HTTPS routes | Call selected, credential-free read-only methods from another trusted local client. Changing the original definition pauses access. |
| Published HTTP catalog | Search a reviewed snapshot, open a file, use a pinned provider, or compose reads with sandboxed JavaScript. Anyone who can reach the shared endpoint can read it. |

Changes are automatic on the local connection. **Publication is a separate review.** The HTTP container never mounts client settings, a home directory or the local index. A cloud-only app needs an approved local export or a supported connector interface. Native actions retain their original sign-in and approval flows.

## Quick start

For macOS or Linux, use Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/). The example uses two synthetic skills and does not inspect your installed agents.

```sh
git clone https://github.com/Oceanswave/agent-hub.git
cd agent-hub
uv sync --locked --python 3.12
.venv/bin/agent-hub --config examples/settings.toml search release
```

To use your own client installations, leave off the demo configuration. Run the following on a machine where the local user and the connected agents are trusted to read the same private skills.

```sh
.venv/bin/agent-hub doctor
.venv/bin/agent-hub connect --client Codex --format toml
.venv/bin/agent-hub connect --client "Claude Code"
.venv/bin/agent-hub connect --client Antigravity
.venv/bin/agent-hub connect --client "Grok Bot"
```

Merge each printed entry once into the appropriate client's settings. Use a local command connection for desktop clients. Keep the installation directory in place. Start fresh agent sessions after registering. See [supported layouts, per-client setup and private imports](docs/clients.md).

### Try it with two agents

1. Add a folder containing `SKILL.md` under `~/.codex/skills/`.
2. In another registered agent ask **“Search Agent Hub for my new skill, then open its instructions.”**
3. Edit the skill and repeat the search. The generation changes. Removing the folder retires the local result.
4. Run `agent-hub changes` to inspect the most recent additions, changes and removals. Use `agent-hub doctor` for conflicts and omissions.

### Ask another client to run a tool

In a trusted private session, ask **“Use Agent Hub to ask Claude Code for the version reported by its example connector. Keep the original approval prompts and bring the result back here.”** Substitute one of your actual connectors.

Search for the method, then pick one owner from `request_via`. Use `native_tool` to send a direct call. For example, an agent requesting a version from a connector named `example` can send

```json
{"action":"call","owner":"Claude Code","connector":"connector:example","method":"get_version","arguments":{},"wait_seconds":10}
```

An owner already waiting with `listen` receives one call from a named sender. On a trusted Mac, `--mac-direct` also lets the requester open an interactive owner after a local confirmation. The agents handle delivery and reply. You keep the normal sign-in and tool approvals. A fast reply comes back in the same call. While the state is `pending` or `claimed`, the requesting agent checks `result` over the same connection. See [setup, supported clients and an end-to-end example](docs/private-calls.md).

While a stdio connection is open, one elected process watches files and reconciles missed events. When all clients are closed, the next connection catches up. Run `agent-hub watch` in the foreground for continuous indexing without an attached agent. There is no scheduled job, network listener or remote query service in the local scanner.

## Run the shared demo

First review [the registry](examples/registry.toml). The commands below build a local plan and display the exact workflow text. There are no upstream services in this demo.

```sh
.venv/bin/agent-hub --config examples/settings.toml plan --registry examples/registry.toml
.venv/bin/agent-hub --config examples/settings.toml review
```

The supplied example has revision `6c1d0b39af44d759`. If your plan differs, inspect the change before approving it. The next commands activate that exact example and start the gateway and worker using Docker Compose.

```sh
.venv/bin/agent-hub --config examples/settings.toml publish --registry examples/registry.toml --approve 6c1d0b39af44d759
docker compose up -d --build --wait
.venv/bin/python tools/smoke.py
```

Open [the dashboard](http://127.0.0.1:8765/) or connect an HTTP MCP client to [the search endpoint](http://127.0.0.1:8765/discover/mcp). To include the shared catalog in a private local connection, set `gateway = "http://127.0.0.1:8765"` under `[hub]` in your local settings and restart the client. For a separate network device use the [Tailscale sidecar guide](docs/operations.md#tailnet-only-deployment).

### Pick an interface

| MCP path | Initial tools | Intended use |
| --- | --- | --- |
| `/discover/mcp` | `search`, `open_item`, `call_tool`, `execute` | Small startup context with skill and MCP search. No bulk resources. |
| `/direct/mcp` | Skill helpers and selected upstream tools | Clients that need conventional tools, skill resources and a prompt. |
| `/code/mcp` | `search`, `get_schema`, `execute` | Select and compose exact bindings progressively. |
| `/single/mcp` | `code` | One description with TypeScript signatures for the active catalog. |
| `/mcp` | Direct plus progressive Code Mode | Clients that want both interfaces. |

Use `.venv/bin/agent-hub context` to measure compact JSON listing sizes on your actual snapshot. A single tool with many embedded definitions can use more context than a few small tools.

### Code Mode

After selecting `search_skills` and `get_skill`, this `execute` request returns one name and a file count. The host controls which bindings are available.

```json
{
  "tools": ["search_skills", "get_skill"],
  "code": "const r = await codemode.search_skills({query:'release'}); const s = await codemode.get_skill({name:r.skills[0].name}); return {name:s.name, files:s.files.length};"
}
```

Each script gets a fresh Deno process with no file, network, environment, import or subprocess grants. The Compose worker has no network and receives only a private Unix socket. The host caps the program at eight calls, 25 seconds and a 32 KiB result. Provider calls transmit arguments to that provider. Never put private information into shared inputs. See the [threat model](SECURITY.md).

## Develop and verify

Install Deno 2.9.8 for worker tests. Run `tools/preview.sh` after activating the demo for a loopback-only developer preview. The container setup adds network and resource isolation.

```sh
uv run --frozen ruff check agenthub tests tools
uv run --frozen ruff format --check agenthub tests tools
REQUIRE_DENO=1 uv run --frozen python -m pytest -q
uv build
.venv/bin/python tools/check_dist.py
```

The comparison includes a [reproducible screen of 671 repositories](docs/survey.json), a [README signal index](docs/readme-signals.json) and [specific design decisions](docs/comparison.md). No surveyed code, credentials or third-party skill packages are bundled.

Agent Hub is available under the [MIT license](LICENSE). External skill authors, services, runtimes and dependencies retain their own terms.
