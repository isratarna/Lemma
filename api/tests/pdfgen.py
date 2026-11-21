"""Generate small test PDFs with PyMuPDF: one-per-page decks, 2x2 grids, image-only pages."""

import pymupdf

LANDSCAPE = (792, 612)
PORTRAIT = (612, 792)


def _slide(page: pymupdf.Page, rect: pymupdf.Rect, title: str, body: list[str], scale: float):
    x = rect.x0 + 18 * scale
    y = rect.y0 + 40 * scale
    page.insert_text((x, y), title, fontsize=22 * scale)
    y += 34 * scale
    for line in body:
        page.insert_text((x, y), f"- {line}", fontsize=12 * scale)
        y += 18 * scale


def deck(slides: list[tuple[str, list[str]]]) -> bytes:
    """One slide per landscape page."""
    doc = pymupdf.open()
    for title, body in slides:
        page = doc.new_page(width=LANDSCAPE[0], height=LANDSCAPE[1])
        _slide(page, page.rect, title, body, 1.0)
    return doc.tobytes()


def grid_deck(
    slides: list[tuple[str, list[str]]], *, rows: int = 2, cols: int = 2, frames: bool = True
) -> bytes:
    """Several slides per portrait page in a rows x cols grid (row-major), optionally framed."""
    doc = pymupdf.open()
    per_page = rows * cols
    margin, gutter = 36, 24
    for start in range(0, len(slides), per_page):
        page = doc.new_page(width=PORTRAIT[0], height=PORTRAIT[1])
        page.insert_text((margin, 22), "Course handout", fontsize=8)  # header band text
        cell_w = (page.rect.width - 2 * margin - (cols - 1) * gutter) / cols
        cell_h = cell_w * 0.75
        top = margin + 20
        for i, (title, body) in enumerate(slides[start : start + per_page]):
            r, c = divmod(i, cols)
            x0 = margin + c * (cell_w + gutter)
            y0 = top + r * (cell_h + gutter * 2)
            rect = pymupdf.Rect(x0, y0, x0 + cell_w, y0 + cell_h)
            if frames:
                page.draw_rect(rect, color=(0, 0, 0), width=0.8)
            _slide(page, rect, title, body, 0.55)
    return doc.tobytes()


def image_only_page_deck(text_slides: list[tuple[str, list[str]]]) -> bytes:
    """Text slides followed by one page that is only a picture (no text layer)."""
    doc = pymupdf.open()
    for title, body in text_slides:
        page = doc.new_page(width=LANDSCAPE[0], height=LANDSCAPE[1])
        _slide(page, page.rect, title, body, 1.0)
    page = doc.new_page(width=LANDSCAPE[0], height=LANDSCAPE[1])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 320, 240), False)
    pix.clear_with(230)
    for x in range(40, 280):
        for y in range(100, 110):
            pix.set_pixel(x, y, (20, 20, 20))
    page.insert_image(pymupdf.Rect(96, 76, 696, 536), pixmap=pix)
    return doc.tobytes()


def two_column_slide() -> bytes:
    """A single landscape slide with a spanning title and two columns of bullets."""
    doc = pymupdf.open()
    page = doc.new_page(width=LANDSCAPE[0], height=LANDSCAPE[1])
    page.insert_text((40, 70), "Discrete versus continuous random variables", fontsize=24)
    for i, line in enumerate(["PMF p(x)", "sums", "counting", "Binomial"]):
        page.insert_text((40, 140 + 30 * i), f"- {line}", fontsize=16)
    for i, line in enumerate(["PDF f(x)", "integrals", "areas", "Normal"]):
        page.insert_text((440, 140 + 30 * i), f"- {line}", fontsize=16)
    return doc.tobytes()


TOPIC_SLIDES: list[tuple[str, list[str]]] = [
    ("Sample spaces", ["outcomes and events", "probability axioms", "disjoint events"]),
    ("Conditional probability", ["Bayes rule", "total probability theorem", "independence"]),
    ("Counting", ["permutations", "combinations", "binomial coefficient"]),
    ("Poisson distribution", ["rare arrivals", "rate lambda", "Poisson PMF and mean"]),
    ("Markov chains", ["transition matrix", "steady state", "absorbing states"]),
    ("Central limit theorem", ["sums of random variables", "normal approximation"]),
]


def paper(pages: list[list[str]], *, line_gap: float = 20.0) -> bytes:
    """A typed exam paper: portrait pages, one text line each (no slide frames)."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page(width=PORTRAIT[0], height=PORTRAIT[1])
        y = 60.0
        for line in lines:
            page.insert_text((56, y), line, fontsize=11)
            y += line_gap
    return doc.tobytes()


#: A two-page past paper on the TOPIC_SLIDES course: 3 questions, 6 leaf (sub)questions.
PAPER_PAGES: list[list[str]] = [
    [
        "Probability Final Exam, Fall 2019",
        "Answer all questions. Calculators are allowed.",
        "1. Counting with permutations and combinations. [6 marks]",
        "(a) How many combinations of 2 items from 4 are there? [3 marks]",
        "(b) Use the binomial coefficient to count subsets of size 3 from 5. [3 marks]",
        "2. State Bayes rule and the total probability theorem. [4 marks]",
    ],
    [
        "3. Arrivals follow a Poisson distribution with rate lambda 2 per hour.",
        "(a) Find the Poisson PMF at zero arrivals. [2 marks]",
        "(b) Markov chains: give the transition matrix steady state.",
        "(i) Define an absorbing state. [2 marks]",
        "(ii) Compute the steady state of the chain. [3 marks]",
    ],
]
