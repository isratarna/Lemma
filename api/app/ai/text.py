"""Small text utilities shared by BM25, the local embedder and FakeLLM."""

import hashlib
import re
from collections import Counter

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

STOPWORDS = frozenset(
    [
        "a",
        "about",
        "above",
        "after",
        "again",
        "against",
        "all",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "because",
        "been",
        "before",
        "being",
        "below",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "down",
        "during",
        "each",
        "few",
        "for",
        "from",
        "further",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "herself",
        "him",
        "himself",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "itself",
        "just",
        "me",
        "more",
        "most",
        "my",
        "myself",
        "no",
        "nor",
        "not",
        "now",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "ours",
        "ourselves",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "theirs",
        "them",
        "themselves",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
        "also",
        "may",
        "might",
        "must",
        "shall",
        "let",
        "lets",
        "get",
        "got",
        "use",
        "used",
        "using",
        "one",
        "two",
        "three",
        "via",
        "per",
        "e",
        "g",
        "ie",
        "eg",
        "etc",
        "slide",
        "slides",
        "lecture",
        "page",
    ]
)


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens (letters/digits), stopwords kept."""
    return _TOKEN_RE.findall(text.lower())


def content_tokens(text: str) -> list[str]:
    """Tokens minus stopwords and 1-char tokens; used for BM25 and keyword extraction."""
    return [t for t in tokenize(text) if len(t) > 1 and t not in STOPWORDS]


def keywords(text: str, n: int = 12) -> list[str]:
    """Most frequent content words (ties broken by first appearance), letters only."""
    tokens = [t for t in content_tokens(text) if t.isalpha() and len(t) >= 3]
    counts = Counter(tokens)
    first: dict[str, int] = {}
    for i, t in enumerate(tokens):
        first.setdefault(t, i)
    return sorted(counts, key=lambda t: (-counts[t], first[t]))[:n]


def sha256_hex(*parts: str | bytes) -> str:
    h = hashlib.sha256()
    for part in parts:
        data = part.encode("utf-8") if isinstance(part, str) else part
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return h.hexdigest()


def stable_hash(token: str) -> int:
    """Process-independent 64-bit hash (``hash()`` is salted per process)."""
    return int.from_bytes(hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest(), "big")


def snippet(text: str, query_terms: set[str], width: int = 220) -> str:
    """A window of ``text`` around the first query term match, whitespace-collapsed."""
    flat = " ".join(text.split())
    if len(flat) <= width:
        return flat
    lower = flat.lower()
    pos = -1
    for term in sorted(query_terms, key=len, reverse=True):
        m = re.search(rf"\b{re.escape(term)}", lower)
        if m and (pos == -1 or m.start() < pos):
            pos = m.start()
    if pos == -1:
        return flat[:width].rstrip() + "…"
    start = max(0, pos - width // 3)
    end = min(len(flat), start + width)
    start = max(0, end - width)
    out = flat[start:end].strip()
    return ("…" if start > 0 else "") + out + ("…" if end < len(flat) else "")
