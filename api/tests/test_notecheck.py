"""AI note checker: grounding, stale feedback, re-checks, dismissal, ink, the never-edit
guarantee, the mistake bank, scoping and the demo course. All offline (scripted fake LLM)."""

import base64
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text

from app.ai.base import LLMResult, Usage, prompt_images, prompt_text
from app.ai.fake import FakeLLM
from app.models import (
    Card,
    Course,
    Document,
    LLMCacheEntry,
    LLMCall,
    NoteCheck,
    NoteFeedback,
    TopicSlide,
    User,
)
from app.notecheck.check import NoteFinding, NoteVerdict, RefSlide, ground_findings
from app.notecheck.ink import pad_size, render_strokes_png

from . import pdfgen
from .conftest import ON_POSTGRES
from .papers_helpers import upload

Responder = Callable[[str, str], dict[str, Any]]

NOTE = "Binomial coefficient is n!/(k!(n-k)!). A permutation of 3 items from 5 is 5C3 = 10."
WRONG = "A permutation of 3 items from 5 is 5C3 = 10."
INK_TEXT = "Bayes rule: P(A|B) = P(B|A)P(A)/P(B). ভাগফল = n!/(k!(n-k)!)"


def finding(quote: str = WRONG, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "status": "issue",
        "severity": "error",
        "quote": quote,
        "message": "A permutation counts ordered choices, so it is 5!/2! = 60, not 10.",
        "suggestion": "P(5,3) = 5!/(5-3)! = 60",
        "slide_refs": [1],
        "confidence": 0.9,
    }
    return base | kw


def verdict(*findings: dict[str, Any]) -> Responder:
    return lambda _system, _prompt: {"findings": list(findings)}


@dataclass
class NoteLLM(FakeLLM):
    """FakeLLM whose NoteVerdict answers come from a responder and whose ink OCR is canned."""

    responder: Responder = field(default_factory=verdict)
    ink_text: str = INK_TEXT

    def generate(self, *, system, prompt, tier, max_tokens=2048):  # type: ignore[override]
        result = super().generate(system=system, prompt=prompt, tier=tier, max_tokens=max_tokens)
        if prompt_images(prompt) and self.vision:
            return LLMResult(text=self.ink_text, usage=result.usage)
        return result

    def generate_json(self, *, system, prompt, schema, tier, max_tokens=2048):  # type: ignore[override]
        if schema is not NoteVerdict:
            return super().generate_json(
                system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
            )
        self.calls.append(
            {
                "method": "generate_json",
                "system": system,
                "prompt": prompt,
                "tier": tier,
                "schema": schema,
            }
        )
        out = self.responder(system, prompt_text(prompt))
        return NoteVerdict.model_validate(out), Usage(
            model=self.model_for(tier), provider="fake", input_tokens=10
        )

    def verdict_calls(self) -> list[dict[str, Any]]:
        return [c for c in self.calls if c.get("schema") is NoteVerdict]

    def image_calls(self) -> list[dict[str, Any]]:
        return [c for c in self.calls if prompt_images(c["prompt"])]


# -- setup ----------------------------------------------------------------------------------


@dataclass
class Setup:
    client: TestClient
    course: dict
    doc: dict
    llm: NoteLLM

    @property
    def doc_id(self) -> str:
        return self.doc["id"]

    @property
    def course_id(self) -> str:
        return self.course["id"]


def make_setup(client: TestClient, responder: Responder | None = None, **llm_kw: Any) -> Setup:
    llm = NoteLLM(responder=responder or verdict(), **llm_kw)
    client.app.state.services.llm = llm
    course = client.post("/courses", json={"title": "Probability"}).json()
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    return Setup(client, course, doc, llm)


def put_note(
    s: Setup, page: int, side: str = "left", note_text: str = "", strokes: list | None = None
) -> dict:
    res = s.client.put(
        f"/documents/{s.doc_id}/pages/{page}/notes/{side}",
        json={"text": note_text, "strokes": strokes or []},
    )
    assert res.status_code == 200, res.text
    return res.json()


def stroke(points: list[list[float]] | None = None) -> dict:
    pts = points or [[0.1, 0.1, 0.5], [0.4, 0.15, 0.5], [0.7, 0.2, 0.5], [0.9, 0.3, 0.5]]
    return {"points": pts, "color": "#1f2937", "size": 4}


def check(s: Setup, body: dict | None = None, *, expect: int = 202) -> dict:
    kwargs = {"json": body} if body is not None else {}
    res = s.client.post(f"/documents/{s.doc_id}/note-check", **kwargs)
    assert res.status_code == expect, res.text
    return res.json()


def feedback(s: Setup, *, dismissed: bool = False) -> list[dict]:
    res = s.client.get(
        f"/documents/{s.doc_id}/note-feedback", params={"include_dismissed": dismissed}
    )
    assert res.status_code == 200, res.text
    return res.json()


def forget_verdicts(client: TestClient) -> None:
    """Drop cached checker answers, so a changed scripted answer is used on the next check."""
    with client.app.state.sessionmaker() as session:
        session.execute(delete(LLMCacheEntry).where(LLMCacheEntry.purpose == "notecheck"))
        session.commit()


def raw_notes(client: TestClient) -> list[tuple]:
    with client.app.state.sessionmaker() as session:
        return [
            tuple(r)
            for r in session.execute(text("SELECT * FROM margin_notes ORDER BY page, side")).all()
        ]


def cards(client: TestClient) -> list[Card]:
    with client.app.state.sessionmaker() as session:
        return list(session.scalars(select(Card).order_by(Card.created_at)))


# -- the contract ---------------------------------------------------------------------------


def test_check_returns_a_job_and_findings_match_the_contract(client: TestClient) -> None:
    s = make_setup(client, verdict(finding()))
    put_note(s, 3, "left", NOTE)
    job = check(s)
    assert job["kind"] == "check_notes"
    assert job["document_id"] == s.doc_id
    assert job["course_id"] == s.course_id
    assert client.get(f"/jobs/{job['id']}").json()["status"] == "done"

    [f] = feedback(s)
    assert set(f) == {
        "id",
        "document_id",
        "page",
        "side",
        "status",
        "severity",
        "quote",
        "message",
        "suggestion",
        "slide_ids",
        "confidence",
        "stale",
        "dismissed",
        "created_at",
    }
    assert (f["document_id"], f["page"], f["side"]) == (s.doc_id, 3, "left")
    assert (f["status"], f["severity"], f["quote"]) == ("issue", "error", WRONG)
    assert f["confidence"] == 0.9
    assert f["stale"] is False
    assert f["dismissed"] is False
    [slide_id] = f["slide_ids"]
    slides = client.get(f"/documents/{s.doc_id}/slides").json()
    assert next(sl for sl in slides if sl["id"] == slide_id)["page"] == 3

    # The shared course context is in `system`, the note and the slides in the prompt.
    [call] = s.llm.verdict_calls()
    assert "Probability" in call["system"]
    assert call["tier"] == "smart"
    assert "(this page) Counting" in call["prompt"]
    assert WRONG in call["prompt"]
    with client.app.state.sessionmaker() as session:
        purposes = set(session.scalars(select(LLMCall.purpose)))
    assert "notecheck" in purposes


def test_only_non_empty_pads_are_checked_and_filters_apply(client: TestClient) -> None:
    s = make_setup(client, verdict(finding()))
    put_note(s, 3, "left", NOTE)
    put_note(s, 3, "right", "   \n ")  # whitespace only: empty
    put_note(s, 4, "left", NOTE)
    put_note(s, 5, "right", "")

    check(s, {"pages": [4], "sides": None})
    assert {f["page"] for f in feedback(s)} == {4}
    assert len(s.llm.verdict_calls()) == 1

    check(s, {"pages": None, "sides": ["right"]})  # page 3 right is empty, 5 right is empty
    assert {(f["page"], f["side"]) for f in feedback(s)} == {(4, "left")}

    check(s, {"pages": None, "sides": None})
    assert {(f["page"], f["side"]) for f in feedback(s)} == {(3, "left"), (4, "left")}
    with client.app.state.sessionmaker() as session:
        assert session.scalar(select(func.count()).select_from(NoteCheck)) == 2


def test_bad_request_bodies(client: TestClient) -> None:
    s = make_setup(client)
    check(s, {"pages": [0]}, expect=422)
    check(s, {"sides": ["middle"]}, expect=422)
    check(s, {"extra": 1}, expect=422)
    assert client.post(f"/documents/{uuid.uuid4()}/note-check").status_code == 404
    check(s)  # no body at all is fine


# -- grounding ------------------------------------------------------------------------------


def test_ungrounded_findings_are_dropped(client: TestClient) -> None:
    good = finding()
    quote_not_in_note = finding("the note never says this")
    bad_ref = finding(slide_refs=[99])
    no_ref = finding(slide_refs=[])
    s = make_setup(client, verdict(good, quote_not_in_note, bad_ref, no_ref))
    put_note(s, 3, "left", NOTE)
    check(s)
    [f] = feedback(s)
    assert f["quote"] == WRONG


def test_ground_findings_unit() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    refs = [RefSlide(a, "A", "text a", "this page"), RefSlide(b, "B", "text b", "elsewhere")]

    def nf(quote: str, refs_: list[int], **kw: Any) -> NoteFinding:
        return NoteFinding.model_validate(finding(quote, slide_refs=refs_, **kw))

    note = "Mean of Poisson\n  is  lambda, variance is 2*lambda"
    kept, dropped = ground_findings(
        [
            nf("mean of poisson is LAMBDA", [1, 2, 1]),  # case/whitespace differences: recovered
            nf("variance is 2*lambda", [2]),
            nf("variance is 2*lambda", [2]),  # duplicate
            nf("not in the note", [1]),
            nf("variance is 2*lambda", [0, 3]),  # no valid slide
            nf("  ", [1]),  # empty quote
            nf("[ink]", [1]),  # no ink transcription: nothing to point at
        ],
        refs,
        note,
        None,
    )
    assert dropped == 4
    assert [g.quote for g in kept] == ["Mean of Poisson\n  is  lambda", "variance is 2*lambda"]
    assert kept[0].slide_ids == [str(a), str(b)]

    kept, dropped = ground_findings(
        [
            nf("[ink]", [1]),
            nf(
                "P(A|B) = P(B|A)P(A)/P(B)", [1], message="Other."
            ),  # quoted from the handwriting: becomes [ink]
            nf("the typed line", [1], status="ok", severity="error"),
            nf("the typed line", [2], status="uncertain", severity="error", message="Unsure."),
        ],
        refs,
        "the typed line",
        "Bayes: P(A|B) = P(B|A)P(A)/P(B)",
    )
    assert dropped == 0
    assert [g.quote for g in kept] == ["[ink]", "[ink]", "the typed line", "the typed line"]
    # "ok" is always info, and "uncertain" is never an error.
    assert [(g.status, g.severity) for g in kept[2:]] == [("ok", "info"), ("uncertain", "warning")]


def test_ok_findings_are_stored_and_the_default_fake_llm_works(client: TestClient) -> None:
    s = make_setup(client, verdict(finding(status="ok", severity="info", suggestion="")))
    put_note(s, 3, "left", NOTE)
    check(s)
    [f] = feedback(s)
    assert (f["status"], f["severity"]) == ("ok", "info")

    # Plain FakeLLM (no scripted verdict): the check still completes, whatever it invents.
    client.app.state.services.llm = FakeLLM()
    job = check(s)
    assert client.get(f"/jobs/{job['id']}").json()["status"] == "done"


# -- stale, re-check, dismiss ---------------------------------------------------------------


def test_feedback_goes_stale_when_the_note_changes(client: TestClient) -> None:
    s = make_setup(client, verdict(finding()))
    put_note(s, 3, "left", NOTE)
    put_note(s, 4, "left", NOTE)
    check(s)
    assert [f["stale"] for f in feedback(s)] == [False, False]

    put_note(s, 3, "left", NOTE + " Edited.")
    by_page = {f["page"]: f for f in feedback(s)}
    assert by_page[3]["stale"] is True
    assert by_page[4]["stale"] is False

    # Saving the same content again does not make it stale.
    put_note(s, 4, "left", NOTE)
    assert {f["page"]: f["stale"] for f in feedback(s)} == {3: True, 4: False}

    # Ink changes count too.
    put_note(s, 4, "left", NOTE, [stroke()])
    assert {f["page"]: f["stale"] for f in feedback(s)} == {3: True, 4: True}

    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert summary["stale"] == 2
    assert summary["issues"] == 0
    assert summary["checked_pads"] == 2

    check(s)  # re-checking the edited notes clears it (page 4 also gets the ink notice)
    fresh = feedback(s)
    assert len(fresh) == 3
    assert not any(f["stale"] for f in fresh)


def test_recheck_replaces_non_dismissed_feedback(client: TestClient) -> None:
    s = make_setup(
        client, verdict(finding(), finding("Binomial coefficient", status="ok", severity="info"))
    )
    put_note(s, 3, "left", NOTE)
    check(s)
    first = {f["id"] for f in feedback(s)}
    assert len(first) == 2

    s.llm.responder = verdict(finding(message="A different wording of the same error."))
    forget_verdicts(client)
    check(s)
    after = feedback(s)
    assert len(after) == 1
    assert after[0]["id"] not in first
    assert after[0]["message"] == "A different wording of the same error."
    with client.app.state.sessionmaker() as session:  # nothing left over in the table
        assert session.scalar(select(func.count()).select_from(NoteFeedback)) == 1


def test_dismiss_and_undismiss(client: TestClient) -> None:
    s = make_setup(client, verdict(finding(), finding("Binomial coefficient", severity="warning")))
    put_note(s, 3, "left", NOTE)
    check(s)
    [err, warn] = feedback(s)
    assert (err["severity"], warn["severity"]) == ("error", "warning")  # errors first
    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert (summary["issues"], summary["warnings"]) == (1, 1)

    res = client.patch(f"/note-feedback/{err['id']}", json={"dismissed": True})
    assert res.status_code == 200
    assert res.json()["dismissed"] is True
    assert [f["id"] for f in feedback(s)] == [warn["id"]]
    both = feedback(s, dismissed=True)
    assert {f["id"]: f["dismissed"] for f in both} == {err["id"]: True, warn["id"]: False}
    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert (summary["issues"], summary["warnings"]) == (0, 1)
    assert summary["by_document"] == [{"document_id": s.doc_id, "issues": 0, "warnings": 1}]

    # A re-check keeps the dismissed one and does not bring the same finding back.
    check(s)
    assert [f["quote"] for f in feedback(s)] == ["Binomial coefficient"]
    assert [f["dismissed"] for f in feedback(s, dismissed=True)].count(True) == 1

    res = client.patch(f"/note-feedback/{err['id']}", json={"dismissed": False})
    assert res.json()["dismissed"] is False
    assert len(feedback(s)) == 2

    assert client.patch(f"/note-feedback/{err['id']}", json={}).status_code == 422
    assert (
        client.patch(f"/note-feedback/{uuid.uuid4()}", json={"dismissed": True}).status_code == 404
    )


def test_summary_counts(client: TestClient) -> None:
    s = make_setup(
        client,
        verdict(
            finding(),
            finding("Binomial coefficient", severity="warning"),
            finding("Binomial coefficient", status="ok", severity="info", message="Correct."),
        ),
    )
    empty = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert empty == {"checked_pads": 0, "issues": 0, "warnings": 0, "stale": 0, "by_document": []}
    put_note(s, 3, "left", NOTE)
    put_note(s, 4, "right", NOTE)
    check(s)
    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert summary == {
        "checked_pads": 2,
        "issues": 2,
        "warnings": 2,
        "stale": 0,
        "by_document": [{"document_id": s.doc_id, "issues": 2, "warnings": 2}],
    }


def test_a_pad_with_nothing_to_flag_still_counts_as_checked(client: TestClient) -> None:
    s = make_setup(client, verdict())
    put_note(s, 3, "left", NOTE)
    check(s)
    assert feedback(s) == []
    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert summary["checked_pads"] == 1


# -- ink ------------------------------------------------------------------------------------


def test_ink_is_skipped_without_vision(client: TestClient) -> None:
    s = make_setup(client, verdict(finding()))  # FakeLLM default: no vision
    put_note(s, 3, "left", NOTE, [stroke()])
    put_note(s, 4, "left", "", [stroke()])  # ink only
    check(s)

    by_page: dict[int, list[dict]] = {}
    for f in feedback(s):
        by_page.setdefault(f["page"], []).append(f)
    assert {f["quote"] for f in by_page[3]} == {WRONG, "[ink]"}  # the typed text was checked
    [only] = by_page[4]  # ink only: just the notice, and no model call
    assert (only["status"], only["severity"], only["quote"]) == ("uncertain", "info", "[ink]")
    assert "ink not checked" in only["message"].lower()
    assert only["slide_ids"] == []
    assert len(s.llm.verdict_calls()) == 1
    assert s.llm.image_calls() == []
    with client.app.state.sessionmaker() as session:
        assert "ink_ocr" not in set(session.scalars(select(LLMCall.purpose)))
        assert (
            session.get(
                NoteCheck, (session.scalar(select(User.id)), uuid.UUID(s.doc_id), 4, "left")
            ).ink_checked
            is False
        )
    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert (summary["issues"], summary["warnings"]) == (1, 0)  # the notice is info


def test_ink_is_transcribed_with_vision_and_checked(client: TestClient) -> None:
    ink_finding = finding(
        "[ink]", message="Bayes rule has P(B|A)P(A) on top; this is right.", severity="warning"
    )
    s = make_setup(client, verdict(finding(), ink_finding), vision=True)
    put_note(s, 3, "left", NOTE, [stroke(), stroke([[0.2, 0.5, 0.5]])])
    check(s)

    # The vision call carried a PNG image block, with a Bangla-and-English system prompt.
    [ocr] = s.llm.image_calls()
    assert ocr["tier"] == "fast"
    [block] = prompt_images(ocr["prompt"])
    assert block["source"]["media_type"] == "image/png"
    png = base64.standard_b64decode(block["source"]["data"])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert "Bangla" in ocr["system"]
    assert "English" in ocr["system"]

    # The transcription went to the checker, and an [ink] finding was kept.
    [call] = s.llm.verdict_calls()
    assert INK_TEXT in call["prompt"]
    assert "<ink>" in call["prompt"]
    assert {f["quote"] for f in feedback(s)} == {WRONG, "[ink]"}
    with client.app.state.sessionmaker() as session:
        purposes = set(session.scalars(select(LLMCall.purpose)))
        assert {"ink_ocr", "notecheck"} <= purposes
        row = session.scalar(select(NoteCheck))
        assert row is not None
        assert row.ink_checked is True

    # Same ink again: the transcription comes from the cache (no second vision call).
    check(s)
    assert len(s.llm.image_calls()) == 1
    with client.app.state.sessionmaker() as session:
        hits = session.scalars(
            select(LLMCall.cache_hit)
            .where(LLMCall.purpose == "ink_ocr")
            .order_by(LLMCall.created_at)
        ).all()
    assert list(hits) == [False, True]

    # Changed ink is transcribed again.
    put_note(s, 3, "left", NOTE, [stroke([[0.3, 0.3, 0.5], [0.6, 0.6, 0.5]])])
    check(s)
    assert len(s.llm.image_calls()) == 2


def test_unreadable_ink_gets_a_notice(client: TestClient) -> None:
    s = make_setup(client, verdict(finding()), vision=True, ink_text="   ")
    put_note(s, 3, "left", "", [stroke()])
    check(s)
    [f] = feedback(s)
    assert f["quote"] == "[ink]"
    assert "could not be read" in f["message"]
    assert s.llm.verdict_calls() == []


def test_render_strokes_png() -> None:
    assert render_strokes_png([]) is None
    assert render_strokes_png([{"points": [], "color": "#000", "size": 3}]) is None
    png = render_strokes_png(
        [
            stroke(),
            stroke([[0.5, 0.5, 0.5]]),  # a dot
            {"points": [[0.2, 0.2, 1], [0.3, 0.9, 1]], "color": "rgb(1,2,3)", "size": 40},
        ]
    )
    assert png is not None
    pix = pymupdf.Pixmap(png)
    assert pix.width > 10
    assert pix.height > 10
    assert max(pix.width, pix.height) <= 1400 + 1
    samples = pix.samples
    assert min(samples) < 128  # dark ink on a white page
    assert max(samples) == 255
    w, h = pad_size(612, 792)
    assert w == 400
    assert round(h / w, 1) == 3.6


# -- never edits the notes ------------------------------------------------------------------


def test_checking_never_writes_to_margin_notes(client: TestClient) -> None:
    s = make_setup(client, verdict(finding(), finding("[ink]", severity="warning")), vision=True)
    put_note(s, 3, "left", NOTE, [stroke()])
    put_note(s, 4, "right", NOTE)
    put_note(s, 5, "left", "Different text  with   odd spacing\n\n")
    before = raw_notes(client)
    assert len(before) == 3

    check(s)
    check(s, {"pages": [3]})
    client.patch(f"/note-feedback/{feedback(s)[0]['id']}", json={"dismissed": True})
    check(s)
    client.get(f"/documents/{s.doc_id}/note-feedback")
    client.get(f"/courses/{s.course_id}/note-feedback/summary")
    assert feedback(s)  # something was produced
    assert raw_notes(client) == before  # every column, including updated_at, unchanged

    # The same holds through a failing check, and a failed check keeps the old feedback.
    kept = feedback(s)

    def boom(_system: str, _prompt: str) -> dict[str, Any]:
        raise RuntimeError("model unavailable")

    s.llm.responder = boom
    forget_verdicts(client)
    job = check(s)
    assert client.get(f"/jobs/{job['id']}").json()["status"] == "failed"
    assert raw_notes(client) == before
    assert {f["id"] for f in feedback(s)} == {f["id"] for f in kept}


def test_no_write_transaction_is_open_during_model_calls(client: TestClient) -> None:
    if ON_POSTGRES:
        pytest.skip("probes SQLite's single write lock")
    path = client.app.state.settings.database_url.removeprefix("sqlite:///")
    probes: list[str] = []

    def responder(_system: str, _prompt: str) -> dict[str, Any]:
        conn = sqlite3.connect(path, timeout=0.2, isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")  # fails ("database is locked") if a writer is open
            conn.execute("ROLLBACK")
            probes.append("free")
        except sqlite3.OperationalError as exc:
            probes.append(str(exc))
        finally:
            conn.close()
        return {"findings": [finding()]}

    s = make_setup(client, responder, vision=True)
    put_note(s, 3, "left", NOTE, [stroke()])
    check(s)
    assert probes == ["free"]
    assert len(feedback(s)) == 1


# -- mistake bank ---------------------------------------------------------------------------


def test_error_findings_become_review_cards_once(client: TestClient) -> None:
    s = make_setup(
        client,
        verdict(
            finding(),
            finding("Binomial coefficient", severity="warning"),
            finding("n!/(k!(n-k)!)", status="ok", severity="info"),
            finding("n!/(k!(n-k)!)", status="uncertain", severity="error", message="Unsure."),
        ),
    )
    put_note(s, 3, "left", NOTE)
    check(s)
    [card] = cards(client)  # one: the error. Not the warning, the ok or the uncertain.
    assert card.source == "note_checker"
    assert "mistake" in card.tags
    assert str(card.document_id) == s.doc_id
    assert card.page == 3
    assert WRONG in card.front
    assert "60" in card.back
    assert str(card.course_id) == s.course_id

    # The card shows up in the study API.
    listed = client.get(f"/courses/{s.course_id}/cards").json()
    assert [c["id"] for c in listed] == [str(card.id)]

    # Re-checking with different wording of the same mistake doesn't add a card or touch it.
    s.llm.responder = verdict(finding(message="Reworded.", suggestion="Reworded fix."))
    forget_verdicts(client)
    check(s)
    [again] = cards(client)
    assert again.id == card.id
    assert again.back == card.back
    assert again.due == card.due

    # A different mistake is a new card.
    s.llm.responder = verdict(finding(), finding("Binomial coefficient is n!/(k!(n-k)!)."))
    forget_verdicts(client)
    check(s)
    assert len(cards(client)) == 2


def test_card_topic_comes_from_the_cited_slide(client: TestClient) -> None:
    s = make_setup(client, verdict(finding()))
    put_note(s, 3, "left", NOTE)
    check(s)  # the fake topics link slides to topics
    [card] = cards(client)
    [f] = feedback(s)
    with client.app.state.sessionmaker() as session:
        topic_id = session.scalar(
            select(TopicSlide.topic_id).where(TopicSlide.slide_id == uuid.UUID(f["slide_ids"][0]))
        )
    assert card.topic_id == topic_id


# -- reference material ---------------------------------------------------------------------


def test_reference_has_the_page_slides_and_course_neighbours(client: TestClient) -> None:
    s = make_setup(client, verdict())
    put_note(
        s, 3, "left", "Poisson distribution has rate lambda; Markov chains have a steady state."
    )
    check(s)
    [call] = s.llm.verdict_calls()
    prompt = call["prompt"]
    assert "[1] (this page) Counting" in prompt
    assert "elsewhere: week" not in prompt  # deck filename, not a made-up one
    assert "(elsewhere: deck.pdf, slide 4) Poisson distribution" in prompt
    assert "Markov chains" in prompt


# -- scoping and the demo course ------------------------------------------------------------


def _other_users_pad(client: TestClient) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """(course id, document id, feedback id) of a user who isn't the dev user."""
    with client.app.state.sessionmaker() as session:
        other = User(email=f"other-{uuid.uuid4().hex[:8]}@example.com")
        course = Course(user=other, title="Not yours")
        doc = Document(
            course=course,
            kind="slides",
            filename="x.pdf",
            content_type="application/pdf",
            size_bytes=1,
            storage_key="documents/missing.pdf",
            page_count=3,
        )
        session.add_all([other, course, doc])
        session.flush()
        row = NoteFeedback(
            user_id=other.id,
            document_id=doc.id,
            page=1,
            side="left",
            status="issue",
            severity="error",
            quote="q",
            message="m",
            suggestion="s",
            slide_ids=[],
            confidence=0.5,
            note_hash="0" * 64,
        )
        session.add(row)
        session.commit()
        return course.id, doc.id, row.id


def test_everything_is_scoped_to_the_user(client: TestClient) -> None:
    course_id, doc_id, fb_id = _other_users_pad(client)
    assert client.post(f"/documents/{doc_id}/note-check").status_code == 404
    assert client.get(f"/documents/{doc_id}/note-feedback").status_code == 404
    assert client.patch(f"/note-feedback/{fb_id}", json={"dismissed": True}).status_code == 404
    assert client.get(f"/courses/{course_id}/note-feedback/summary").status_code == 404
    with client.app.state.sessionmaker() as session:
        assert session.get(NoteFeedback, fb_id).dismissed is False

    # Feedback rows of another user on a document we own are invisible too.
    s = make_setup(client, verdict(finding()))
    put_note(s, 3, "left", NOTE)
    check(s)
    with client.app.state.sessionmaker() as session:
        other = session.scalar(select(User).where(User.email != "dev@lemma.local"))
        session.add(
            NoteFeedback(
                user_id=other.id,
                document_id=uuid.UUID(s.doc_id),
                page=3,
                side="left",
                status="issue",
                severity="error",
                quote="theirs",
                message="m",
                suggestion="",
                slide_ids=[],
                confidence=0.5,
                note_hash="1" * 64,
            )
        )
        session.commit()
        stray = session.scalar(select(NoteFeedback.id).where(NoteFeedback.quote == "theirs"))
    assert [f["quote"] for f in feedback(s)] == [WRONG]
    assert client.patch(f"/note-feedback/{stray}", json={"dismissed": True}).status_code == 404
    summary = client.get(f"/courses/{s.course_id}/note-feedback/summary").json()
    assert summary["issues"] == 1


def test_demo_course_can_be_read_but_not_checked_or_edited(client: TestClient) -> None:
    course_id, doc_id, fb_id = _other_users_pad(client)
    assert client.get(f"/documents/{doc_id}/note-feedback").status_code == 404  # not a demo yet
    client.app.state.settings.demo_course_ids = [course_id]

    res = client.get(f"/documents/{doc_id}/note-feedback")
    assert res.status_code == 200  # their feedback is not ours
    assert res.json() == []
    res = client.get(f"/courses/{course_id}/note-feedback/summary")
    assert res.status_code == 200
    assert res.json()["checked_pads"] == 0
    assert client.post(f"/documents/{doc_id}/note-check").status_code == 403
    assert client.patch(f"/note-feedback/{fb_id}", json={"dismissed": True}).status_code == 403
    with client.app.state.sessionmaker() as session:
        assert session.get(NoteFeedback, fb_id).dismissed is False
