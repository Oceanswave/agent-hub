"""Build a reproducible shortlist from GitHub's public repository search.

Run manually. Reads public metadata only. Never checks out code or runs search
results. Descriptions are used for triage but are not included in the output.
"""

import collections
import datetime
import json
import re
import subprocess
from pathlib import Path

QUERIES = {
    "gateway": '"MCP gateway" in:name,description',
    "aggregator": '"MCP" "aggregator" in:name,description',
    "skills": '"skills" "sync" "agents" in:name,description',
    "config": '"MCP" "sync" "Codex" in:name,description',
    "code": '"code mode" "MCP" in:name,description',
    "search": '"tool search" "MCP" in:name,description',
    "skills-mcp": '"skills" "MCP server" "skills" in:description',
}
LABELS = {
    "sync": r"sync|watch|mirror|propagat",
    "search": r"search|discover|semantic|defer|lazy|retriev|progressive",
    "gateway": r"aggregat|gateway|proxy|multiplex|unif",
    "skills": r"\bskills?\b",
    "code mode": r"code.?mode|sandbox|execut\w* code",
    "policy": r"auth|polic|permiss|access|security|secure|credential|secret|guardrail",
    "observability": r"audit|logg|metric|observab|trac(e|ing)|monitor",
}


def query(term):
    cmd = [
        "gh",
        "api",
        "-X",
        "GET",
        "search/repositories",
        "-f",
        "q=" + term + " is:public archived:false fork:false",
        "-f",
        "sort=stars",
        "-f",
        "order=desc",
        "-f",
        "per_page=100",
    ]
    return json.loads(subprocess.check_output(cmd, timeout=60))


def main():
    repos = {}
    results = {}
    for group, term in QUERIES.items():
        body = query(term)
        results[group] = {
            "matches": body["total_count"],
            "sample": len(body["items"]),
            "partial": body.get("incomplete_results", False),
        }
        for entry in body["items"]:
            name = entry["full_name"]
            if entry["private"] or not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
                continue
            desc = entry.get("description") or ""
            row = repos.setdefault(
                name,
                {
                    "name": name,
                    "stars": entry["stargazers_count"],
                    "license": (entry.get("license") or {}).get("spdx_id"),
                    "signals": [
                        key
                        for key, pattern in LABELS.items()
                        if re.search(pattern, desc, re.I)
                    ],
                    "cohorts": [],
                },
            )
            row["cohorts"].append(group)
    counts = collections.Counter(t for r in repos.values() for t in r["signals"])
    data = {
        "observed": datetime.datetime.now(datetime.UTC).date().isoformat(),
        "queries": results,
        "distinct": len(repos),
        "description_signals": dict(counts),
        "rows": sorted(repos.values(), key=lambda r: (-r["stars"], r["name"])),
    }
    print(json.dumps({k: v for k, v in data.items() if k != "rows"}, indent=2))
    target = Path("docs") / "survey.json"
    target.write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
