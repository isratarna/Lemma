"""Render an explanation deck as PDF, HTML or PPTX.

All text comes from the model, so it is escaped everywhere (HTML) or set as plain runs
(PPTX). The PDF is 16:9 landscape, a cover page and then each explanation slide starting on
a new page; a slide too long for one page continues on the next, and ``to_pdf`` reports
which pages each slide landed on so the app can line them up with the original slides.
"""

import html
import io
from dataclasses import dataclass, field

import pymupdf
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Emu, Inches, Pt

PAGE = pymupdf.Rect(0, 0, 960, 540)
MARGIN = 44


@dataclass
class DeckSlide:
    topic: str
    title: str
    explanation: str
    key_terms: list[tuple[str, str]] = field(default_factory=list)
    formulas: list[str] = field(default_factory=list)
    example: str = ""
    source_numbers: list[int] = field(default_factory=list)


@dataclass
class Deck:
    title: str
    subtitle: str
    slides: list[DeckSlide]


def sources_label(numbers: list[int]) -> str:
    if not numbers:
        return ""
    noun = "slide" if len(numbers) == 1 else "slides"
    return f"Explains {noun} {', '.join(str(n) for n in numbers)}"


def blocks(text: str) -> list[tuple[str, list[str]]]:
    """Split explanation text into ``("p", [line])`` paragraphs and ``("ul", items)`` lists."""
    out: list[tuple[str, list[str]]] = []
    for chunk in text.replace("\r\n", "\n").split("\n\n"):
        para: list[str] = []
        for raw in chunk.split("\n"):
            line = raw.strip()
            if not line:
                continue
            if line.startswith(("- ", "* ", "• ")):
                if para:
                    out.append(("p", [" ".join(para)]))
                    para = []
                item = line[2:].strip()
                if out and out[-1][0] == "ul":
                    out[-1][1].append(item)
                else:
                    out.append(("ul", [item]))
            else:
                para.append(line)
        if para:
            out.append(("p", [" ".join(para)]))
    return out


# -- HTML fragments (shared by the PDF and the HTML export) ------------------------------

_e = html.escape


def _body_html(slide: DeckSlide) -> str:
    parts: list[str] = []
    for kind, items in blocks(slide.explanation):
        if kind == "ul":
            parts.append("<ul>" + "".join(f"<li>{_e(i)}</li>" for i in items) + "</ul>")
        else:
            parts.append(f"<p>{_e(items[0])}</p>")
    if slide.formulas:
        parts.append("<h2>Formulas</h2>")
        parts.extend(f'<p class="formula">{_e(f)}</p>' for f in slide.formulas)
    if slide.key_terms:
        parts.append("<h2>Key terms</h2>")
        parts.extend(f"<p><b>{_e(t)}</b>: {_e(m)}</p>" for t, m in slide.key_terms)
    if slide.example:
        parts.append("<h2>Example</h2>")
        parts.extend(
            f'<p class="example">{_e(p)}</p>' for p in slide.example.split("\n") if p.strip()
        )
    return "".join(parts)


def _kicker(slide: DeckSlide) -> str:
    bits = [b for b in (slide.topic, sources_label(slide.source_numbers)) if b]
    return " · ".join(bits)


# -- PDF ------------------------------------------------------------------------------------

PDF_CSS = """
body { font-family: sans-serif; font-size: 19pt; color: #1f2937; line-height: 1.35; }
p.kicker { font-size: 13pt; color: #6b7280; margin: 0 0 4pt 0; }
h1 { font-size: 30pt; margin: 0 0 12pt 0; color: #111827; }
h2 { font-size: 17pt; color: #4f46e5; margin: 12pt 0 4pt 0; }
p { margin: 0 0 8pt 0; }
ul { margin: 0 0 8pt 0; }
li { margin: 0 0 4pt 0; }
p.formula { font-family: monospace; font-size: 18pt; background-color: #f3f4f6; padding: 4pt; }
p.example { color: #374151; }
p.cover-title { font-size: 40pt; font-weight: bold; color: #111827; margin-top: 140pt; }
p.cover-sub { font-size: 22pt; color: #4f46e5; }
p.cover-note { font-size: 15pt; color: #6b7280; margin-top: 24pt; }
"""


def _place(writer: pymupdf.DocumentWriter, fragment: str) -> int:
    """Write one story starting on a new page; returns the number of pages used."""
    story = pymupdf.Story(html=fragment, user_css=PDF_CSS)
    area = pymupdf.Rect(MARGIN, MARGIN, PAGE.x1 - MARGIN, PAGE.y1 - MARGIN)
    pages = 0
    more = 1
    while more:
        device = writer.begin_page(PAGE)
        more, _ = story.place(area)
        story.draw(device)
        writer.end_page()
        pages += 1
        if pages > 50:  # a runaway story (should never happen with capped text)
            break
    return pages


def to_pdf(deck: Deck) -> tuple[bytes, list[tuple[int, int]]]:
    """The deck as PDF bytes, and each slide's (first, last) page, 1-based."""
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    note = (
        f"{len(deck.slides)} explanation slides. Each one says which original slides it explains."
    )
    page = _place(
        writer,
        f'<p class="cover-title">{_e(deck.title)}</p>'
        f'<p class="cover-sub">{_e(deck.subtitle)}</p>'
        f'<p class="cover-note">{_e(note)}</p>',
    )
    spans: list[tuple[int, int]] = []
    for slide in deck.slides:
        used = _place(
            writer,
            f'<p class="kicker">{_e(_kicker(slide))}</p><h1>{_e(slide.title)}</h1>'
            + _body_html(slide),
        )
        spans.append((page + 1, page + used))
        page += used
    writer.close()
    return buf.getvalue(), spans


def page_count(pdf: bytes) -> int:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc.page_count


# -- HTML -----------------------------------------------------------------------------------

HTML_CSS = """
:root { color-scheme: light dark; --fg: #1f2937; --muted: #6b7280; --accent: #4f46e5;
  --card: #ffffff; --bg: #f3f4f6; --code: #eef0f4; }
@media (prefers-color-scheme: dark) { :root { --fg: #e5e7eb; --muted: #9ca3af;
  --accent: #a5b4fc; --card: #1f2330; --bg: #11131a; --code: #2a2f3d; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 17px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 980px; margin: 0 auto; padding: 32px 16px 64px; }
header h1 { font-size: 2rem; margin: 0 0 4px; }
header p { margin: 0; color: var(--muted); }
nav { margin: 20px 0 28px; display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: .9rem; }
nav a { color: var(--accent); text-decoration: none; }
section.slide { background: var(--card); border-radius: 12px; padding: 28px 32px;
  margin: 0 0 24px; box-shadow: 0 1px 3px rgba(0,0,0,.12); aspect-ratio: auto;
  min-height: 420px; break-inside: avoid; page-break-after: always; }
.kicker { font-size: .8rem; color: var(--muted); margin: 0 0 4px; text-transform: none; }
section h2 { font-size: 1.5rem; margin: 0 0 14px; }
section h3 { font-size: .95rem; color: var(--accent); margin: 18px 0 6px; }
p { margin: 0 0 10px; }
ul { margin: 0 0 10px; padding-left: 1.3em; }
.formula { font-family: ui-monospace, Consolas, monospace; background: var(--code);
  padding: 6px 10px; border-radius: 6px; overflow-x: auto; }
.example { border-left: 3px solid var(--accent); padding-left: 12px; }
@media print { body { background: #fff; } section.slide { box-shadow: none;
  border: 1px solid #ddd; } nav { display: none; } }
"""


def to_html(deck: Deck) -> str:
    sections: list[str] = []
    links: list[str] = []
    for i, slide in enumerate(deck.slides, start=1):
        body = _body_html(slide).replace("<h2>", "<h3>").replace("</h2>", "</h3>")
        sections.append(
            f'<section class="slide" id="s{i}"><p class="kicker">{_e(_kicker(slide))}</p>'
            f"<h2>{_e(slide.title)}</h2>{body}</section>"
        )
        links.append(f'<a href="#s{i}">{i}. {_e(slide.title)}</a>')
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_e(deck.title)}</title><style>{HTML_CSS}</style></head><body><main>"
        f"<header><h1>{_e(deck.title)}</h1><p>{_e(deck.subtitle)}</p></header>"
        f'<nav aria-label="Slides">{"".join(links)}</nav>'
        + "".join(sections)
        + "</main></body></html>\n"
    )


# -- PPTX -----------------------------------------------------------------------------------

INK = RGBColor(0x1F, 0x29, 0x37)
MUTED = RGBColor(0x6B, 0x72, 0x80)
ACCENT = RGBColor(0x4F, 0x46, 0xE5)


def _textbox(slide, left: float, top: float, width: float, height: float):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    frame = box.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    return frame


def _para(
    frame,
    text: str,
    *,
    size: int,
    color: RGBColor = INK,
    bold: bool = False,
    first: bool = False,
    font: str | None = None,
    space: int = 4,
) -> None:
    p = frame.paragraphs[0] if first else frame.add_paragraph()
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    if font:
        run.font.name = font
    p.space_after = Pt(space)


def to_pptx(deck: Deck) -> bytes:
    prs = Presentation()
    prs.slide_width = Emu(Inches(13.333))
    prs.slide_height = Emu(Inches(7.5))
    blank = prs.slide_layouts[6]

    cover = prs.slides.add_slide(blank)
    frame = _textbox(cover, 0.9, 2.4, 11.5, 2.6)
    _para(frame, deck.title, size=40, bold=True, first=True)
    _para(frame, deck.subtitle, size=22, color=ACCENT)

    for s in deck.slides:
        slide = prs.slides.add_slide(blank)
        head = _textbox(slide, 0.6, 0.35, 12.1, 1.2)
        _para(head, _kicker(s), size=12, color=MUTED, first=True, space=2)
        _para(head, s.title, size=28, bold=True)

        has_side = bool(s.formulas or s.key_terms or s.example)
        body = _textbox(slide, 0.6, 1.65, 7.4 if has_side else 12.1, 5.5)
        first = True
        for kind, items in blocks(s.explanation):
            for item in items:
                _para(body, ("• " if kind == "ul" else "") + item, size=16, first=first, space=6)
                first = False
        if has_side:
            side = _textbox(slide, 8.3, 1.65, 4.4, 5.5)
            first = True
            for label, lines, font in (
                ("Formulas", s.formulas, "Consolas"),
                ("Key terms", [f"{t}: {m}" for t, m in s.key_terms], None),
                ("Example", [ln for ln in s.example.split("\n") if ln.strip()], None),
            ):
                if not lines:
                    continue
                _para(side, label, size=13, bold=True, color=ACCENT, first=first, space=2)
                first = False
                for line in lines:
                    _para(side, line, size=13, font=font)

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()
