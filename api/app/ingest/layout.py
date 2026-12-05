"""Per-page layout analysis with PyMuPDF: text blocks, images, drawings, slide regions.

Some decks (e.g. MIT 6.041) print several slides per PDF page in a grid. ``analyse_page``
finds them, most reliable signal first:

1. **frames**: two or more drawn rectangles (slide borders or backgrounds) of similar size,
   not overlapping, that together hold most of the page's text.
2. **whitespace**: a regular grid found from wide empty gutters between text/image boxes
   (XY projection). Accepted only when it looks like a real grid: at least 2x2 with aligned
   rows, or a 1-row/1-column split where every cell starts with its own title line. This
   keeps two-column single slides from being split.
3. **page**: otherwise the whole page is one slide.

Coordinates in the output are normalised to 0..1 with the origin at the top-left.
"""

import itertools
import statistics
from dataclasses import dataclass, field
from typing import Any

import pymupdf

HEADER_FOOTER_BAND = 0.06  # top/bottom page fraction ignored when looking for gutters
MIN_GAP_X = 0.04
MIN_GAP_Y = 0.03
ALIGN_TOL = 0.05


@dataclass
class Line:
    text: str
    size: float
    bbox: tuple[float, float, float, float]


@dataclass
class Block:
    bbox: tuple[float, float, float, float]
    text: str
    size: float
    lines: list[Line]

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) / 2, (y0 + y1) / 2


@dataclass
class Region:
    rect: pymupdf.Rect
    blocks: list[Block] = field(default_factory=list)
    graphics: int = 0  # images + vector drawings overlapping the region

    @property
    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks).strip()

    @property
    def title(self) -> str | None:
        return pick_title(self.blocks, self.rect)


@dataclass
class PageLayout:
    width: float
    height: float
    blocks: list[Block]
    image_rects: list[pymupdf.Rect]
    drawing_rects: list[pymupdf.Rect]
    regions: list[Region]
    method: str  # "page" | "frames" | "whitespace"

    def norm(self, rect: pymupdf.Rect) -> list[float]:
        return [
            round(max(0.0, min(1.0, rect.x0 / self.width)), 4),
            round(max(0.0, min(1.0, rect.y0 / self.height)), 4),
            round(max(0.0, min(1.0, rect.x1 / self.width)), 4),
            round(max(0.0, min(1.0, rect.y1 / self.height)), 4),
        ]

    def blocks_json(self) -> list[dict[str, Any]]:
        return [
            {"bbox": self.norm(pymupdf.Rect(b.bbox)), "text": b.text, "size": round(b.size, 2)}
            for b in self.blocks
        ]


# -- extraction ------------------------------------------------------------------------


def extract_blocks(page: pymupdf.Page, *, clip: pymupdf.Rect | None = None) -> list[Block]:
    data = page.get_text("dict", clip=clip, sort=True)
    blocks: list[Block] = []
    for b in data.get("blocks", []):
        if b.get("type") != 0:
            continue
        lines: list[Line] = []
        for ln in b.get("lines", []):
            spans = ln.get("spans", [])
            text = "".join(s.get("text", "") for s in spans).strip()
            if not text:
                continue
            size = max((s.get("size", 0.0) for s in spans), default=0.0)
            lines.append(Line(text=text, size=size, bbox=tuple(ln["bbox"])))
        if not lines:
            continue
        blocks.append(
            Block(
                bbox=tuple(b["bbox"]),
                text="\n".join(ln.text for ln in lines),
                size=max(ln.size for ln in lines),
                lines=lines,
            )
        )
    return blocks


def _image_rects(page: pymupdf.Page) -> list[pymupdf.Rect]:
    out = []
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page.rect
        if not r.is_empty and r.get_area() > 4:
            out.append(r)
    return out


def _drawing_rects(d: dict[str, Any]) -> list[pymupdf.Rect]:
    items = d.get("items") or []
    kinds = {it[0] for it in items}
    # PDFs often pack a whole grid of slide borders into one drawing path of `re` items.
    if items and kinds <= {"re", "qu"}:
        out: list[pymupdf.Rect] = []
        for it in items:
            out.append(pymupdf.Rect(it[1]) if it[0] == "re" else pymupdf.Quad(it[1]).rect)
        return out
    if _is_rect_path(d):
        return [pymupdf.Rect(d["rect"])]
    return []


def _line_center(ln: Line) -> tuple[float, float]:
    x0, y0, x1, y1 = ln.bbox
    return (x0 + x1) / 2, (y0 + y1) / 2


# -- helpers ---------------------------------------------------------------------------


def _is_rect_path(d: dict[str, Any]) -> bool:
    items = d.get("items") or []
    kinds = {it[0] for it in items}
    if "re" in kinds or "qu" in kinds:
        return len(items) <= 4
    return kinds == {"l"} and len(items) <= 5


def _overlap(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    inter = a & b
    if inter.is_empty:
        return 0.0
    return inter.get_area() / max(1e-6, min(a.get_area(), b.get_area()))


def _inside(point: tuple[float, float], r: pymupdf.Rect) -> bool:
    return r.x0 <= point[0] <= r.x1 and r.y0 <= point[1] <= r.y1


def _reading_order(rects: list[pymupdf.Rect], height: float) -> list[pymupdf.Rect]:
    """Row-major: cluster by top edge, then left to right."""
    rows: list[list[pymupdf.Rect]] = []
    for r in sorted(rects, key=lambda r: r.y0):
        if rows and abs(rows[-1][0].y0 - r.y0) <= ALIGN_TOL * height:
            rows[-1].append(r)
        else:
            rows.append([r])
    return [r for row in rows for r in sorted(row, key=lambda r: r.x0)]


def _is_title_line(ln: Line) -> bool:
    text = ln.text.strip()
    return sum(ch.isalnum() for ch in text) >= 2 and len(text) >= 3


def pick_title(blocks: list[Block], rect: pymupdf.Rect) -> str | None:
    lines = [ln for b in blocks for ln in b.lines]
    if not lines:
        return None
    ordered = sorted(lines, key=lambda ln: (round(ln.bbox[1], 1), ln.bbox[0]))
    meaningful = [ln for ln in ordered if _is_title_line(ln)] or ordered
    top_y = meaningful[0].bbox[1]
    top_band = min(rect.y0 + 0.4 * rect.height, top_y + 0.12 * rect.height)
    candidates = [ln for ln in meaningful if ln.bbox[1] <= top_band] or meaningful[:1]
    median = statistics.median(ln.size for ln in lines)
    best = max(candidates, key=lambda ln: (ln.size, -ln.bbox[1]))
    chosen = best if best.size >= 1.1 * median else candidates[0]
    return chosen.text[:200]


def _has_title(lines: list[Line]) -> bool:
    ordered = sorted(lines, key=lambda ln: ln.bbox[1])
    if len(ordered) < 2:
        return False
    median = statistics.median(ln.size for ln in ordered)
    return ordered[0].size >= 1.15 * median


def _gaps(
    intervals: list[tuple[float, float]], lo: float, hi: float, min_gap: float
) -> list[tuple[float, float]]:
    """Empty stretches of at least ``min_gap`` strictly inside [lo, hi]."""
    gaps: list[tuple[float, float]] = []
    cursor = lo
    for a, b in sorted(intervals):
        if a - cursor >= min_gap and cursor > lo:
            gaps.append((cursor, a))
        cursor = max(cursor, b)
    return gaps


def _split(lo: float, hi: float, gaps: list[tuple[float, float]]) -> list[tuple[float, float]]:
    cuts = [lo, *[(a + b) / 2 for a, b in gaps], hi]
    return list(itertools.pairwise(cuts))


# -- region detection ------------------------------------------------------------------


def _frame_regions(
    page: pymupdf.Page, drawings: list[dict[str, Any]], blocks: list[Block]
) -> list[pymupdf.Rect] | None:
    w, h = page.rect.width, page.rect.height
    area = w * h
    cands = []
    for d in drawings:
        for r in _drawing_rects(d):
            big_enough = r.width >= 0.25 * w and r.height >= 0.15 * h
            if big_enough and r.get_area() <= 0.7 * area:
                cands.append(r)
    accepted: list[pymupdf.Rect] = []
    for r in sorted(cands, key=lambda r: r.get_area(), reverse=True):
        if any(_overlap(r, a) > 0.85 for a in accepted):
            continue  # duplicate (e.g. fill + stroke) or nested decoration
        accepted.append(r)
    if len(accepted) < 2:
        return None
    for i, a in enumerate(accepted):
        for b in accepted[i + 1 :]:
            if _overlap(a, b) > 0.1:
                return None
    areas = [r.get_area() for r in accepted]
    if max(areas) / min(areas) > 2.0:
        return None
    lines = [ln for b in blocks for ln in b.lines]
    chars = sum(len(ln.text) for ln in lines)
    if chars:
        inside = sum(
            len(ln.text) for ln in lines if any(_inside(_line_center(ln), r) for r in accepted)
        )
        if inside / chars < 0.7:
            return None
    return _reading_order(accepted, h)


def _whitespace_regions(
    page: pymupdf.Page, blocks: list[Block], boxes: list[pymupdf.Rect]
) -> list[pymupdf.Rect] | None:
    w, h = page.rect.width, page.rect.height
    band_top, band_bottom = HEADER_FOOTER_BAND * h, (1 - HEADER_FOOTER_BAND) * h
    body = [b for b in boxes if not (b.y1 <= band_top or b.y0 >= band_bottom)]
    if len(body) < 2:
        return None
    x_lo, x_hi = min(b.x0 for b in body), max(b.x1 for b in body)
    y_lo, y_hi = min(b.y0 for b in body), max(b.y1 for b in body)

    col_gaps = _gaps([(b.x0, b.x1) for b in body], x_lo, x_hi, MIN_GAP_X * w)
    columns = _split(x_lo, x_hi, col_gaps)
    if len(columns) > 4:
        return None

    grid: list[list[tuple[float, float]]] = []
    for c0, c1 in columns:
        col_boxes = [b for b in body if c0 <= (b.x0 + b.x1) / 2 <= c1]
        if not col_boxes:
            return None
        lo, hi = min(b.y0 for b in col_boxes), max(b.y1 for b in col_boxes)
        row_gaps = _gaps([(b.y0, b.y1) for b in col_boxes], lo, hi, MIN_GAP_Y * h)
        grid.append(_split(y_lo, y_hi, row_gaps))

    n_rows = len(grid[0])
    n_cols = len(columns)
    if n_rows * n_cols < 2 or any(len(rows) != n_rows for rows in grid):
        return None
    if n_rows > 4:
        return None
    # Rows must line up across columns.
    for j in range(n_rows - 1):
        cuts = [rows[j][1] for rows in grid]
        if max(cuts) - min(cuts) > ALIGN_TOL * h:
            return None

    cells = [
        pymupdf.Rect(c0, r0, c1, r1)
        for (c0, c1), rows in zip(columns, grid, strict=True)
        for r0, r1 in rows
    ]
    lines = [ln for b in blocks for ln in b.lines]
    cell_lines = [[ln for ln in lines if _inside(_line_center(ln), c)] for c in cells]
    if any(not cl for cl in cell_lines):
        return None
    is_true_grid = n_rows >= 2 and n_cols >= 2
    if not is_true_grid:
        # A single row or column of cells: only split when each cell has its own title,
        # and the cells are evenly sized.
        if not all(_has_title(cl) for cl in cell_lines):
            return None
        sizes = [c.width if n_rows == 1 else c.height for c in cells]
        if max(sizes) / max(1e-6, min(sizes)) > 1.35:
            return None
    return _reading_order(cells, h)


def analyse_page(page: pymupdf.Page, *, split: bool = True) -> PageLayout:
    w, h = page.rect.width, page.rect.height
    blocks = extract_blocks(page)
    images = _image_rects(page)
    drawings = page.get_drawings()
    drawing_rects = [
        pymupdf.Rect(d["rect"]) & page.rect
        for d in drawings
        if pymupdf.Rect(d["rect"]).get_area() > 0.0005 * w * h
    ]

    rects: list[pymupdf.Rect] | None = None
    method = "page"
    if split:
        rects = _frame_regions(page, drawings, blocks)
        if rects:
            method = "frames"
        else:
            small_drawings = [r for r in drawing_rects if r.width < 0.9 * w and r.height < 0.9 * h]
            line_boxes = [pymupdf.Rect(ln.bbox) for b in blocks for ln in b.lines]
            boxes = line_boxes + images + small_drawings
            rects = _whitespace_regions(page, blocks, boxes)
            if rects:
                method = "whitespace"
    if not rects:
        rects = [pymupdf.Rect(page.rect)]
        method = "page"

    regions = [Region(rect=r) for r in rects]
    if method == "page":
        regions[0].blocks = list(blocks)
    else:
        # Extract per-region so MuPDF never merges text blocks across neighbouring slides.
        for reg in regions:
            reg.blocks = extract_blocks(page, clip=reg.rect)
        blocks = [b for reg in regions for b in reg.blocks] or blocks
    for reg in regions:
        reg.blocks.sort(key=lambda b: (round(b.bbox[1], 1), b.bbox[0]))
        area = reg.rect.get_area()

        def _hits(g: pymupdf.Rect, reg: Region = reg, area: float = area) -> bool:
            inter = g & reg.rect
            return not inter.is_empty and inter.get_area() >= 0.01 * area

        # Drawings as big as the region are its border/background, not content.
        reg.graphics = sum(1 for g in images if _hits(g)) + sum(
            1 for g in drawing_rects if _hits(g) and g.get_area() < 0.8 * area
        )
    return PageLayout(
        width=w,
        height=h,
        blocks=blocks,
        image_rects=images,
        drawing_rects=drawing_rects,
        regions=regions,
        method=method,
    )


def render_region(page: pymupdf.Page, rect: pymupdf.Rect, dpi: int = 150) -> bytes:
    pix = page.get_pixmap(clip=rect, dpi=dpi)
    return pix.tobytes("png")
