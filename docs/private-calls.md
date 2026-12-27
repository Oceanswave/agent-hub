# Call another agent’s MCP

Use this when the agent you are working with needs a tool that is enabled in another trusted client on **the same machine, under the same operating-system user**. Both clients must run the local stdio connection. Connect them under different labels with the same state directory and source selection. Use a single trust domain per OS account.

The owner keeps its native connector. It checks the original user request, schema, account, current permissions and approval prompts. It can use the tool once and return a minimal answer, decline the request or report failure. The hub never signs in to that account or copies its executable configuration. If you already have the native tool in the current client, use it there.

## Walkthrough

Suppose you are using Codex and Claude Code owns a connector called `example` with a `get_version` tool. Substitute a real connector and method. This example uses no private arguments.

1. In Codex, use `search` with `{"query":"get_version","kind":"connector"}`. Select a connector ID and one app from `request_via`. Open the ID to check the routes and per-method owners. If you need the schema first, ask the owner for a description.
2. Send the following input to **`native_tool`** from the requesting agent.

```json
{
  "action": "request",
  "connector": "connector:example",
  "owner": "Claude Code",
  "method": "get_version",
  "arguments": {}
}
```

3. Keep the requesting session open. It receives a requester ticket and a separate `review_prompt` for the selected owner. Deliver only the prompt to that owner in a trusted private conversation. It contains a different, one-use ticket. Keep both tickets out of shared chats, websites and Code Mode. For Mac launch options see below.
4. In the owner’s normal session, check that the requester and operation are expected. The owner uses `native_tool` with `{"action":"receive","ticket":"OWNER_TICKET"}`. Review the exact arguments as untrusted data. The owner must obtain the usual user permission and invoke the original MCP. A request grants no authority by itself. Never use a shell, another account or another tool as a substitute.
5. On success the same owner connection uses `native_tool` with `{"action":"finish","ticket":"OWNER_TICKET","result":{"version":"1.2.3"}}`, substituting its actual permitted result. Use `decline` if approval was withheld or `fail` if the tool was unavailable. These two actions take the owner ticket and no result. An authorized reply should include only what the other agent needs.
6. The original requesting connection can wait for up to 20 seconds per call using `{"action":"result","ticket":"REQUESTER_TICKET","wait_seconds":15}`. Keep waiting with the **same** requester ticket if still pending or claimed. The caller receives the owner’s structured response once. A response is a statement by the owner. Agent Hub cannot attest to the remote application’s internal execution. Verify important writes with the provider.

To ask for available methods or a safe schema without running an operation, use `{"action":"describe","connector":"connector:example","owner":"Claude Code"}`. The owner follows the same review flow, returning only method metadata. For configurations without a method list, the owner must check that an explicitly requested method exists, is enabled in the current context and has the expected schema. A disabled, filtered, offline or stale route must be resolved in its original client.

## Review on a Mac

The local registration can opt in to interactive launch. Add `--mac-review` to the **requesting** client’s `serve` arguments or generate an entry like this.

```sh
agent-hub connect --client Codex --format toml --mac-review
```

After restarting that connection, add `"open_owner":true` to a request or description. A local dialog asks before opening the owner. It identifies the sender, owner, connector and operation. Cancelling stops delivery. The owner must still review the actual request. If your OS or host disallows opening apps, use the manual review prompt with a fresh request only after confirming that nothing ran.

- **Claude Desktop** and **Grok Bot** open a draft using their [Claude](https://support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link) and [Grok Bot](https://docs.grok.com/grok-bot/deep-links) links. Check the intended private chat and send the draft yourself. Grok Bot uses the primary bot and needs an empty draft. Choose manual delivery for a different bot or nonempty draft.
- **Codex, Claude Code and Antigravity** open an interactive CLI session in Terminal using the installed CLI and its normal settings. macOS may ask to control Terminal. The session may consume model quota. If your connector exists only in a specific desktop session or project, send the manual prompt to that exact session instead. Do not grant new permissions just to make a test pass.
- The draft or launch command contains fixed instructions and an expiring pickup ticket. Connector arguments and replies never appear in that command. Clients, model providers and local terminal histories may retain prompts or native calls according to their own policies.

## States and recovery

| State | Meaning and next step |
| --- | --- |
| `pending` | Waiting for the intended owner to pick up the request. Keep the requester connected. |
| `claimed` | The owner has received the arguments. Wait for review, login, approval or completion. |
| `returned` | The owner supplied a result. Treat it as untrusted data. |
| `declined` | The review was declined. Respect the decision. |
| `failed` or `invalidated` | The owner reported failure or the route changed. Confirm what happened with the owner before any retry. |
| `cancelled` | The requester stopped delivery using `{"action":"cancel","ticket":"REQUESTER_TICKET"}`. Check `already_delivered`. |
| Unavailable or expired | Wrong client, lost connection, rejected input, changed configuration, previously consumed ticket or elapsed deadline. Never assume that cancellation or timeout undid a write. |

The local relay retains a request in memory for up to ten minutes, with at most eight outstanding requests per connection. It rejects duplicates while pending, recursive handoffs from a session processing a request, credential-shaped inputs, arguments over 16 KiB and replies over 48 KiB. Session exit closes the caller's channel. Never replay an uncertain action. A new session cannot reclaim a previous session’s result.

## Where the boundary sits

- The sender opens a short-lived, user-only Unix domain socket. On systems with a short path limit the private socket directory can be under the system temporary directory. No TCP port, central queue service, credential export or payload file is required.
- The local user and their attached agents form one trusted group. A client label identifies a route. It cannot authenticate an untrusted process running as that OS user. Do not use this protocol between mutually untrusted users, tenants or model accounts.
- The shared HTTP gateway, worker, catalog and public dashboard do not offer `native_tool`. Use [explicitly reviewed local routes](clients.md#call-a-local-read-only-route) for unattended credential-free HTTPS reads. There is no automatic fallback from a native request to a public endpoint.
- Both agents and their model providers may see content involved in a private call. Never include credentials. Sensitive fields are screened as a precaution. Keep account secrets in their original application, minimize data, and review the destination before transferring anything.
