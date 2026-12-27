# Comparison and implementation decisions

**Snapshot dated 27 December 2026.** This is a documentation review and a test plan for Agent Hub. It measures Agent Hub locally. No competing project was installed, benchmarked, or given credentials.

## Coverage

Seven GitHub queries selected up to 100 public, non-fork, non-archived results each, ordered by stars. The queries cover MCP gateways, aggregation, skill sync, client settings sync, Code Mode, tool search, and skill-serving MCPs. The [repository census](survey.json) has 700 hits and 671 distinct repositories. Some are individual servers or lists. Some products outside GitHub, new projects, forks, and less-starred results will be missing.

[README screening](readme-signals.json) found 665 complete documents, one document over the 384 KiB limit and five without a recognized root README. A regular expression can match a roadmap or a warning, and translated terms can be missed. These are leads. For example, 189 documents mention versioning terms, 153 mention metrics, 124 mention tool discovery, 97 mention semantic or ranked search and 81 mention resilience. None of those counts establishes feature support. 150 repository metadata records had no specific detected license. No source code or skill content was imported from this survey.

The 79 entries below include adjacent projects, foundational tools and some important projects outside the seven result sets. The tables link to first-party material and record the consequence of each comparison. Seventy-seven had usable root README evidence. MCPX and the Agent Client Protocol were checked against their project pages. See also [Cloudflare’s Code Mode design](https://blog.cloudflare.com/code-mode-mcp/), [Docker Dynamic MCP](https://docs.docker.com/ai/mcp-catalog-and-toolkit/dynamic-mcp/), [FastMCP tool search](https://gofastmcp.com/servers/transforms/tool-search), [Bifrost Code Mode](https://docs.getbifrost.ai/mcp/code-mode) and the [Agent Skills format](https://agentskills.io/specification).

## Where this changed Agent Hub

| Question | Shipped behavior | How to check |
| --- | --- | --- |
| Can two clients see the same edit? | One elected local watcher, automatic takeover, changed-file caching and atomic generations. Malformed input keeps the last complete index of the same view. | [Live client tests](../tests/test_sync.py) |
| Do edits flow from every supported primary layout to the other readers? | Exercise five independent MCP readers against five synthetic client layouts through add, edit, disable and removal. Check replacement during a read and reject an insecure replacement. | [Interop tests](../tests/test_interop.py) |
| Can an old listing undo an exclusion? | Cache scope follows the selected sources. Matching client denials filter old method lists. A newer local catalog supersedes earlier entries. | [Selection tests](../tests/test_selection.py) |
| Can an ordinary file edit expose a new account? | New servers begin as private native routes. Only a separately reviewed, credential-free HTTPS method can run through a local route. The client definition and upstream schema are rechecked before each call. | [Route tests](../tests/test_routes.py) |
| How does a private client call another app’s tool? | One explicitly selected owner runs the request under its own sign-in and approval flow. The requesting session receives a bounded reply. | [Private calls](private-calls.md) and [twenty directions](../tests/test_native_matrix.py) |
| How much does the client need to load? | Shared discovery advertises four tools and private stdio adds one. Both have six short results by default, source filters and a typo fallback. Compare the HTTP modes with `agent-hub context`. | [Context measurement](../agenthub/inspect_catalog.py) |
| Can agents compose multiple reads? | Allowlisted JavaScript bindings, isolated workers, TypeScript signatures and an eight-call budget. | [Protocol and worker tests](../tests/test_gateway.py) |
| What happens after a change or failure? | Preview and pin the release, review exact files, refuse changed inputs, keep a known-good catalog and roll back by revision. Pause unhealthy providers and avoid replaying a sent request. | [Release tests](../tests/test_publish.py) and [operational controls](../agenthub/controls.py) |
| What can operators see? | JSON status, generation deltas, duplicate and omission checks, read-only dashboard, request counters, readiness and audit events without bodies. | [Operations guide](operations.md) |


## Skill distribution and configuration

| Source | Signal | Decision for Agent Hub |
| --- | --- | --- |
| [runkids/skillshare](https://github.com/runkids/skillshare) | Project sync, pinning, audit and backup failure handling | Keep source directories untouched. Verify approved revisions and keep per-destination history. |
| [vercel-labs/skills](https://github.com/vercel-labs/skills) | Frozen installs and Git commit locks | Recompute hashes at publication and reject drift. No remote skill installation. |
| [getsentry/dotagents](https://github.com/getsentry/dotagents) | Directory-based skill packages and scopes | Discover home sources and explicitly selected projects. Keep supporting files with their skill. |
| [x0c/agentsync](https://github.com/x0c/agentsync) | Visibility into context costs | Measure tool, prompt and resource listing bytes per mode with `context`. |
| [getgaal/gaal](https://github.com/getgaal/gaal) | Reconciliation preview, status, diagnostics and secret references | Add `status`, `doctor`, `plan`, `review` and opt-in profiles. No usage telemetry. |
| [genged/capshelf](https://github.com/genged/capshelf) | Per-project versions and local inventory | Keep distinct copies with stable IDs, a preferred source and per-version file hashes. |
| [Helter5/agentbridge](https://github.com/Helter5/agentbridge) | Detect name conflicts and unsafe configuration across clients | Collapse equivalent skill copies and show alternatives. Never copy settings between clients. |
| [yiftahb/agsync](https://github.com/yiftahb/agsync) | Frozen plans and namespaces | Separate review state by destination and isolate profiles. Approval binds to one revision. |
| [lidge-jun/agent-sync](https://github.com/lidge-jun/agent-sync) | Cross-client MCP and skill conventions | Centralize client layouts, include JSONC and TOML, and allow extra adapters by path. |
| [liamdmcgarrigle/agent-config-sync](https://github.com/liamdmcgarrigle/agent-config-sync) | Hook-based propagation from an authoritative client | Use local file notifications and periodic reconciliation across multiple owners. |
| [dallay/agentsync](https://github.com/dallay/agentsync) | Preserve unmanaged client configuration | Generate connection snippets and leave existing client files alone. |
| [dhruv-anand-aintech/agent-rules-sync](https://github.com/dhruv-anand-aintech/agent-rules-sync) | Separate sync for MCP configuration and skills | Separate file reading, name-only routing and explicit execution policy. |
| [nicepkg/vsync](https://github.com/nicepkg/vsync) | Review planned changes before applying them | Show added, changed and removed items for local scans and shared releases. |
| [qufei1993/skills-hub](https://github.com/qufei1993/skills-hub) | Desktop discovery across tools and projects | Offer searchable views, client filtering and project opt-in. |
| [xingkongliang/skills-manager](https://github.com/xingkongliang/skills-manager) | Presets, groups and backups that exclude secrets | Use tags and per-profile manifests. Backup only released content. |
| [caliber-labs/ai-setup](https://github.com/caliber-labs/ai-setup) | Bootstrap and configuration scoring | Report actionable findings and counts in `doctor`. |
| [snyk/agent-scan](https://github.com/snyk/agent-scan) | Inspect agent configurations, skills and MCP risk | Discard credential-bearing fields and risky files. Discovery runs no configured process. Manual review still matters. |
| [microsoft/skills](https://github.com/microsoft/skills) | Curated multi-product skill collections | Keep collection and provider filters independent. Preserve references explicitly. |
| [openai/skills](https://github.com/openai/skills) | Instructions with adjacent scripts and references | Page the file list and return an exact file on request. Scripts remain data. |
| [anthropics/skills](https://github.com/anthropics/skills) | Reusable packages with their own licenses | Include only original examples. Review third-party rights before redistribution. |

## Gateways, aggregators and registry services

| Source | Signal | Decision for Agent Hub |
| --- | --- | --- |
| [metatool-ai/metamcp](https://github.com/metatool-ai/metamcp) | Namespaced endpoints and server groups | Namespace calls by provider and offer independent keyed catalogs. |
| [samanhappy/mcphub](https://github.com/samanhappy/mcphub) | Group management and semantic routing | Use source filters, tags and local fuzzy matching. Embeddings remain outside the default install. |
| [1mcp-app/agent](https://github.com/1mcp-app/agent) | One proxy for multiple MCPs and clients | Expose one registration per client and a compact search interface. No usage reporting. |
| [stacklok/toolhive](https://github.com/stacklok/toolhive) | Isolated runtimes, policy and token exchange | Run code in a separate container and scope credentials by endpoint. No shared credential forwarding. |
| [IBM/mcp-context-forge](https://github.com/IBM/mcp-context-forge) | A registry with auth, retries and telemetry | Implement per-profile metrics and timeouts with retries only before dispatch. |
| [agentgateway/agentgateway](https://github.com/agentgateway/agentgateway) | Fine-grained policy, rate controls and instrumentation | Apply method allowlists, schema checks and per-profile throttling. |
| [maximhq/bifrost](https://github.com/maximhq/bifrost) | Tool governance, Code Mode and Prometheus metrics | Expose aggregate counters and progressive or single-tool code bindings. |
| [microsoft/mcp-gateway](https://github.com/microsoft/mcp-gateway) | Managed gateway deployment and access boundaries | Separate runtime containers with health checks. Keep clustering external. |
| [unrelated-ai/mcp-gateway](https://github.com/unrelated-ai/mcp-gateway) | Quotas, tool policy, audit and timeouts | Deny unlisted methods and budget request rate, program time and result size. |
| [domdomegg/mcp-aggregator](https://github.com/domdomegg/mcp-aggregator) | Many upstreams served at one client endpoint | Publish only pinned methods through a single registry. |
| [Samuel-Mencke/mcp-gateway](https://github.com/Samuel-Mencke/mcp-gateway) | Self-hosted Streamable HTTP with optional OAuth | Serve Streamable HTTP. Protect separate profiles by key and leave interactive OAuth to the owning client. |
| [lasso-security/mcp-gateway](https://github.com/lasso-security/mcp-gateway) | Token masking and tracing guardrails | Filter sensitive files and keep request bodies out of audit logs. |
| [lastmile-ai/mcp-agent](https://github.com/lastmile-ai/mcp-agent) | Tools, resources, prompts and tracing | Expose skill resources and a review prompt in direct mode. Keep discovery compact. |
| [lloyd-aloysius/mcp-gateway](https://github.com/lloyd-aloysius/mcp-gateway) | Admin catalog and endpoint troubleshooting | Offer a read-only catalog, connection examples, readiness and local diagnostics. |
| [xsreality/mcp-gateway](https://github.com/xsreality/mcp-gateway) | Bridge full MCP messages and transports | Support local stdio and remote Streamable HTTP. Avoid transparent forwarding of upstream authority. |
| [R0Wi/mcp-gateway](https://github.com/R0Wi/mcp-gateway) | Namespace tools, resources and prompts | Use provider-qualified tool names and stable skill resource URIs. |
| [radiosilence/mcp-gateway](https://github.com/radiosilence/mcp-gateway) | Connection state and client instructions in a dashboard | Expose a web catalog and copyable setup commands with visible provider destinations. |
| [supercorp-ai/supergateway](https://github.com/supercorp-ai/supergateway) | Transport adapters, probes and process supervision | Offer stdio clients, HTTP deployments and readiness. No arbitrary subprocess launcher. |
| [AmoyLab/Unla](https://github.com/AmoyLab/Unla) | Portable self-hosting and SSE integration | Ship a portable OCI build and two Compose layouts. Keep legacy SSE external. |
| [agentic-community/mcp-gateway-registry](https://github.com/agentic-community/mcp-gateway-registry) | Separate the registry from the serving process | The publisher reviews releases offline. The gateway mounts one snapshot read-only. |
| [HelpCode-ai/anythingmcp](https://github.com/HelpCode-ai/anythingmcp) | Self-hosted permission controls and response shaping | Use selected methods and separate output limits for scripts. No directory-service provisioning. |
| [TheLunarCompany/lunar](https://github.com/TheLunarCompany/lunar) | Backpressure, throttling, retries and circuit breakers | Bound in-flight work and pause failing methods. A cooldown admits one probe. |
| [tbxark/mcp-proxy](https://github.com/tbxark/mcp-proxy) | Aggregate tools, resources and prompts | Offer the reviewed subset through the direct interface. |
| [giantswarm/muster](https://github.com/giantswarm/muster) | Cluster policies, secret separation and metrics | Apply least-privilege container defaults and aggregate process metrics, without requiring Kubernetes. |

## Code Mode and tool selection

| Source | Signal | Decision for Agent Hub |
| --- | --- | --- |
| [universal-tool-calling-protocol/code-mode](https://github.com/universal-tool-calling-protocol/code-mode) | Progressive discovery and programmatic composition | Offer `search`, `open_item`, `call_tool` and `execute` together, with explicit tool bindings. |
| [apify/mcpc](https://github.com/apify/mcpc) | CLI inspection with separate authentication profiles | Generate client snippets and inspect mode sizes without opening an upstream connection. |
| [r33drichards/mcp-js](https://github.com/r33drichards/mcp-js) | Local container execution and runtime policy | Run each program in a new denial-by-default subprocess with a host-side binding check. |
| [mKeRix/toolscript](https://github.com/mKeRix/toolscript) | Typed tools with semantic and fuzzy search | Generate TypeScript signatures for single-tool mode and label approximate name matches. |
| [krishnashakula/toollens](https://github.com/krishnashakula/toollens) | Inspect policy and schema before invocation | Show the owning app or the callable schema. Validate the pinned schema before connecting. |
| [p1s4/mcp-search-proxy](https://github.com/p1s4/mcp-search-proxy) | Local BM25 index for deferred tool discovery | Use a field-weighted BM25 fallback when primary search has no result. No query service. |
| [remdek/mcp-router](https://github.com/remdek/mcp-router) | Hybrid routing and gated calls | Return a short result first. Require an exact ID and an approved route for calls. |
| [KGT24k/mcp-tool-search](https://github.com/KGT24k/mcp-tool-search) | Import client configuration and snapshot tool definitions | Read configuration as data. Only a reviewed HTTPS selection triggers tool introspection. |

## Operations, developer tooling and adjacent platforms

| Source | Signal | Decision for Agent Hub |
| --- | --- | --- |
| [MikkoParkkola/mcp-gateway](https://github.com/MikkoParkkola/mcp-gateway) | Client export, backups and JSON diagnostics | Ship `connect`, `doctor`, reversible publication and a local CLI. |
| [Consiliency/pmcp](https://github.com/Consiliency/pmcp) | Local stdio profile and an explicit project policy | Support a private stdio service and opt-in project discovery. Keep approvals outside a repository. |
| [Soflutionltd/McpHub](https://github.com/Soflutionltd/McpHub) | Client migration and internal-tool guards | Use one generated registration per client. Commands cannot change authorization through the MCP interface. |
| [sontoriyama/mcp-code-mode](https://github.com/sontoriyama/mcp-code-mode) | Report tool context savings across agents | Measure compact JSON list sizes with the installed MCP SDK. |
| [Rangow4562/omni-mcp-gateway](https://github.com/Rangow4562/omni-mcp-gateway) | Argument-aware policy and centralized credentials | Pin schemas and limit arguments before dispatch. Leave identity custody with the original client. |
| [tinh2/skills-hub-registry](https://github.com/tinh2/skills-hub-registry) | Community registry curated by task | Use local collection tags and explicit publication. No remote install from search. |
| [Zafer-Liu/hivedock](https://github.com/Zafer-Liu/hivedock) | Shared state for heterogeneous coding agents | Share the active catalog across clients without storing their conversations. |
| [daltoniam/switchboard](https://github.com/daltoniam/switchboard) | Connector setup and per-service sign-in | Preserve original logins. Use private profile credentials only for independently provisioned providers. |
| [joshrotenberg/mcp-proxy](https://github.com/joshrotenberg/mcp-proxy) | Denial reasons in audit data and request metrics | Provide redacted events, per-profile counters and schema-failure counts. |
| [octelium/octelium](https://github.com/octelium/octelium) | Network access policy for private services | Document a tailnet-only topology. Network identity does not substitute for private profile authorization. |
| [huizhi-ai/AI-IAM](https://github.com/huizhi-ai/AI-IAM) | OIDC and multi-tenant identity | Treat tenants as a separate deployment concern. One local OS identity is one trust domain. |
| [PrefectHQ/fastmcp](https://github.com/PrefectHQ/fastmcp) | Native MCP tools, resources, prompts and search transformations | Build the five surfaces on FastMCP and test the actual client protocol. |
| [microsoft/mcp](https://github.com/microsoft/mcp) | Catalog of product-specific server capabilities | Preserve provider names, schemas and original ownership in discovery. |
| [Portkey-AI/gateway](https://github.com/Portkey-AI/gateway) | Provider resilience, failover and access controls | Retry only connection or discovery. Do not send data to a backup provider implicitly. |
| [Kong/kong](https://github.com/Kong/kong) | Central route management and gateway health | Keep readiness distinct from catalog validity and test real execution separately. |
| [BerriAI/litellm](https://github.com/BerriAI/litellm) | A unified API proxy with usage tracking | Offer bounded calls and aggregate counters without collecting prompts or model messages. |
| [docker/mcp-gateway](https://github.com/docker/mcp-gateway) | Dynamic catalogs and per-profile tool allowlists | Offer separate profile releases and revision-bound Code Mode calls. |
| [Lunar MCPX](https://github.com/TheLunarCompany/lunar/tree/main/mcpx) | Dynamic MCP dispatch and Docker-based deployment | Reload complete snapshots atomically and offer an isolated Compose gateway. |
| [cloudflare/agents](https://github.com/cloudflare/agents) | Agents with programmable API access and observability | Use host-controlled, short-lived Code Mode with result bounds. |
| [mcp-use/mcp-use](https://github.com/mcp-use/mcp-use) | Agent-facing SDK, OAuth integrations and evaluations | Provide a reproducible real HTTP smoke suite and keyed profiles. |
| [tntengineering/liftoff](https://github.com/tntengineering/liftoff) | Hash-based artifact synchronization | Validate file hashes at open and release time. Use filesystem events with a reconciliation fallback. |
| [block/goose](https://github.com/block/goose) | Tool approval and agent context controls | Protect native actions and return bounded results. Skills cannot preauthorize tool use. |
| [steipete/mcporter](https://github.com/steipete/mcporter) | JSONC imports, remote connections and command-line tools | Read client files without interpolation. Use reviewed, credential-free HTTPS routes for cross-client calls. |
| [agentclientprotocol/agent-client-protocol](https://github.com/agentclientprotocol/agent-client-protocol) | An editor-to-agent protocol that complements MCP | Keep this service tool-focused. Client registration is independent of the editor or model. |
| [mcp-router/mcp-router](https://github.com/mcp-router/mcp-router) | Per-tool switches and project groupings | Keep per-client exclusions and per-method approvals independent of discovery. |
| [punkpeye/mcp-proxy](https://github.com/punkpeye/mcp-proxy) | Streamable HTTP and SSE in front of stdio | Use the stdio/HTTP separation with an explicit reviewed gateway. Leave arbitrary process proxying out. |
| [modelcontextprotocol/inspector](https://github.com/modelcontextprotocol/inspector) | Inspection, credentials and health probes | Expose searchable schemas, route status and dependency-free health endpoints. No web page for credentials. |

## Deliberate limits

- A matching name does not convey caller identity or authorization. [Direct local calls](private-calls.md) let two agents exchange a request and result without someone forwarding a draft. Agent Hub leaves client-only logins, writes, consent flows, arbitrary stdio commands, billing, device control and account-specific actions in the original app.
- Enterprise identity federation, SSO/SCIM, cluster scheduling, global quota storage, provider failover and distributed tracing require an external platform or additional policy. This repository supplies per-process limits and a local or network-contained service.
- Discovery is lexical. It uses local tags, aliases, exact matching and a bounded typo fallback. It does not send text to a hosted embedding model.
- The public snapshot is a deliberate publication boundary. Unreviewed local edits, private exports and credentials never get uploaded as a side effect of scanning. A cloud-only client must provide an approved local export or another supported interface.
- A capability matrix cannot establish safety or protocol conformance on its own. Review [the threat model](../SECURITY.md) and run the tests before using a new deployment.

## Reproduce the screen

Run `python tools/survey.py` with GitHub CLI access, then `python tools/compare.py` to scan the returned public projects. The scripts replace the two JSON files, save no README content and execute no retrieved code. The comparison tables are written independently. Search ordering, default branches and documents change over time.
