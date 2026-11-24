"""Pure metric helpers: edit distance, character error rate, intervals, judgement parsing."""

import math
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

_SPACE = re.compile(r"\s+")


def normalise_text(text: str) -> str:
    """NFKC, collapse whitespace, strip. Applied to both sides before comparing."""
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", text)).strip()


def edit_distance(a: Sequence[str] | str, b: Sequence[str] | str) -> int:
    """Levenshtein distance (insert, delete, substitute; each cost 1)."""
    # Strip the common prefix and suffix: scans of mostly-right text cost almost nothing.
    start = 0
    while start < len(a) and start < len(b) and a[start] == b[start]:
        start += 1
    end_a, end_b = len(a), len(b)
    while end_a > start and end_b > start and a[end_a - 1] == b[end_b - 1]:
        end_a -= 1
        end_b -= 1
    a, b = a[start:end_a], b[start:end_b]
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


@dataclass(frozen=True)
class CerResult:
    edits: int
    ref_chars: int
    hyp_chars: int

    @property
    def cer(self) -> float:
        """Edits per reference character (can exceed 1 when the hypothesis is much longer)."""
        if self.ref_chars == 0:
            return 0.0 if self.hyp_chars == 0 else 1.0
        return self.edits / self.ref_chars


def character_error_rate(reference: str, hypothesis: str) -> CerResult:
    ref, hyp = normalise_text(reference), normalise_text(hypothesis)
    return CerResult(edit_distance(ref, hyp), len(ref), len(hyp))


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion (0..1). (0, 1) when n is 0."""
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def pct(value: float) -> float:
    """A 0..1 ratio as a percentage rounded to one decimal."""
    return round(100.0 * value, 1)


def ratio(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


_YES = {"y", "yes", "1", "true", "t", "supports", "correct"}
_NO = {"n", "no", "0", "false", "f", "unsupported", "wrong"}
_PARTIAL = {"p", "partial", "half", "0.5", "maybe"}


def parse_judgement(raw: str | None) -> float | None:
    """A hand judgement as credit: y -> 1, p -> 0.5, n -> 0. Blank or unknown -> None
    (not judged). Raises nothing, so one typo cannot lose the whole file: see
    ``unrecognised`` in the citation scorer."""
    value = (raw or "").strip().lower()
    if not value:
        return None
    if value in _YES:
        return 1.0
    if value in _NO:
        return 0.0
    if value in _PARTIAL:
        return 0.5
    return None


def is_blank(raw: str | None) -> bool:
    return not (raw or "").strip()


def mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0
