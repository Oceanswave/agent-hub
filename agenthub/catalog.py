"""Build private catalog metadata and open verified, bounded skill pages on demand."""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from pathlib import Path

import yaml

from .sources import slug
from .storage import digest, read_member, safe_string

PAGE = 6000
FILES = 32
METHODS = 20


def portable(raw):
    """Remove tool pre-approvals. Do not copy arbitrary front matter between clients."""
    if not raw.startswith(b"---"):
        return raw
    m = re.match(rb"\A---[ \t]*\r?\n(.*?)^---[ \t]*\r?$", raw, re.S | re.M)
    if not m or len(m.group(1)) > 32768:
        raise ValueError("Check skill header")
    data = yaml.safe_load(m.group(1))
    if not isinstance(data, dict):
        raise ValueError("Invalid skill metadata")
    out = {
        key: v
        for key, v in data.items()
        if key in {"name", "description", "license", "compatibility"}
        and isinstance(v, str)
        and safe_string(" ".join(v.split()), 2048)
    }
    return (
        b"---\n"
        + yaml.safe_dump(out, allow_unicode=True, sort_keys=True, width=4096).encode()
        + b"---"
        + raw[m.end() :]
    )


def read_text(package, name):
    data = read_member(package, name)
    return portable(data) if name == "SKILL.md" else data


def package_info(pkg):
    base = pkg.path
    result = {
        "name": base.name,
        "description": "Open the skill in the original client.",
        "hashes": {},
        "omitted": 0,
    }
    if pkg.restricted:
        return result
    for name in pkg.members:
        try:
            raw = read_text(base, name)
            if name == "SKILL.md":
                if raw.startswith(b"---"):
                    header = yaml.safe_load(raw.split(b"\n---", 1)[0][4:])
                    if isinstance(header, dict):
                        title = header.get("name")
                        if safe_string(title, 100) and slug(title):
                            result["name"] = title
                        desc = " ".join(header.get("description", "").split())
                        if safe_string(desc, 2048):
                            result["description"] = desc[:520]
                else:
                    result["description"] = "Local workflow. Open for instructions."
                if not raw.strip():
                    raise ValueError("Empty skill")
            result["hashes"][name] = hashlib.sha256(raw).hexdigest()
        except (OSError, ValueError, TypeError, IndexError, yaml.YAMLError):
            result["omitted"] += 1
    if "SKILL.md" not in result["hashes"]:
        result["hashes"] = {}
    return result


def skill_cards(settings, packages, old_cache):
    cache = {}
    versions = defaultdict(list)
    for pkg in packages:
        location = str(pkg.path)
        source = digest([pkg.signature, pkg.restricted])
        note = old_cache.get(location, {})
        if note.get("signature") != source:
            note = {"signature": source, **package_info(pkg)}
        key = slug(note["name"])
        if not key or key in settings.ignore:
            continue
        cache[location] = note
        versions[key].append((pkg, note))
    cards = []
    for key, bundle in sorted(versions.items()):
        groups = defaultdict(list)
        for pkg, info in bundle:
            groups[digest(info["hashes"]) if info["hashes"] else str(pkg.path)].append(
                (pkg, info)
            )
        for group in groups.values():
            group.sort(key=lambda v: str(v[0].path))
            pkg, info = group[0]
            labels = sorted(set().union(*(x[0].labels for x in group)))
            preferred = settings.prefer.get(key)
            readable = bool(info["hashes"])
            kind = "skill" if readable else "reference"
            # Paths are stable through edits. Identical copies collapse into one
            # choice, while conflicting packages have different IDs.
            suffix = digest(str(pkg.path))[:12]
            card = dict(
                id=kind + ":" + key + "@" + suffix,
                name=info["name"],
                kind=kind,
                source=" · ".join(labels),
                description=info["description"],
                native=not readable,
                status="Local" if readable else "Native only",
                preferred=preferred in labels,
                sources=labels,
                alternatives=len(groups) - 1,
            )
            if readable:
                card.update(
                    location=str(pkg.path),
                    hashes=info["hashes"],
                    omitted=info["omitted"],
                )
            cards.append(card)
    return cache, cards


def connector_cards(plan):
    groups = defaultdict(list)
    for r in plan.connectors:
        groups[slug(r["name"])].append(r)
    for key, entries in sorted(groups.items()):
        clients = sorted({r["client"] for r in entries})
        by_method = defaultdict(set)
        routes = []
        for row in sorted(entries, key=lambda e: (e["client"], e["origin"])):
            record = {k: row[k] for k in ("client", "status", "transport", "origin")}
            if row["methods"] and row["origin"] in {"project", "plugin", "settings"}:
                record["listing"] = "Configured names only"
            if record not in routes:
                routes.append(record)
            for method in row["methods"]:
                by_method[method].add(row["client"])
        methods = sorted(by_method)
        health = {r["status"] for r in routes}
        status = (
            "Disabled"
            if health == {"disabled"}
            else (
                "Check connection"
                if health <= {"offline", "requires sign-in", "disabled"}
                else "Native connector"
            )
        )
        label = entries[0]["name"]
        stamp = digest(
            sorted(v for (_, n, _), v in plan.signatures.items() if n == key)
        )
        yield dict(
            id="connector:" + key,
            name=label,
            kind="connector",
            source=" · ".join(clients),
            sources=clients,
            routes=routes,
            native=True,
            status=status,
            registration=stamp,
            description=label
            + ". Use the owning app with its existing permissions and approvals.",
            methods=methods,
            method_clients={k: sorted(by_method[k]) for k in methods},
            keywords=" ".join(methods),
        )


def compile_index(settings, inputs, previous):
    cache, cards = skill_cards(settings, inputs.packages, previous.get("cache", {}))
    cards.extend(connector_cards(inputs.registry))
    cards.extend(inputs.registry.routed)
    counts = dict(Counter(r["kind"] for r in cards))
    return {
        "cards": cards,
        "cache": cache,
        "counts": counts,
        "issues": inputs.issues,
        "shared": {},
        "base": "local",
        "method_count": sum(len(c.get("methods", [])) for c in cards),
    }


def open_private(row, path, offset):
    hashes = row["hashes"]
    if path not in hashes:
        raise ValueError("Use a filename from the skill's file list")
    base = Path(row["location"])
    data = read_text(base, path)
    if hashlib.sha256(data).hexdigest() != hashes[path]:
        raise ValueError("The skill changed. Retry search.")
    text = data.decode()
    start = max(0, offset)
    stop = start + PAGE
    out = {
        "id": row["id"],
        "source": row["source"],
        "text": text[start:stop],
        "sha256": hashes[path],
        "path": path,
        "next_offset": stop if stop < len(text) else None,
    }
    if path == "SKILL.md" and not start:
        out["files"] = sorted(hashes)[:FILES]
        out["total_files"] = len(hashes)
        if len(hashes) > FILES:
            out["more_files"] = {"id": row["id"], "path": "@files", "offset": FILES}
        if row["omitted"]:
            out["omitted"] = row["omitted"]
    return out
