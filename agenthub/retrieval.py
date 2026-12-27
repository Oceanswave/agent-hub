"""Local fallback for names and descriptions. No prompts or query text leave the process."""

from __future__ import annotations

import math
from collections import Counter
from functools import lru_cache


def nearby(a, b):
    """At most one insertion, deletion, substitution or adjacent transposition."""
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(b) > len(a):
        return a[i:] == b[i + 1 :]
    return (
        a[i + 1 :] == b[i + 1 :]
        or i + 1 < len(a)
        and a[i : i + 2] == b[i : i + 2][::-1]
        and a[i + 2 :] == b[i + 2 :]
    )


@lru_cache(maxsize=6144)
def document(name, source, keywords, description):
    # Weight repeated tokens by field importance, not by character count.
    terms = Counter(
        (
            (name + " ") * 3 + (source + " ") * 2 + (keywords + " ") * 2 + description
        ).split()
    )
    return (
        terms,
        sum(terms.values()),
        frozenset((name + " " + source + " " + keywords).split()),
    )


def fallback(candidates, words):
    """BM25 on field-weighted terms, with an optional correction for a title or tag."""
    if not words or not candidates:
        return []
    entries = [(row, document(*fields)) for row, fields in candidates]
    count = len(entries)
    frequencies = Counter()
    vocabulary = set()
    average = max(1, sum(d[1] for _, d in entries) / count)
    for _, (terms, _, title) in entries:
        frequencies.update(terms.keys())
        vocabulary.update(title)
    substitutions = {}
    for word in words:
        if len(word) < 5 or word in vocabulary:
            continue
        hits = sorted(
            (v for v in vocabulary if v[:1] == word[:1] and nearby(word, v)),
            key=lambda v: (-frequencies[v], v),
        )
        if len(hits) == 1:
            substitutions[word] = hits[0]
    results = []
    for row, (terms, length, _) in entries:
        score = 0.0
        hits = 0
        corrected = False
        for word in words:
            key = word if word in terms else substitutions.get(word)
            if key is None or key not in terms:
                continue
            hits += 1
            corrected |= word != key
            n = frequencies[key]
            idf = math.log(1 + (count - n + 0.5) / (n + 0.5))
            freq = terms[key]
            score += idf * freq * 2.2 / (freq + 1.2 * (0.25 + 0.75 * length / average))
        if hits >= max(1, math.ceil(len(words) / 2)):
            results.append((score, dict(row, approximate=corrected)))
    return results
