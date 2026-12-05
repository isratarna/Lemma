"""Ingestion: extraction, slide splitting, OCR, caching, topics, search, usage."""

import uuid

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.fake import FakeLLM
from app.models import Chunk, Course, Document, DocumentPage, LLMCall, User

from . import pdfgen


def upload(client: TestClient, course: dict, data: bytes, kind: str = "slides") -> dict:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("deck.pdf", data, "application/pdf")},
        data={"kind": kind},
    )
    assert res.status_code == 201, res.text
    return res.json()


def slides_of(client: TestClient, doc: dict) -> list[dict]:
    res = client.get(f"/documents/{doc['id']}/slides")
    assert res.status_code == 200, res.text
    return res.json()


def ledger(client: TestClient) -> list[LLMCall]:
    with client.app.state.sessionmaker() as session:
        return list(session.scalars(select(LLMCall).order_by(LLMCall.created_at)))


# -- extraction & splitting ------------------------------------------------------------


def test_one_slide_per_page(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES[:3]))
    assert doc["status"] == "uploaded"
    ready = client.get(f"/documents/{doc['id']}").json()
    assert (ready["status"], ready["progress"], ready["slide_count"]) == ("ready", 1.0, 3)
    assert ready["error"] is None

    slides = slides_of(client, doc)
    assert set(slides[0]) == {
        "id",
        "document_id",
        "page",
        "index_on_page",
        "bbox",
        "number",
        "title",
        "text",
        "ocr_used",
    }
    assert [(s["number"], s["page"], s["index_on_page"]) for s in slides] == [
        (1, 1, 0),
        (2, 2, 0),
        (3, 3, 0),
    ]
    assert [s["title"] for s in slides] == ["Sample spaces", "Conditional probability", "Counting"]
    assert all(s["bbox"] == [0.0, 0.0, 1.0, 1.0] for s in slides)
    assert "Bayes rule" in slides[1]["text"]
    assert not any(s["ocr_used"] for s in slides)

    with client.app.state.sessionmaker() as session:
        pages = list(session.scalars(select(DocumentPage).order_by(DocumentPage.page)))
    assert [p.page for p in pages] == [1, 2, 3]
    assert pages[0].layout == "page"
    assert pages[0].blocks
    assert all(0 <= v <= 1 for v in pages[0].blocks[0]["bbox"])
    assert pages[1].width == 792


def _grid_slides(n: int) -> list[tuple[str, list[str]]]:
    return [(f"Slide {i + 1}", [f"fact number {i + 1}", f"keyword{i + 1}"]) for i in range(n)]


@pytest.mark.parametrize("frames", [True, False], ids=["frames", "whitespace"])
def test_grid_deck_is_split_into_slides(client: TestClient, course: dict, frames: bool) -> None:
    doc = upload(client, course, pdfgen.grid_deck(_grid_slides(6), frames=frames))
    assert client.get(f"/documents/{doc['id']}").json()["slide_count"] == 6
    slides = slides_of(client, doc)
    assert [s["title"] for s in slides] == [f"Slide {i}" for i in range(1, 7)]
    assert [(s["page"], s["index_on_page"]) for s in slides] == [
        (1, 0),
        (1, 1),
        (1, 2),
        (1, 3),
        (2, 0),
        (2, 1),
    ]
    for i, s in enumerate(slides, start=1):
        # Each slide has only its own text, not its neighbours'.
        assert f"keyword{i}" in s["text"]
        assert all(f"keyword{j}\n" not in s["text"] + "\n" for j in range(1, 7) if j != i)
    # Row-major quadrants on page 1, normalised 0..1.
    x0, y0, x1, y1 = slides[0]["bbox"]
    assert 0 <= x0 < x1 <= 0.5
    assert 0 <= y0 < y1 <= 0.5
    x0, y0, x1, y1 = slides[1]["bbox"]
    assert x0 >= 0.3
    assert y1 <= 0.5
    x0, y0, x1, y1 = slides[2]["bbox"]
    assert x1 <= 0.5
    assert y0 >= 0.2
    # The header-band text belongs to no slide.
    assert not any("Course handout" in s["text"] for s in slides)

    with client.app.state.sessionmaker() as session:
        page1 = session.scalars(select(DocumentPage).where(DocumentPage.page == 1)).one()
    assert page1.layout == ("frames" if frames else "whitespace")
    assert page1.region_count == 4


def test_two_column_single_slide_is_not_split(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.two_column_slide())
    slides = slides_of(client, doc)
    assert len(slides) == 1
    assert slides[0]["title"] == "Discrete versus continuous random variables"
    assert "Binomial" in slides[0]["text"]
    assert "Normal" in slides[0]["text"]


def test_batched_frame_paths_and_cross_column_isolation(client: TestClient, course: dict) -> None:
    doc_pdf = pymupdf.open()
    page = doc_pdf.new_page(width=792, height=612)
    shape = page.new_shape()
    rects = [
        pymupdf.Rect(24, 20, 390, 304),
        pymupdf.Rect(402, 20, 768, 304),
        pymupdf.Rect(24, 308, 390, 592),
        pymupdf.Rect(402, 308, 768, 592),
    ]
    for r in rects:
        shape.draw_rect(r)
    shape.finish(color=(0.5, 0.5, 0.5), width=0.8)
    shape.commit()
    for i, r in enumerate(rects, start=1):
        # Put closely aligned text at the same y across left/right cells so MuPDF could merge.
        page.insert_text((r.x0 + 20, r.y0 + 36), f"Slide title {i}", fontsize=11)
        page.insert_text((r.x0 + 20, r.y0 + 56), f"unique_token_{i}", fontsize=10)

    doc = upload(client, course, doc_pdf.tobytes())
    slides = slides_of(client, doc)
    assert len(slides) == 4
    for i, s in enumerate(slides, start=1):
        assert s["title"] == f"Slide title {i}"
        assert f"unique_token_{i}" in s["text"]
        assert all(f"unique_token_{j}" not in s["text"] for j in range(1, 5) if j != i)


def test_past_paper_pages_are_not_split(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.grid_deck(_grid_slides(4)), kind="past_paper")
    slides = slides_of(client, doc)
    assert len(slides) == 1
    assert slides[0]["bbox"] == [0.0, 0.0, 1.0, 1.0]
    assert "keyword4" in slides[0]["text"]


# -- OCR + content-hash cache ------------------------------------------------------------


def test_image_only_page_is_ocred_and_cached(client: TestClient, course: dict) -> None:
    llm = FakeLLM(vision=True)
    client.app.state.services.llm = llm
    doc = upload(client, course, pdfgen.image_only_page_deck(pdfgen.TOPIC_SLIDES[:1]))

    slides = slides_of(client, doc)
    assert [s["ocr_used"] for s in slides] == [False, True]
    assert "Fake OCR text" in slides[1]["text"]
    assert slides[1]["title"] == "Fake OCR text"

    ocr_calls = [c for c in llm.calls if c["method"] == "generate"]
    assert len(ocr_calls) == 1
    prompt = ocr_calls[0]["prompt"]
    assert isinstance(prompt, list)
    image = next(b for b in prompt if b["type"] == "image")
    assert image["source"]["media_type"] == "image/png"
    assert image["source"]["data"]
    assert ocr_calls[0]["tier"] == "fast"

    ocr_rows = [r for r in ledger(client) if r.purpose == "ocr"]
    assert len(ocr_rows) == 1
    assert not ocr_rows[0].cache_hit
    assert ocr_rows[0].document_id == uuid.UUID(doc["id"])

    # Re-ingest: same pixels -> served from the content-hash cache, no new model call.
    slide_ids = [s["id"] for s in slides]
    res = client.post(f"/documents/{doc['id']}/ingest")
    assert res.status_code == 202, res.text
    assert client.get(f"/jobs/{res.json()['id']}").json()["status"] == "done"
    assert len([c for c in llm.calls if c["method"] == "generate"]) == 1
    ocr_rows = [r for r in ledger(client) if r.purpose == "ocr"]
    assert [r.cache_hit for r in ocr_rows] == [False, True]
    assert ocr_rows[1].cost_usd == 0
    again = slides_of(client, doc)
    assert [s["id"] for s in again] == slide_ids  # ids are stable across re-ingest
    assert "Fake OCR text" in again[1]["text"]


def test_ocr_skipped_without_vision(client: TestClient, course: dict) -> None:
    llm = FakeLLM()  # default: no vision
    client.app.state.services.llm = llm
    doc = upload(client, course, pdfgen.image_only_page_deck([]))
    slides = slides_of(client, doc)
    assert len(slides) == 1
    assert slides[0]["ocr_used"] is False
    assert slides[0]["text"] == ""
    assert client.get(f"/documents/{doc['id']}").json()["status"] == "ready"
    assert not [c for c in llm.calls if c["method"] == "generate"]


def test_blank_pages_need_no_ocr(client: TestClient, document: dict) -> None:
    slides = slides_of(client, document)
    assert len(slides) == 3
    assert all(s["text"] == "" and not s["ocr_used"] for s in slides)


# -- topics --------------------------------------------------------------------------------


def test_topics_extracted_after_ingest(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    slides = slides_of(client, doc)
    topics = client.get(f"/courses/{course['id']}/topics").json()
    assert topics, "topic extraction should run after slides are ingested"
    assert set(topics[0]) == {
        "id",
        "course_id",
        "name",
        "description",
        "order",
        "slide_ids",
        "backfilled_slide_ids",
    }
    assert all(t["backfilled_slide_ids"] == [] for t in topics)  # the fake covers every slide
    assert [t["order"] for t in topics] == list(range(len(topics)))
    slide_ids = {s["id"] for s in slides}
    covered = {sid for t in topics for sid in t["slide_ids"]}
    assert covered == slide_ids  # every slide with text belongs to a topic
    assert all(t["name"] and t["description"] for t in topics)

    rows = [r for r in ledger(client) if r.purpose == "topics"]
    assert len(rows) == 1
    assert rows[0].model == "fake-smart"

    # Rebuild: same slides -> cached result, same topic ids.
    res = client.post(f"/courses/{course['id']}/topics/rebuild")
    assert res.status_code == 202
    job = client.get(f"/jobs/{res.json()['id']}").json()
    assert (job["kind"], job["status"]) == ("rebuild_topics", "done")
    again = client.get(f"/courses/{course['id']}/topics").json()
    assert [t["id"] for t in again] == [t["id"] for t in topics]
    assert [r.cache_hit for r in ledger(client) if r.purpose == "topics"] == [False, True]


def test_topics_ignore_past_papers_and_empty_courses(client: TestClient, course: dict) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES[:2]), kind="past_paper")
    assert client.get(f"/courses/{course['id']}/topics").json() == []
    res = client.post(f"/courses/{course['id']}/topics/rebuild")
    assert client.get(f"/jobs/{res.json()['id']}").json()["status"] == "done"
    assert client.get(f"/courses/{course['id']}/topics").json() == []
    assert not [r for r in ledger(client) if r.purpose == "topics"]


# -- search --------------------------------------------------------------------------------


def test_search_ranks_the_matching_slide_first(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    upload(client, course, pdfgen.deck([("Markov exam question", ["steady state"])]), "past_paper")

    res = client.get(f"/courses/{course['id']}/search", params={"q": "markov transition matrix"})
    assert res.status_code == 200, res.text
    hits = res.json()
    assert hits[0]["slide"]["title"] == "Markov chains"
    assert hits[0]["slide"]["document_id"] == doc["id"]
    assert set(hits[0]) == {"slide", "score", "snippet"}
    assert "transition matrix" in hits[0]["snippet"]
    assert all(h["slide"]["document_id"] == doc["id"] for h in hits)  # slides only by default
    scores = [h["score"] for h in hits]
    assert scores == sorted(scores, reverse=True)

    hits = client.get(f"/courses/{course['id']}/search", params={"q": "bayes rule", "k": 1}).json()
    assert [h["slide"]["title"] for h in hits] == ["Conditional probability"]

    everything = client.get(
        f"/courses/{course['id']}/search", params={"q": "markov", "kind": "all"}
    ).json()
    assert {h["slide"]["title"] for h in everything} >= {"Markov chains", "Markov exam question"}

    assert client.get(f"/courses/{course['id']}/search", params={"q": "zebra"}).json() == []
    assert client.get(f"/courses/{course['id']}/search").status_code == 422
    assert (
        client.get(f"/courses/{course['id']}/search", params={"q": "x", "k": 0}).status_code == 422
    )


def test_search_reindex_reuses_embeddings(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES[:2]))
    assert len([r for r in ledger(client) if r.purpose == "embed"]) == 1
    client.post(f"/documents/{doc['id']}/ingest")
    # Unchanged chunk text: no new embedding call.
    assert len([r for r in ledger(client) if r.purpose == "embed"]) == 1
    with client.app.state.sessionmaker() as session:
        chunks = list(session.scalars(select(Chunk)))
    assert len(chunks) == 2
    assert all(c.embedding and c.embedding_model == "local-hash-512" for c in chunks)


# -- usage ---------------------------------------------------------------------------------


def test_usage_ledger_and_endpoint(client: TestClient, course: dict) -> None:
    client.app.state.services.llm = FakeLLM(vision=True)
    upload(client, course, pdfgen.image_only_page_deck(pdfgen.TOPIC_SLIDES[:2]))
    res = client.get(f"/courses/{course['id']}/usage")
    assert res.status_code == 200, res.text
    usage = res.json()
    assert usage["course_id"] == course["id"]
    purposes = {p["purpose"]: p for p in usage["by_purpose"]}
    assert set(purposes) == {"embed", "ocr", "topics"}
    assert purposes["ocr"]["calls"] == 1
    assert purposes["ocr"]["input_tokens"] > 0
    assert usage["total"]["calls"] == 3
    assert usage["total"]["cost_usd"] == 0.0  # fake + local are free
    assert {m["model"] for m in usage["by_model"]} == {"fake-fast", "fake-smart", "local-hash-512"}
    assert usage["processing"]["ingest_document"]["jobs"] == 1
    assert usage["processing"]["ingest_document"]["seconds"] >= 0
    assert usage["processing"]["rebuild_topics"]["jobs"] == 1

    for row in ledger(client):
        assert row.course_id == uuid.UUID(course["id"])
        assert row.latency_ms >= 0


# -- scoping -------------------------------------------------------------------------------


def test_new_endpoints_are_owner_scoped(client: TestClient) -> None:
    with client.app.state.sessionmaker() as session:
        other = User(email="other@example.com")
        c = Course(user=other, title="Not yours")
        d = Document(
            course=c,
            kind="slides",
            filename="x.pdf",
            content_type="application/pdf",
            size_bytes=1,
            storage_key="documents/missing.pdf",
            page_count=1,
        )
        session.add_all([other, c, d])
        session.commit()
        course_id, doc_id = c.id, d.id
    for method, url in [
        ("post", f"/documents/{doc_id}/ingest"),
        ("get", f"/documents/{doc_id}/slides"),
        ("get", f"/courses/{course_id}/topics"),
        ("post", f"/courses/{course_id}/topics/rebuild"),
        ("get", f"/courses/{course_id}/search?q=x"),
        ("get", f"/courses/{course_id}/usage"),
        ("get", f"/jobs/{uuid.uuid4()}"),
    ]:
        assert getattr(client, method)(url).status_code == 404, url
