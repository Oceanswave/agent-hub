"""Screen public project documentation for capability signals without retaining text.

Only literal matches in public root READMEs count. A hit could be a plan, a
comparison, or an unsupported feature. Use human review before drawing conclusions.
"""

import concurrent.futures
import datetime
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

SIGNALS = {
    "directory-watching": r"\bfile watch|watch(?:er|ing)? (?:the |for )?(?:file|changes|skill|config|director)|live sync|auto.sync|\bwatch mode\b",
    "hot-reload": r"hot.?reload|without (?:a )?restart|live reload",
    "deduplication": r"de.?dup|collision|conflict resolution|name conflict|namespace",
    "versioning": r"rollback|roll back|lockfile|lock file|version pin|version control|snapshot",
    "exclusions": r"exclude|ignore (?:rules|file|list)|denylist|blocklist|allowlist|allow list",
    "preview": r"dry.run|preview (?:sync|changes)|diff (?:changes|between)",
    "diagnostics": r"\bdoctor\b|diagnostic|health check|healthcheck|readiness",
    "profiles": r"\bprofiles?\b|workspaces?|per.agent|per.client|per.user",
    "skills": r"skill\.md|agent skills?|skills (?:sync|manager|registry|catalog)",
    "credential-isolation": r"keychain|secret manager|secret (?:store|vault)|credential (?:broker|isolat|manag)|credential(s)? (?:never|stay)|secret(s)? (?:never|stay)",
    "agent-discovery": r"tool search|search.tools|lazy.load|progressive disclosure|tool discovery|defer(?:red)? tool",
    "semantic": r"semantic (?:search|retriev|rout|match)|embeddings|\bbm25\b|hybrid search|vector search",
    "composition": r"code.mode|code execution|tool (?:chaining|composition)|execute.code|execute.javascript|sandboxed (?:code|javascript)",
    "approval": r"approval|human.in.the.loop|confirmation (?:dialog|prompt)",
    "auth": r"oauth|openid|\boidc\b|\bjwt\b|rbac",
    "audit": r"\baudit|\btracing\b|opentelemetry",
    "metrics": r"\bmetrics\b|\bprometheus\b|telemetry",
    "resilience": r"circuit.breaker|retries|retry (?:policy|logic|backoff)|back.off|failover",
    "quota": r"rate.limit|throttl|\bquota|\bbudget",
    "proxy": r"(?:stdio|sse|streamable.http).{1,65}(?:stdio|sse|streamable.http)|transport (?:bridge|proxy|conversion)",
    "resources": r"\bprompts?\b.{1,35}\bresources?\b|\bresources?\b.{1,35}\bprompts?\b",
    "policy": r"policy|policies|permission[s]? (?:model|control)|access control|tool filter|tool permission",
    "admin": r"\bdashboard|\bweb ui|admin ui|web console",
    "container": r"\bdocker\b|\bpodman\b|kubernetes",
    "configuration": r"mcpServers|mcp_servers|mcp\.json|claude_desktop_config",
}
LIMIT = 384 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def examine(name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", name):
        raise ValueError("Invalid repository name")
    out = {"name": name}
    opener = build_opener(NoRedirect)
    for filename in ("README.md", "readme.md", "README.rst", "README"):
        url = f"https://raw.githubusercontent.com/{name}/HEAD/{filename}"
        req = Request(url, headers={"User-Agent": "agent-hub-public-docs-survey/1"})
        time.sleep(0.32)
        try:
            with opener.open(req, timeout=12) as res:
                data = res.read(LIMIT + 1)
        except HTTPError as e:
            if e.code == 404:
                continue
            return {**out, "status": str(e.code)}
        except (TimeoutError, OSError):
            return {**out, "status": "unavailable"}
        text = data[:LIMIT].decode("utf8", "replace")
        return {
            **out,
            "file": filename,
            "status": "partial" if len(data) > LIMIT else "ok",
            "sha256": hashlib.sha256(data[:LIMIT]).hexdigest(),
            "signals": [k for k, r in SIGNALS.items() if re.search(r, text, re.I)],
        }
    return {**out, "status": "no-root-readme"}


def main():
    data = json.loads(Path("docs/survey.json").read_text())
    names = sorted(r["name"] for r in data["rows"])
    dest = Path("docs/readme-signals.json")
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for total, row in enumerate(pool.map(examine, names), 1):
            results.append(row)
            if total % 75 == 0 or total == len(names):
                status = Counter(d["status"] for d in results)
                signals = Counter(k for d in results for k in d.get("signals", []))
                print(total, status, flush=True)
                report = {
                    "observed": datetime.datetime.now(datetime.UTC).date().isoformat(),
                    "status": dict(status),
                    "signals": dict(signals.most_common()),
                    "rows": results,
                }
                dest.write_text(json.dumps(report, indent=2) + "\n")
                if status.get("429", 0) or (total == 75 and status.get("ok", 0) < 4):
                    raise SystemExit("Pause on unavailability")


if __name__ == "__main__":
    main()
