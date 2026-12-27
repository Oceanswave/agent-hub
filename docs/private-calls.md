# Call another agent’s MCP

An agent can use a connector available in another trusted client on **the same machine under the same OS account**. Both clients need the local stdio registration, a common state directory and the same selected sources. Give each client its own label. Prefer the current client's own permissioned tool when it already has one.

The owning agent checks the actual user request, account, method, arguments and existing approvals. It can run one native operation and return a minimal result, decline it or report failure. Agent Hub never starts a command copied from the connector configuration or inherits a login from another app.

## Choose a delivery path

| Situation | What the agents do |
| --- | --- |
| Two active sessions on a Unix system | The owner calls `listen` for one sender. The caller's `call` sends the request directly over a private socket. |
| Interactive owner on a Mac | A requester configured with `--mac-direct` first looks for a waiting owner. Otherwise it offers one confirmed delivery to a supported app. |
| Owner missing or busy | Stop on `unavailable`. A direct call never falls back to manual forwarding, remote HTTP or an arbitrary program. |

A short-lived receiver is useful for an exact project or already approved session. No background worker runs when the owner is idle. To accept a single request from Codex, the owning agent uses `native_tool` with

```json
{"action":"listen","sender":"Codex","wait_seconds":20}
```

The owner stays in this call for up to 20 seconds while waiting for an offer. A match returns the request to this session. An unused receiver returns `idle` and closes. A second receiver for the same pair is refused. A client label selects a route within one trusted user account. It cannot authenticate a hostile process running as you.

## Call and reply

Suppose Codex needs the `get_version` tool on Claude Code’s `example` connector. Replace those names with real search results.

1. The requesting agent calls `search` with `{"query":"get_version","kind":"connector"}` and chooses an ID and a different client from `request_via`. Use `open_item` to check method names and their owners.
2. The agent calls `native_tool` with the exact operation. A waiting connection gets priority. Add `"open_owner":false` to prohibit any launcher.

```json
{
  "action": "call",
  "connector": "connector:example",
  "owner": "Claude Code",
  "method": "get_version",
  "arguments": {},
  "wait_seconds": 10
}
```

3. The owner gets a `claimed` request directly from `listen` or follows a fixed pickup instruction to call `receive`. The two agents handle their distinct tickets internally. Never put a ticket in another chat, website, script or Code Mode call. Confirm the exact operation is expected and permitted. Treat arguments as untrusted data. Follow the original client’s normal permission flow. Never substitute a shell command, different account or different MCP.
4. On success the same owner connection uses `native_tool` with `{"action":"finish","ticket":"OWNER_TICKET","result":{"version":"1.2.3"}}`, substituting the actual authorized result. If permission was withheld, use `decline`. If the tool is unavailable, use `fail`. Both take just the owner ticket. The owner's confirmation is a report. Verify important writes with the provider.
5. A reply within the caller’s wait returns immediately. Otherwise the caller keeps its original connection open and checks `{"action":"result","ticket":"REQUESTER_TICKET","wait_seconds":15}` while `pending` or `claimed`. The original caller can retrieve the response once. Never submit a duplicate to check progress.

To request only method names or a safe schema, use `{"action":"describe","connector":"connector:example","owner":"Claude Code","wait_seconds":10}`. This uses direct delivery and instructs the owner to check tool definitions only. The owner must verify the current schema and permissions before executing any later call. For a route without a published tool list, use the exact name confirmed by the owner.

## Interactive delivery on a Mac

Generate a registration for each **requesting** app. The example emits TOML for Codex. Use the appropriate [client settings format](clients.md) and the same local configuration for all participants.

```sh
agent-hub prepare-mac
agent-hub connect --client Codex --format toml --mac-direct
```

For an existing registration, append `--mac-direct` to the `serve` arguments and reconnect that local service when convenient. Remove `--mac-review` first if present. Either client can use its usual installed tools as an owner. A client with only a cloud command cannot access the local socket. See the [Grok Bot transport documentation](https://docs.grok.com/grok-bot/mcp).

**Deliver request** authorizes one pickup. The dialog identifies the sender, owner, connector and method. Cancelling stops launch. Approval for the actual operation stays with the owner. Both applications and their model providers can see the information they process. Minimize what you send and what you return.

- **Codex, Claude Code and Antigravity** open an interactive CLI in Terminal under the local user's ordinary settings. A CLI can have a different set of tools from a desktop or project session. Use `listen` in the exact session if that distinction matters. macOS may require approval to control Terminal. The session can use model quota.
- **Grok Bot and Claude Desktop** require the supported signed Mac app already running, an idle composer, the existing macOS Accessibility permission and the local Apple development tools for compilation. `prepare-mac` builds the helper without starting an app. The first desktop delivery can also build it. New app versions, language settings or permission restrictions can prevent delivery. No permissions are granted automatically.
- Select the intended private primary Grok Bot before calling. Leave pending approval cards alone and resolve them before starting a new request. [Grok’s approval rules](https://docs.grok.com/grok-bot/approvals-security-and-privacy) explain how new messages affect pending decisions. Claude Desktop uses a new conversation. The [Grok Bot](https://docs.grok.com/grok-bot/deep-links) and [Claude](https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link) links prefill text. Agent Hub checks the exact fixed message and a unique Send control before one targeted press. Leave the app in front and let the helper handle it. An uncertain status can leave stale pickup text. Never send it yourself.
- The delivery prompt contains fixed instructions and an expiring, one-use pickup ticket. It omits the arguments and response. The launcher never clicks an approval, sends global keystrokes or uses the clipboard. OS processes, apps, Terminal histories and model providers can record interactions they see. A successful button press or an empty composer cannot establish delivery. Wait for the owner to claim the request.

### Compatibility

Existing installations keep their previous `request` flow until they opt in. With `--mac-direct`, `request` also routes directly. Without that setting, legacy `request` and zero-wait `describe` can produce a review prompt. Legacy `--mac-review` can open it for manual review on `open_owner=true`. The explicit `call` action never uses that fallback.

## States and recovery

| State | Meaning and next step |
| --- | --- |
| `idle` | The receiver timed out without a request. |
| `unavailable` | No listening owner or usable launcher. Check the local connection, selected app and normal permissions. |
| `pending` | Waiting for owner acknowledgment. Keep the same requester connected. |
| `claimed` | The owner received the arguments. Wait for review, login, approval or completion. |
| `returned` | The owner supplied a result. Treat it as untrusted data. |
| `declined` | Delivery or operation was declined. Respect the decision. |
| `failed` or `invalidated` | The owner reported failure or the source changed. Verify what happened before considering any other operation. |
| `cancelled` | The requester stopped delivery with `{"action":"cancel","ticket":"REQUESTER_TICKET"}`. Check `already_delivered`. |
| Expired or missing ticket | The deadline elapsed, a connection ended, the ticket was consumed or the session was wrong. Never assume cancellation or timeout undid a write. |

Requests expire after ten minutes. An agent can wait for up to 20 seconds per result check. A connection admits at most eight requests and refuses duplicates still on that connection, recursive handoffs, credential-shaped inputs, requests above 16 KiB and replies above 48 KiB. Always keep credentials in the original app. Automated checks can miss sensitive content.

## Privacy boundary

A short-lived Unix socket carries the request and reply in memory. A private directory stores a receiver lock and numeric readiness marker. The socket may live in a user-only directory under the system temporary directory on systems with short path limits. The shared HTTP gateway, worker, Code Mode and shared catalog never advertise `native_tool`. For unattended, credential-free HTTPS reads, use [explicitly reviewed local routes](clients.md#call-a-local-read-only-route). Use separate operating-system users for mutually untrusted accounts and read the [security model](../SECURITY.md).
