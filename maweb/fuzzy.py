"""Typo-tolerant search on top of Music Assistant's own (exact) search.

MA only finds names that contain what was typed, so "winter wonderlad" finds
nothing. When that happens we also search for each word and for the start of
each word ("winter", "wonderlad", "wint", "wond"), pool the results, and keep
the ones whose names are close to what was typed, best first.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

MIN_WORD = 3        # shorter words are too common to search for on their own
PREFIX_LEN = 4      # "wonderlad" -> "wond": survives a typo late in the word
MAX_QUERIES = 6     # extra MA searches per user search, at most
THRESHOLD = 0.75    # how close a name must be to count as a match


def normalize(text: str) -> str:
    """Lowercase, strip accents and punctuation: "Beyoncé!" -> "beyonce"."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^\w\s]", " ", text.lower()).strip()


def words(text: str) -> list[str]:
    return normalize(text).split()


def fallback_queries(query: str) -> list[str]:
    """Extra, looser searches to run when the exact one finds nothing close."""
    out: list[str] = []
    ws = words(query)
    for w in ws:
        if len(w) >= MIN_WORD and len(ws) > 1:
            out.append(w)
    for w in ws:
        if len(w) > PREFIX_LEN:
            out.append(w[:PREFIX_LEN])
    # keep order, drop duplicates and the original query
    seen = {normalize(query)}
    unique = [q for q in out if not (q in seen or seen.add(q))]
    return unique[:MAX_QUERIES]


def _ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio()


def score(query: str, item: dict[str, Any]) -> float:
    """1.0 for names containing the query; otherwise how well its words match."""
    q = normalize(query)
    name = normalize(item.get("name", ""))
    artist = normalize((item.get("subtitle") or "").split("·")[0])
    if not q:
        return 0.0
    if q in name:
        return 1.0 + (0.5 if name == q or name.startswith(q) else 0.0)
    if q in f"{name} {artist}" or q in f"{artist} {name}":
        return 0.95
    # Each typed word is matched to its closest word in the name/artist.
    targets = (name + " " + artist).split()
    if not targets:
        return 0.0
    per_word = []
    for w in q.split():
        best = max(_ratio(w, t) for t in targets)
        # a typed word that is the start of a real word ("wonder") counts fully
        if any(t.startswith(w) for t in targets if len(w) >= MIN_WORD):
            best = 1.0
        per_word.append(best)
    word_score = sum(per_word) / len(per_word)
    whole = max(_ratio(q, name), _ratio(q, f"{name} {artist}".strip()))
    return max(word_score, whole) * 0.94  # always below a real "contains" match


def needs_fallback(query: str, sections: dict[str, list[dict[str, Any]]]) -> bool:
    """True when nothing found so far really contains what was typed."""
    return not any(score(query, i) >= 0.95 for items in sections.values() for i in items)


def rank(query: str, items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Drop duplicates and poor matches; best first, ties kept in MA's order."""
    seen: set[str] = set()
    scored = []
    for pos, item in enumerate(items):
        key = item.get("uri") or f"{item.get('provider')}/{item.get('item_id')}"
        if key in seen:
            continue
        seen.add(key)
        s = score(query, item)
        if s >= THRESHOLD:
            scored.append((-s, pos, item))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [item for _, _, item in scored[:limit]]
