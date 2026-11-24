"""Ink: render a pad's strokes to a PNG and transcribe it with the vision model.

Strokes are ``{"points": [[x, y, pressure], ...], "color", "size"}`` with x/y normalised 0..1
to the pad. The frontend's pads are ``PAD_WIDTH`` (400) reference units wide and as tall as
the page (a pad is 0.36 of the page width), and ``size`` is in those units, so the renderer
rebuilds the pad at that size, crops to the ink and scales it for the model.

The transcription is cached by a hash of the strokes (``llm_cache``), so re-checking a pad
whose ink did not change costs nothing. Models without vision are skipped: the caller marks
the ink "not checked" instead of guessing.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

import pymupdf
from sqlalchemy.exc import IntegrityError

from app.ai.base import Usage, image_block, text_block
from app.ai.text import sha256_hex
from app.ai.tracking import TrackedLLM, record_usage
from app.models import LLMCacheEntry
from app.notecheck.hashing import has_ink, strokes_hash

log = logging.getLogger(__name__)

PAD_WIDTH = 400.0  # reference units, as in web/lib/strokes.ts
PAD_PAGE_RATIO = 0.36  # pad width / page width, as in the web PageRow
DEFAULT_PAGE = (612.0, 792.0)
CROP_MARGIN = 24.0
MAX_EDGE = 1400.0  # longest side sent to the model, in pixels
MAX_SCALE = 2.5
MIN_STROKE_WIDTH = 1.5
FALLBACK_RGB = (0.12, 0.16, 0.22)
INK_VERSION = "ink-v1"

INK_SYSTEM = (
    "You transcribe a student's handwritten study notes from an image into plain text.\n"
    "- The notes may mix Bangla (Bengali script) and English, even within one line. Write "
    "each word in the script it is written in. Do not translate and do not romanise.\n"
    "- Keep line breaks as in the image. Write maths in LaTeX between $...$ and keep symbols "
    "and numbers exactly as written, even if they look wrong.\n"
    "- Mark a word you cannot read as [?]. Never fix mistakes and never add words.\n"
    "- Describe a drawing in one short bracketed line, e.g. [Sketch: a normal curve].\n"
    "Output only the transcription."
)
INK_INSTRUCTION = "Transcribe these handwritten notes."


def pad_size(page_width: float | None, page_height: float | None) -> tuple[float, float]:
    """The pad's size in reference units for a page of the given size."""
    pw, ph = page_width or DEFAULT_PAGE[0], page_height or DEFAULT_PAGE[1]
    if pw <= 0 or ph <= 0:
        pw, ph = DEFAULT_PAGE
    return PAD_WIDTH, PAD_WIDTH * (ph / pw) / PAD_PAGE_RATIO


_HEX = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def _rgb(color: str) -> tuple[float, float, float]:
    m = _HEX.match(color.strip())
    if not m:
        return FALLBACK_RGB
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    # Near-white ink (a dark-theme colour) would vanish on the white page.
    if 0.299 * r + 0.587 * g + 0.114 * b > 0.85:
        return FALLBACK_RGB
    return (r, g, b)


def render_strokes_png(
    strokes: list[dict[str, Any]], *, pad: tuple[float, float] | None = None
) -> bytes | None:
    """The ink as a PNG (on white, cropped to the ink), or None if there is none."""
    pad_w, pad_h = pad or pad_size(None, None)
    drawn: list[tuple[list[tuple[float, float]], float, tuple[float, float, float]]] = []
    for s in strokes:
        pts = [(float(p[0]) * pad_w, float(p[1]) * pad_h) for p in s.get("points", []) if p]
        if not pts:
            continue
        width = max(MIN_STROKE_WIDTH, float(s.get("size", 3.0)))
        drawn.append((pts, width, _rgb(str(s.get("color", "")))))
    if not drawn:
        return None

    xs = [x for pts, _, _ in drawn for x, _ in pts]
    ys = [y for pts, _, _ in drawn for _, y in pts]
    widest = max(w for _, w, _ in drawn)
    x0, y0 = min(xs) - CROP_MARGIN - widest, min(ys) - CROP_MARGIN - widest
    x1, y1 = max(xs) + CROP_MARGIN + widest, max(ys) + CROP_MARGIN + widest
    width, height = max(x1 - x0, 64.0), max(y1 - y0, 64.0)

    doc = pymupdf.open()
    try:
        page = doc.new_page(width=width, height=height)
        shape = page.new_shape()
        for pts, w, rgb in drawn:
            shifted = [pymupdf.Point(x - x0, y - y0) for x, y in pts]
            if len(shifted) == 1:
                shape.draw_circle(shifted[0], max(w / 2, 0.75))
                shape.finish(color=rgb, fill=rgb, width=0)
            else:
                shape.draw_polyline(shifted)
                shape.finish(color=rgb, fill=None, width=w, lineCap=1, lineJoin=1, closePath=False)
        shape.commit()
        scale = min(MAX_SCALE, MAX_EDGE / max(width, height))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()


@dataclass
class InkResult:
    #: "ok": ``text`` is the transcription. "unsupported": the model has no vision.
    #: "unreadable": there is no ink, or the model returned nothing legible.
    status: str
    text: str = ""
    cached: bool = False


def _cache_key(strokes: list[dict[str, Any]], model: str, pad: tuple[float, float]) -> str:
    aspect = f"{pad[1] / pad[0]:.3f}"
    return sha256_hex("ink_ocr", INK_VERSION, model, aspect, strokes_hash(strokes))


def transcribe_ink(
    llm: TrackedLLM,
    strokes: list[dict[str, Any]],
    *,
    pad: tuple[float, float] | None = None,
    max_tokens: int = 2048,
) -> InkResult:
    """Transcribe the ink with the fast vision model. ``llm`` should have purpose ``ink_ocr``.

    No database transaction is held across the model call (``TrackedLLM`` uses its own short
    ones). The result is cached under a hash of the strokes.
    """
    if not has_ink(strokes):
        return InkResult("unreadable")
    if not llm.supports_vision:
        return InkResult("unsupported")
    pad = pad or pad_size(None, None)
    model = llm.model_for("fast")
    key = _cache_key(strokes, model, pad)
    with llm.factory() as session:
        entry = session.get(LLMCacheEntry, key)
        cached = str(entry.result.get("text", "")) if entry is not None else None
    if cached is not None:
        record_usage(
            llm.factory,
            Usage(model=model, provider=getattr(llm.llm, "provider", "unknown"), cache_hit=True),
            purpose=llm.purpose,
            course_id=llm.course_id,
            document_id=llm.document_id,
            job_id=llm.job_id,
        )
        return InkResult("ok" if cached.strip() else "unreadable", cached.strip(), cached=True)

    png = render_strokes_png(strokes, pad=pad)
    if png is None:
        return InkResult("unreadable")
    result = llm.generate(
        system=INK_SYSTEM,
        prompt=[image_block(png), text_block(INK_INSTRUCTION)],
        tier="fast",
        max_tokens=max_tokens,
    )
    text = result.text.strip()
    if text:  # an empty answer is not worth remembering
        _store(llm, key, model, text)
    return InkResult("ok" if text else "unreadable", text)


def _store(llm: TrackedLLM, key: str, model: str, text: str) -> None:
    with llm.factory() as session:
        session.add(LLMCacheEntry(key=key, purpose=llm.purpose, model=model, result={"text": text}))
        try:
            session.commit()
        except IntegrityError:  # stored concurrently
            session.rollback()
