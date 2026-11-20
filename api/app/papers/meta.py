"""Paper metadata (year, term, exam type) guessed from the filename and the paper's text.

Plain regexes, so they work offline and are easy to reason about. The segmenter's LLM also
reads the cover page; ``merge`` decides which source wins (see ``app.papers.segment``).
"""

import re
from dataclasses import dataclass

EXAM_TYPES = ("quiz", "midterm", "final", "other")

_YEAR = re.compile(r"(?<!\d)(19[89]\d|20\d\d)(?!\d)")
# Two-digit years in filenames such as "final_f19.pdf" or "mt-s21": a season letter + 2 digits.
_SHORT_YEAR = re.compile(r"(?<![a-z0-9])(?:f|s|sp|fa|w|su)(\d\d)(?!\d)", re.IGNORECASE)

_EXAM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("midterm", re.compile(r"\bmid[\s_-]?(?:term|sem(?:ester)?)\b|\bmt\d?\b|\bmidterm", re.I)),
    ("final", re.compile(r"\bfinals?\b|\bfinal[\s_-]?exam|\bend[\s_-]?of[\s_-]?term\b", re.I)),
    ("quiz", re.compile(r"\bquiz(?:zes)?\b|\bclass[\s_-]?test\b|\bquiz\d", re.I)),
)

# Term name -> order within an academic year (used to order sittings).
_TERMS: tuple[tuple[str, int, re.Pattern[str]], ...] = (
    ("Winter", 1, re.compile(r"\bwinter\b|\bwi\d\d\b", re.I)),
    ("Spring", 2, re.compile(r"\bspring\b|\bsp\d\d\b", re.I)),
    ("Summer", 3, re.compile(r"\bsummer\b|\bsu\d\d\b", re.I)),
    ("Fall", 4, re.compile(r"\bfall\b|\bautumn\b|\bfa\d\d\b", re.I)),
)
_TERM_N = re.compile(r"\b(?:term|semester|sem|trimester)[\s_-]?([1-4])\b", re.I)

EXAM_ORDER = {"quiz": 0, "midterm": 1, "other": 2, "final": 3}


@dataclass(frozen=True)
class PaperMeta:
    year: int | None = None
    term: str | None = None
    exam_type: str | None = None


def _readable(name: str) -> str:
    # "final_2019-fall.pdf" -> "final 2019 fall": \b works across underscores this way.
    stem = re.sub(r"\.[a-z0-9]{2,5}$", "", name, flags=re.I)
    return re.sub(r"[_.]+", " ", stem)


def guess_year(text: str) -> int | None:
    years = [int(y) for y in _YEAR.findall(text)]
    if years:
        return years[0]
    short = _SHORT_YEAR.search(text)
    return 2000 + int(short.group(1)) if short else None


def guess_exam_type(text: str) -> str | None:
    for kind, pattern in _EXAM_PATTERNS:
        if pattern.search(text):
            return kind
    return None


def guess_term(text: str) -> str | None:
    for name, _order, pattern in _TERMS:
        if pattern.search(text):
            return name
    m = _TERM_N.search(text)
    return f"Term {m.group(1)}" if m else None


def guess(text: str) -> PaperMeta:
    return PaperMeta(year=guess_year(text), term=guess_term(text), exam_type=guess_exam_type(text))


def from_filename(filename: str) -> PaperMeta:
    return guess(_readable(filename))


def from_text(first_page: str) -> PaperMeta:
    # Only the top of the cover page: question text further down mentions years and
    # "final answers" too often.
    return guess(first_page[:600])


def clean_year(value: object) -> int | None:
    try:
        year = int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return None
    return year if 1950 <= year <= 2100 else None


def clean_exam_type(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip().lower().replace("-", "").replace(" ", "")
    if v in ("mid", "midterm", "midsemester", "midsem"):
        return "midterm"
    return v if v in EXAM_TYPES else None


def clean_term(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return guess_term(value) or value.strip()[:32]


def merge(*sources: PaperMeta) -> PaperMeta:
    """Field by field, the first source that has a value wins."""
    year = next((s.year for s in sources if s.year is not None), None)
    term = next((s.term for s in sources if s.term), None)
    exam_type = next((s.exam_type for s in sources if s.exam_type), None)
    return PaperMeta(year=year, term=term, exam_type=exam_type)


def term_order(term: str | None) -> int:
    """Order of a term within a year: 0 when unknown."""
    if not term:
        return 0
    for _name, order, pattern in _TERMS:
        if pattern.search(term):
            return order
    m = _TERM_N.search(term)
    return int(m.group(1)) if m else 0


def sitting_index(term: str | None, exam_type: str | None) -> int:
    """``PaperQuestion.term`` for the trends code: orders sittings inside one year, so a
    spring midterm comes before the spring final, which comes before the fall midterm."""
    return term_order(term) * 10 + EXAM_ORDER.get(exam_type or "other", 2)
