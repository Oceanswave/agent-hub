# Release notes

## 0.2.0

- Added a private `native_tool` for cross-client requests. The owning agent uses its normal MCP, account and approval controls. A one-use local channel carries requests, refusals and owner-reported results.
- Added method and owner filtering, request expiry, cancellation, duplicate suppression, per-session result retrieval, and an optional Mac review launcher.
- Tested execution in all 20 directions across five synthetic MCP owners. Added checks for recipient isolation, rejected credentials, disabled methods, configuration drift, cancelled launch and repeated delivery.
- Restart each private stdio connection once. The anonymous HTTP methods, Code Mode bindings and existing approvals are unchanged.

## 0.1.1

- Fixed an intermittent search error when another client replaced the private checkpoint during a read. Readers retry an unlinked file up to twice and recheck the replacement. Insecure, hard-linked and unstable files are still rejected.
- Added a regression test that swaps files at either end of a read. The interoperability test exercises five client layouts and five readers during additions, edits, disabling and removal.
- Existing clients can keep their settings. Install the updated package and restart local Agent Hub connections once. The HTTP snapshot and its review digest are unchanged.

## 0.1.0

- Introduced a live private stdio library, application-specific tool filters, versioned skill selection and reviewed local HTTPS calls.
- Shipped five HTTP interfaces, a searchable dashboard and an isolated JavaScript runner.
- Added reproducible project screening, a sidecar deployment guide and hash-locked container builds.
