"""Coverage checker: proves which slides the study notes use, and names every one they don't.

This is set arithmetic in code, never an LLM's opinion of its own output. Every slide of the
course's slide decks ends up in exactly one bucket:

- ``cited``: at least one note point cites it.
- ``skipped``: not cited, but the model said why it has nothing to revise (e.g. a title or
  agenda slide). Shown to the student with the reason; not counted as covered.
- ``no_text``: not cited, and no text was extracted (a blank slide, or an image-only slide
  that could not be OCR'd). Listed, because "image-only" can still mean real content.
- ``missing``: everything else, a silent gap. The proof claim is that this list is empty.

``percent_cited`` is cited / slides with text. Coverage is recomputed from the current
slides on every call, so slides added after the notes were generated show up as missing.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SlideInfo:
    id: uuid.UUID
    document_id: uuid.UUID
    number: int
    title: str | None
    has_text: bool


@dataclass(frozen=True)
class SlideGap:
    slide: SlideInfo
    reason: str | None = None


@dataclass
class CoverageReport:
    generated: bool
    total_slides: int
    cited: list[SlideInfo] = field(default_factory=list)
    skipped: list[SlideGap] = field(default_factory=list)
    no_text: list[SlideGap] = field(default_factory=list)
    missing: list[SlideGap] = field(default_factory=list)
    invalid_citations_dropped: int = 0

    @property
    def slides_with_text(self) -> int:
        return self.total_slides - len(self.no_text)

    @property
    def percent_cited(self) -> float:
        if self.slides_with_text == 0:
            return 100.0 if self.generated else 0.0
        return round(100.0 * len(self.cited) / self.slides_with_text, 2)

    @property
    def complete(self) -> bool:
        """Notes exist and no slide was skipped silently."""
        return self.generated and not self.missing


def check_coverage(
    slides: Iterable[SlideInfo],
    cited_ids: Iterable[uuid.UUID],
    skip_reasons: dict[uuid.UUID, str],
    *,
    generated: bool,
    invalid_citations_dropped: int = 0,
) -> CoverageReport:
    """Bucket ``slides`` (in display order). Ids not among ``slides`` are ignored."""
    cited_set = set(cited_ids)
    report = CoverageReport(
        generated=generated, total_slides=0, invalid_citations_dropped=invalid_citations_dropped
    )
    for slide in slides:
        report.total_slides += 1
        if slide.id in cited_set:
            report.cited.append(slide)
        elif slide.id in skip_reasons:
            report.skipped.append(SlideGap(slide, skip_reasons[slide.id]))
        elif not slide.has_text:
            report.no_text.append(SlideGap(slide, "no text could be extracted"))
        else:
            report.missing.append(SlideGap(slide))
    return report
