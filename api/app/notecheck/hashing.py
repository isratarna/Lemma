"""Content hashes of margin pads, used to detect stale feedback and to cache ink OCR."""

import hashlib
import json
from typing import Any


def _digest(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def strokes_hash(strokes: list[dict[str, Any]]) -> str:
    """Hash of the ink alone (the cache key of the handwriting transcription)."""
    return _digest({"strokes": strokes})


def note_hash(text: str, strokes: list[dict[str, Any]]) -> str:
    """Hash of the pad's text and strokes. Feedback is stale once the pad's hash differs."""
    return _digest({"text": text, "strokes": strokes})


def has_ink(strokes: list[dict[str, Any]]) -> bool:
    return any(s.get("points") for s in strokes)


def is_empty(text: str, strokes: list[dict[str, Any]]) -> bool:
    return not text.strip() and not has_ink(strokes)
