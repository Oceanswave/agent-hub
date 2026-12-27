# Operations

## What runs where

```text
Agent A ── stdio ─┐
                  ├── private local index ← client settings, skill folders, approved exports
Agent B ── stdio ─┘          │
                             ├── approved local route → one HTTPS provider
                             └── optional shared catalog lookup and explicit calls
                                                  │
Operator → plan → review → publish → catalog.json │
                                       ↓          ↓
HTTP agents ───────────────────────→ gateway ──→ pinned HTTPS methods
                                       │
                                  Unix socket
                                       │
                                   Deno worker
                                  network = none

Agent A ── private request ──► Agent B ── native approval ──► B's MCP
Agent A ◄── one-time reply ─── Agent B ◄── approved response ────┘
```

The HTTP process and the local index share no filesystem by design. An operator selects the specific files to publish. Installing a local skill or server does not change the anonymous catalog. [Private requests](private-calls.md) stay between local agent sessions and do not use any HTTP endpoint.

For direct calls, reconnect the local processes after an upgrade. A waiting session accepts one request from a selected sender. Its private directory contains a temporary numeric marker and a lock. The marker is removed after pickup or timeout. An unlocked marker cannot authorize delivery. The optional Mac launcher runs under the requesting user. A dialog or a successful launch alone cannot establish pickup. Only the owner's `claimed` state means it received the arguments. Keep the original requester connected until a terminal response arrives.

## Publish a shared release

Run from an installed checkout or use the standalone CLI. These examples assume `.venv/bin` is on the command path. The registry deliberately lists every public skill folder, additional file and provider method. Use only content that every reader may see. See [the demo registry](../examples/registry.toml).

```toml
[skills.service-health]
path = "examples/skills/service-health"
group = "operations"
files = ["references/checklist.md"]
tags = ["incident", "on call"]

[servers.docs]
url = "https://docs.example.org/mcp"
tools = ["search"]
```

1. Save `registry.toml` outside the served directory. Replace the example server with a trusted HTTPS MCP address or remove that section. The skill name must match `SKILL.md`. Files under `path` are included only when expressly listed, apart from `SKILL.md`. The publisher retains portable frontmatter and strips client-specific grants.
2. Run `agent-hub plan --refresh` when adding a provider, changing its selection, or deliberately reviewing updated schemas. This contacts only the listed providers. Ordinary `agent-hub plan` uses the existing approved schemas, with no discovery calls. Review the file and method hashes in the proposed diff.
3. Run `agent-hub review` to inspect the exact texts and upstream definitions. Check licensing, sensitive content, instructions, tool descriptions, credentials in example data and provider trust. This command prints the planned content. Use a private terminal.
4. Run `agent-hub publish --approve REVISION`, substituting the reviewed 16-character revision. The operator rechecks the current destination, registry, selected source files and schemas. Changing any input requires a fresh plan. The service reloads the atomically replaced snapshot on access.
5. Run `agent-hub history` to list activated revisions and `agent-hub rollback --approve REVISION` to restore an earlier release. Check access requirements before restoring older content. These operations use history under the local state directory. Back it up securely.

Use the same `--config`, `--registry` and `--data` choices consistently. Only `plan` and `publish` read the registry. Each destination has independent local review state. For remote deployment, transfer only the reviewed `catalog.json` to a temporary file in the destination directory, verify the bytes and rename it atomically. Mount the directory, so replacement is visible. Keep historical snapshots, source paths, review data and registry files off that mount. Coordinate a single publisher for a destination.

## HTTP deployment

The default `compose.yaml` publishes port 8765 only on host loopback. Both service images run as UID and GID 10001. The public release directory must be traversable by that identity, and its catalog readable. Use a dedicated read-only mount. Never relax permissions on a private directory to get a public deployment working.

```sh
docker compose config --quiet
docker compose up --build -d --wait
curl --fail http://127.0.0.1:8765/readyz
docker compose ps
```

For the bundled demo only, `.venv/bin/python tools/smoke.py` checks all five endpoints and executes a two-skill fixture. Stop this project with `docker compose down`. The worker has a private socket volume and no network. Root filesystems are read-only with temporary scratch space. Configure the host to enforce CPU, memory and PID limits and verify the effective values on your runtime. If CPU quotas are unavailable, use an explicit CPU set supported by that host. Avoid privileged mode.

| Option | Purpose |
| --- | --- |
| `HUB_RELEASE_DIR` | Host directory with the shared catalog, default `./data` in Compose. |
| `HUB_DATA`, `HUB_SITE` | In-process paths for the snapshot directory and optional site assets. |
| `HUB_BIND`, `HUB_PORT` | In-process bind address and port, default `127.0.0.1:8765`. A network bind also requires `HUB_ALLOW_NETWORK=1`. |
| `HUB_DOMAIN` | Exact reachable hostname for host/origin checks. Restrict access separately. |
| `HUB_PROFILES` | Optional directory containing separate profile subdirectories. Defaults to `/profiles`. |
| `HUB_SOCKET` | Worker Unix socket, default `/ipc/worker.sock`. |
| `HUB_REQUIRE_WORKER` | Set to `1` to require a worker socket for readiness. Enabled in Compose. |
| `HUB_REQUESTS_PER_MINUTE` | POST bucket refill and burst per profile and immediate peer, default 600. |
| `HUB_AUDIT_HASHES` | Optional argument and result digests in audit events. Disabled by default. |

The browser dashboard is for the anonymous shared catalog. It has no control for activating routes or reading private credentials.

## Tailnet-only deployment

Use `compose.tailnet.yaml` as a standalone Compose file. It binds the hub to the Tailscale sidecar’s loopback, uses userspace networking, exposes HTTPS with Serve and publishes no host ports. There are no Funnel entries. Everyone with network access to that node can read the shared release. Review tailnet policy before starting it. Use a distinct project name to keep its state separate from a loopback demo.

1. Enable the relevant DNS and HTTPS features for the tailnet. Decide which users and devices should reach this endpoint.
2. Set `TS_HOSTNAME` and `HUB_DOMAIN` to the intended name and exact full MagicDNS hostname. Start only the sidecar first. Complete the interactive sign-in shown by the container if needed. Keep authentication links private. The example never puts a reusable auth key in YAML or a repository.
3. Confirm the assigned DNS name, update `HUB_DOMAIN` if needed, then bring up the gateway and runner. Verify access from an allowed tailnet device. Do not enable public forwarding.

```sh
export TS_HOSTNAME=agent-hub
export HUB_DOMAIN=agent-hub.example.invalid
docker compose -p hub-private -f compose.tailnet.yaml config --quiet
docker compose -p hub-private -f compose.tailnet.yaml up -d tailscale
docker compose -p hub-private -f compose.tailnet.yaml logs --tail=30 tailscale
docker compose -p hub-private -f compose.tailnet.yaml up --build -d --wait
curl --fail "https://$HUB_DOMAIN/readyz"
```

Replace the example domain. Keep the state volume for upgrades. Follow the [Tailscale Docker parameters](https://tailscale.com/docs/features/containers/docker/docker-params), [Docker Compose setup](https://tailscale.com/docs/features/containers/docker/how-to/connect-docker-container) and [Serve documentation](https://tailscale.com/kb/1312/serve). The sidecar is optional. A container CI run validates its Compose configuration without enrolling a device.

## Keyed profiles

Profiles are independent read-only releases for trusted services. Use separate identities if clients should see different material. Keep all client keys and credential files out of the checkout and public releases.

```sh
umask 077
mkdir -p "$HOME/.local/state/hub-operators"
agent-hub profile "$HOME/.local/state/hub-operators/team" --key-file "$HOME/.local/state/hub-operators/team-client.key" --mode discover
agent-hub plan --private --data "$HOME/.local/state/hub-operators/team" --registry team.toml --refresh
agent-hub review --private --data "$HOME/.local/state/hub-operators/team"
agent-hub publish --private --data "$HOME/.local/state/hub-operators/team" --registry team.toml --approve REVISION
```

Mount only the prepared `team` directory at `/profiles/team:ro` in the hub service, with the service UID able to read the files. The client key remains outside that directory. Restart after adding a profile or rotating its key. Use `Authorization: Bearer …` on every request to `/bots/team/mcp` over TLS. The server stores the SHA-256 digest of a random key. Create a new profile for rotation, move clients, remove the old mount and confirm that the old endpoint is gone. Never place access tokens in URLs.

Optional upstream credentials are private, owner-only `PROVIDER.auth.json` files inside the dedicated profile directory. Each contains the exact pinned `url` and a `kind`. Supported kinds are `bearer` with `token`, `api_key` with `key` and `oauth_client_credentials` with `client_id`, `client_secret`, HTTPS `issuer` and optional `scopes`. Use a trusted secret store to provision them. The gateway never accepts client account tokens for forwarding. This is service authorization. Interactive user OAuth stays with the owning application.

## Health and failure recovery

- `/healthz` shows catalog counts, active revision, reload status and worker socket presence. `/readyz` returns 503 for an invalid reload or a missing required socket. Socket presence alone cannot prove code execution. Test a real read after an upgrade.
- `/metrics` emits Prometheus text counters for accepted POSTs, limits, completed or failed calls, accumulated latency, retries, open circuits and schema rejections. No caller labels or arguments are exposed. The endpoint covers the active profile only. Browser routes apply to direct or combined interfaces.
- The gateway limits concurrent requests and bounds remote attempts. A transient connection or listing failure may be retried once. After dispatch there is no automatic replay. Three consecutive failures pause a method for 20 seconds. Other methods remain independent.
- Bad catalog updates retain the last complete release and report unhealthy. Restore a known-good snapshot by atomic replacement, confirm the revision and re-run an MCP request. If the first catalog is invalid, startup fails.
- To rotate a compromised credential, revoke it at the issuer first. Remove the profile or stop the relevant service while investigating. Local approvals can be removed with `agent-hub route revoke`.
