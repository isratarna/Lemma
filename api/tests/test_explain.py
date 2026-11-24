"""Slide explanations: the explanation covers every slide, is checked against the slides,
and comes out as PDF, HTML and PPTX with margin notes working on the PDF.

``TamperingLLM`` is a FakeLLM that leaves chosen slides out of its explanations (or flags
review issues), to prove a gap is caught rather than hidden.
"""

import io
import re
import uuid
from dataclasses import dataclass, field

import pymupdf
from fastapi.testclient import TestClient
from pptx import Presentation
from sqlalchemy import select

from app.ai.base import prompt_text
from app.ai.fake import FakeLLM
from app.explain import render
from app.explain.generate import ExplainDraft, ReviewDraft, formula_issues
from app.explain.styles import style_prompt
from app.models import Document, LLMCall

from . import pdfgen

REF_LINE = re.compile(r"^\[(\d+)\] ([^:\n]*):", re.MULTILINE)


@dataclass
class TamperingLLM(FakeLLM):
    """Explanations leave out the slides titled in ``drop``; ``review`` issues are reported
    by the review pass as ``(explanation_ref, problem)``."""

    drop: set[str] = field(default_factory=set)
    review: list[tuple[int, str]] = field(default_factory=list)

    def generate_json(self, *, system, prompt, schema, tier, max_tokens=2048):  # type: ignore[override]
        obj, usage = super().generate_json(
            system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
        )
        data = obj.model_dump()
        if schema is ReviewDraft:
            data["issues"] = [{"explanation_ref": r, "problem": p} for r, p in self.review]
        if schema is ExplainDraft:
            data["skipped"] = []
            titles = {int(n): t.strip() for n, t in REF_LINE.findall(prompt_text(prompt))}
            hidden = {n for n, t in titles.items() if t in self.drop}
            for item in data["slides"]:
                item["slide_refs"] = [r for r in item["slide_refs"] if r not in hidden]
            data["slides"] = [s for s in data["slides"] if s["slide_refs"]]
        return schema.model_validate(data), usage


def upload(client: TestClient, course: dict) -> dict:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("week 3.pdf", pdfgen.deck(pdfgen.TOPIC_SLIDES), "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text
    return res.json()


def explain(client: TestClient, course: dict, doc: dict, **body: object) -> dict:
    res = client.post(
        f"/courses/{course['id']}/explanations", json={"document_id": doc["id"], **body}
    )
    assert res.status_code == 202, res.text
    detail = client.get(f"/explanations/{res.json()['id']}")
    assert detail.status_code == 200, detail.text
    return detail.json()


def purposes(client: TestClient) -> list[str]:
    with client.app.state.sessionmaker() as session:
        return [r.purpose for r in session.scalars(select(LLMCall).order_by(LLMCall.created_at))]


# -- end to end ----------------------------------------------------------------------------


def test_explanation_covers_every_slide_and_renders_all_formats(
    client: TestClient, course: dict
) -> None:
    doc = upload(client, course)
    exp = explain(client, course, doc, style="simple", formats=["pdf", "html", "pptx"])

    assert exp["status"] == "done"
    assert exp["document_filename"] == "week 3.pdf"
    assert exp["slides"]
    assert all(s["slide_ids"] and s["explanation"] for s in exp["slides"])
    cov = exp["coverage"]
    assert cov["complete"]
    assert cov["percent_cited"] == 100.0
    assert cov["total_slides"] == len(pdfgen.TOPIC_SLIDES)
    assert "explain_review" in purposes(client)
    assert "explain_gap" not in purposes(client)

    # The PDF: a cover page, then each explanation slide on its own pages, in order.
    pdf = client.get(f"/explanations/{exp['id']}/files/pdf")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert "attachment" in pdf.headers["content-disposition"]
    with pymupdf.open(stream=pdf.content, filetype="pdf") as d:
        assert exp["slides"][0]["pages"][0] == 2
        assert exp["slides"][-1]["pages"][1] == d.page_count
        assert exp["slides"][0]["title"] in d[1].get_text()
    for a, b in zip(exp["slides"], exp["slides"][1:], strict=False):
        assert b["pages"][0] == a["pages"][1] + 1

    html = client.get(f"/explanations/{exp['id']}/files/html")
    assert html.status_code == 200
    assert html.headers["content-type"].startswith("text/html")
    assert exp["slides"][0]["title"] in html.text

    pptx = client.get(f"/explanations/{exp['id']}/files/pptx")
    assert pptx.status_code == 200
    prs = Presentation(io.BytesIO(pptx.content))
    assert len(prs.slides) == len(exp["slides"]) + 1  # + cover


def test_explanation_pdf_is_a_document_with_margin_notes(client: TestClient, course: dict) -> None:
    doc = upload(client, course)
    exp = explain(client, course, doc)
    out_id = exp["output_document_id"]

    out = client.get(f"/documents/{out_id}").json()
    assert out["kind"] == "explanation"
    assert out["status"] == "ready"
    assert out["page_count"] == exp["slides"][-1]["pages"][1]
    assert client.get(f"/documents/{out_id}/file").status_code == 200
    # ...but it is not one of the course's uploaded files.
    listed = client.get(f"/courses/{course['id']}/documents").json()
    assert [d["id"] for d in listed] == [doc["id"]]

    note = client.put(
        f"/documents/{out_id}/pages/2/notes/right", json={"text": "makes sense now", "strokes": []}
    )
    assert note.status_code == 200, note.text
    assert client.get(f"/documents/{out_id}/notes").json()[0]["text"] == "makes sense now"


def test_only_the_chosen_formats_are_downloadable(client: TestClient, course: dict) -> None:
    exp = explain(client, course, upload(client, course), formats=["html"])
    assert client.get(f"/explanations/{exp['id']}/files/html").status_code == 200
    assert client.get(f"/explanations/{exp['id']}/files/pptx").status_code == 404
    # The PDF is always made: the app shows it with margin pads.
    assert client.get(f"/explanations/{exp['id']}/files/pdf").status_code == 200


def test_list_and_delete(client: TestClient, course: dict) -> None:
    doc = upload(client, course)
    first = explain(client, course, doc, style="exam")
    second = explain(client, course, doc, style="custom", instructions="Explain in Bangla")
    listed = client.get(f"/courses/{course['id']}/explanations").json()
    assert [e["id"] for e in listed] == [second["id"], first["id"]]
    assert listed[0]["instructions"] == "Explain in Bangla"
    assert listed[0]["slide_count"] == len(second["slides"])

    assert client.delete(f"/explanations/{first['id']}").status_code == 204
    assert client.get(f"/explanations/{first['id']}").status_code == 404
    assert client.get(f"/documents/{first['output_document_id']}").status_code == 404
    assert [e["id"] for e in client.get(f"/courses/{course['id']}/explanations").json()] == [
        second["id"]
    ]


def test_request_validation(client: TestClient, course: dict) -> None:
    doc = upload(client, course)
    url = f"/courses/{course['id']}/explanations"
    custom = client.post(url, json={"document_id": doc["id"], "style": "custom"})
    assert custom.status_code == 422
    no_format = client.post(url, json={"document_id": doc["id"], "formats": []})
    assert no_format.status_code == 422
    bad_format = client.post(url, json={"document_id": doc["id"], "formats": ["docx"]})
    assert bad_format.status_code == 422
    missing = client.post(url, json={"document_id": str(uuid.uuid4())})
    assert missing.status_code == 404

    other = client.post("/courses", json={"title": "Other"}).json()
    elsewhere = client.post(f"/courses/{other['id']}/explanations", json={"document_id": doc["id"]})
    assert elsewhere.status_code == 404

    with client.app.state.sessionmaker() as session:
        session.get(Document, uuid.UUID(doc["id"])).status = "processing"  # type: ignore[union-attr]
        session.commit()
    busy = client.post(url, json={"document_id": doc["id"]})
    assert busy.status_code == 409


# -- coverage and checks ------------------------------------------------------------------


def test_gap_pass_recovers_a_left_out_slide_then_reports_it_missing(
    client: TestClient, course: dict
) -> None:
    doc = upload(client, course)
    client.app.state.services.llm = TamperingLLM(drop={"Counting"})
    exp = explain(client, course, doc)

    counting = next(
        s for s in client.get(f"/documents/{doc['id']}/slides").json() if s["title"] == "Counting"
    )
    cov = exp["coverage"]
    assert [m["slide_id"] for m in cov["missing"]] == [counting["id"]]
    assert not cov["complete"]
    assert "explain_gap" in purposes(client)
    assert all(counting["id"] not in s["slide_ids"] for s in exp["slides"])


def test_review_issues_are_attached_to_the_right_slide(client: TestClient, course: dict) -> None:
    doc = upload(client, course)
    client.app.state.services.llm = TamperingLLM(
        review=[(1, "Says Bayes rule needs independence; the slide doesn't."), (99, "ignored")]
    )
    exp = explain(client, course, doc)
    reviews = [i for s in exp["slides"] for i in s["issues"] if i["kind"] == "review"]
    assert reviews
    assert all(i["detail"].startswith("Says Bayes") for i in reviews)
    assert exp["issue_count"] >= len(reviews)


def test_formula_check_needs_the_formula_on_a_cited_slide() -> None:
    text = {"a": "Bayes: P(A|B) = P(B|A) P(A) / P(B)", "b": "Mean of X is E[X] = np"}
    item = {"slide_ids": ["a"], "formulas": ["P(A|B)=P(B|A)P(A)/P(B)", "E[X] = np"]}
    issues = formula_issues(item, text.__getitem__)
    assert [i["kind"] for i in issues] == ["formula"]
    assert "E[X] = np" in issues[0]["detail"]  # on slide b, which this item doesn't cite
    # Unicode minus and dots match their ASCII forms.
    unicode_item = {"slide_ids": ["a"], "formulas": ["P(A|B) = P(B|A) P(A) / P(B)"]}
    assert formula_issues(unicode_item, text.__getitem__) == []


# -- styles and rendering ----------------------------------------------------------------


def test_student_instructions_are_fenced_into_the_style() -> None:
    prompt = style_prompt("custom", "  use   cricket analogies ")
    assert "<student_request>\nuse cricket analogies\n</student_request>" in prompt
    assert "never break the rules above" in prompt
    assert "<student_request>" not in style_prompt("simple", "")


def test_rendering_escapes_model_text_and_keeps_bullets() -> None:
    deck = render.Deck(
        title="Week <3>",
        subtitle="Simple",
        slides=[
            render.DeckSlide(
                topic="Probability",
                title="<script>alert(1)</script>",
                explanation="Intro line.\n- first point\n- second & last\n\nClosing.",
                key_terms=[("Event", "a set of outcomes")],
                formulas=["P(A) ≤ 1"],
                example="Roll a die.",
                source_numbers=[2, 3],
            )
        ],
    )
    assert render.blocks(deck.slides[0].explanation) == [
        ("p", ["Intro line."]),
        ("ul", ["first point", "second & last"]),
        ("p", ["Closing."]),
    ]
    page = render.to_html(deck)
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "<li>second &amp; last</li>" in page
    assert "Explains slides 2, 3" in page

    pdf, spans = render.to_pdf(deck)
    assert spans == [(2, 2)]
    with pymupdf.open(stream=pdf, filetype="pdf") as d:
        assert "P(A) ≤ 1" in d[1].get_text()

    prs = Presentation(io.BytesIO(render.to_pptx(deck)))
    texts = [sh.text_frame.text for sh in prs.slides[1].shapes if sh.has_text_frame]
    assert any("<script>alert(1)</script>" in t for t in texts)  # plain text, not markup
    assert any("Event: a set of outcomes" in t for t in texts)


def test_a_long_explanation_flows_onto_more_pages() -> None:
    long = "\n\n".join(f"Paragraph {i}: " + "words " * 60 for i in range(12))
    deck = render.Deck(
        "T", "S", [render.DeckSlide("t", "Long", long), render.DeckSlide("t", "B", "x")]
    )
    _, spans = render.to_pdf(deck)
    assert spans[0][1] > spans[0][0]
    assert spans[1] == (spans[0][1] + 1, spans[0][1] + 1)
