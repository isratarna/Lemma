"""OCR quality: character error rate of the text Lemma extracted against ground-truth pages.

The hypothesis for a page is the text of its slides (past papers have one per page), which
is what search, mapping and the notes see. Pages are split by whether OCR was used on them:
a page read from the PDF's own text layer says nothing about OCR.
"""

from typing import Any

from sqlalchemy import select

from app.models import Document, DocumentPage, Slide
from eval.context import EvalContext
from eval.formats import load_ocr_truth
from eval.metrics import character_error_rate, mean, ratio
from eval.stages import skipped


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    edits = sum(r["edits"] for r in rows)
    chars = sum(r["ref_chars"] for r in rows)
    return {
        "pages": len(rows),
        "mean_cer": round(mean(r["cer"] for r in rows), 4),
        "micro_cer": round(ratio(edits, chars), 4),
        "ref_chars": chars,
    }


def run(ctx: EvalContext) -> dict[str, Any]:
    if ctx.options.ocr_gt is None:
        return skipped(
            "No ground truth. Pass --ocr-gt DIR with one '<paper file name without .pdf>."
            "p<page>.txt' per page (see eval/README.md)."
        )
    truths = load_ocr_truth(ctx.options.ocr_gt)
    rows: list[dict[str, Any]] = []
    unmatched: list[str] = []
    with ctx.services.sessionmaker() as session:
        docs = list(
            session.scalars(
                select(Document)
                .where(Document.course_id == ctx.course_id)
                .order_by(Document.created_at, Document.id)
            )
        )
        by_stem: dict[str, Document] = {}
        for d in docs:
            stem = d.filename.rsplit(".", 1)[0].lower()
            by_stem.setdefault(stem, d)
        for t in truths:
            doc = by_stem.get(t.document.lower())
            if doc is None:
                unmatched.append(f"{t.path.name}: no document named {t.document!r} in the course")
                continue
            slides = list(
                session.scalars(
                    select(Slide)
                    .where(Slide.document_id == doc.id, Slide.page == t.page)
                    .order_by(Slide.index_on_page)
                )
            )
            if slides:
                hypothesis = "\n".join(s.text for s in slides)
                ocr_used = any(s.ocr_used for s in slides)
            else:
                page = session.scalar(
                    select(DocumentPage).where(
                        DocumentPage.document_id == doc.id, DocumentPage.page == t.page
                    )
                )
                if page is None:
                    unmatched.append(f"{t.path.name}: {doc.filename} has no page {t.page}")
                    continue
                hypothesis, ocr_used = page.text, page.ocr_used
            result = character_error_rate(t.text, hypothesis)
            rows.append(
                {
                    "document": doc.filename,
                    "page": t.page,
                    "ocr_used": ocr_used,
                    "cer": round(result.cer, 4),
                    "edits": result.edits,
                    "ref_chars": result.ref_chars,
                    "hyp_chars": result.hyp_chars,
                }
            )
    if not rows:
        return {
            "status": "error",
            "error": "No ground-truth page matched a page of the course.",
            "unmatched": unmatched,
        }
    ocr_rows = [r for r in rows if r["ocr_used"]]
    text_rows = [r for r in rows if not r["ocr_used"]]
    out: dict[str, Any] = {
        "status": "ok",
        "all_pages": _summary(rows),
        "ocr_pages": _summary(ocr_rows) if ocr_rows else None,
        "text_layer_pages": _summary(text_rows) if text_rows else None,
        "pages": rows,
        "unmatched": unmatched,
    }
    if not ocr_rows:
        out["note"] = (
            "No ground-truth page went through OCR: they all came from the PDF's text layer, "
            "so this measures text extraction, not OCR. Use scanned (image-only) pages and a "
            "vision-capable model to measure OCR."
        )
    return out
