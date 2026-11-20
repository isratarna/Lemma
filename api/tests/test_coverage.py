"""Coverage checker: the notes cite every slide, and any slide they don't is reported.

The adversarial tests use ``DroppingLLM``, a FakeLLM that leaves chosen slides out of its
answers, to prove a skipped slide is caught rather than hidden.
"""

import re
import uuid
from dataclasses import dataclass, field

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.ai.base import prompt_text
from app.ai.fake import FakeLLM
from app.models import Course, LLMCall, NoteSection, Topic, TopicSlide, User
from app.notes.coverage import SlideInfo, check_coverage
from app.notes.generate import (
    UNTOPICED_HEADING,
    NotesDraft,
    course_coverage,
    generate_notes,
)

from . import pdfgen

REF_LINE = re.compile(r"^\[(\d+)\] ([^:\n]*):", re.MULTILINE)


@dataclass
class DroppingLLM(FakeLLM):
    """FakeLLM whose answers leave out the slides titled in ``drop`` (and in ``skip``, which
    it lists as skipped with the given reason instead). ``times`` limits how many answers
    are tampered with (None: all). ``bogus_refs`` are cited although not in the prompt."""

    drop: set[str] = field(default_factory=set)
    skip: dict[str, str] = field(default_factory=dict)
    times: int | None = None
    bogus_refs: tuple[int, ...] = ()

    def generate_json(self, *, system, prompt, schema, tier, max_tokens=2048):  # type: ignore[override]
        obj, usage = super().generate_json(
            system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
        )
        data = obj.model_dump()
        if schema is NotesDraft:
            data["skipped"] = []  # the fake's filler skips are noise; only ``skip`` counts
        if self.times is not None and self.times <= 0:
            return schema.model_validate(data), usage

        titles = {int(n): t.strip() for n, t in REF_LINE.findall(prompt_text(prompt))}
        hidden = {n for n, t in titles.items() if t in self.drop or t in self.skip}
        tampered = bool(hidden)
        _strip_refs(data, hidden)
        if schema is NotesDraft:
            data["points"] = [p for p in data["points"] if p["slide_refs"]]
            for n, t in titles.items():
                if t in self.skip:
                    data["skipped"].append({"slide_ref": n, "reason": self.skip[t]})
            if self.bogus_refs:
                tampered = True
                data["points"].append({"text": "Unsupported claim.", "slide_refs": [999]})
                if data["points"]:
                    data["points"][0]["slide_refs"] += list(self.bogus_refs)
        if tampered and self.times is not None:
            self.times -= 1
        return schema.model_validate(data), usage


def _strip_refs(node: object, hidden: set[int]) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("slide_refs"), list):
            node["slide_refs"] = [r for r in node["slide_refs"] if r not in hidden]
        for v in node.values():
            _strip_refs(v, hidden)
    elif isinstance(node, list):
        for v in node:
            _strip_refs(v, hidden)


def upload(client: TestClient, course: dict, data: bytes) -> dict:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("deck.pdf", data, "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text
    return res.json()


def slides_by_title(client: TestClient, doc: dict) -> dict[str, dict]:
    return {s["title"]: s for s in client.get(f"/documents/{doc['id']}/slides").json()}


def services(client: TestClient):
    return client.app.state.services


def notes_purposes(client: TestClient) -> list[str]:
    with client.app.state.sessionmaker() as session:
        rows = session.scalars(select(LLMCall).order_by(LLMCall.created_at))
        return [r.purpose for r in rows if r.purpose.startswith("notes")]


# -- the checker itself (pure) -----------------------------------------------------------


def _info(n: int, has_text: bool = True) -> SlideInfo:
    return SlideInfo(uuid.UUID(int=n), uuid.UUID(int=1000), n, f"Slide {n}", has_text)


def test_check_coverage_puts_every_slide_in_one_bucket() -> None:
    slides = [_info(1), _info(2), _info(3), _info(4, has_text=False), _info(5)]
    report = check_coverage(
        slides,
        cited_ids=[slides[0].id, slides[4].id, uuid.UUID(int=77)],  # 77: not a slide; ignored
        skip_reasons={slides[1].id: "title slide", slides[4].id: "cited wins over skip"},
        generated=True,
    )
    assert [s.number for s in report.cited] == [1, 5]
    assert [(g.slide.number, g.reason) for g in report.skipped] == [(2, "title slide")]
    assert [g.slide.number for g in report.no_text] == [4]
    assert [g.slide.number for g in report.missing] == [3]
    assert report.total_slides == 5
    assert report.slides_with_text == 4
    assert report.percent_cited == 50.0
    assert not report.complete


def test_check_coverage_complete_only_when_generated_and_nothing_missing() -> None:
    slides = [_info(1), _info(2)]
    full = check_coverage(slides, [s.id for s in slides], {}, generated=True)
    assert full.complete
    assert full.percent_cited == 100.0
    nothing = check_coverage(slides, [], {}, generated=False)
    assert not nothing.complete
    assert [g.slide.number for g in nothing.missing] == [1, 2]


# -- generation + coverage ---------------------------------------------------------------


def test_notes_cite_every_slide(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    sections = generate_notes(services(client), uuid.UUID(course["id"]))

    assert sections
    assert all(s.points for s in sections)
    assert all(p["slide_ids"] for s in sections for p in s.points)  # no uncited point
    report = course_coverage(services(client), uuid.UUID(course["id"]))
    assert report.complete
    assert report.percent_cited == 100.0
    assert {s.id for s in report.cited} == {
        uuid.UUID(s["id"]) for s in slides_by_title(client, doc).values()
    }
    assert report.invalid_citations_dropped == 0
    assert "notes_gap" not in notes_purposes(client)  # nothing to fill


def test_skipped_slide_is_recovered_by_the_gap_pass(client: TestClient, course: dict) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    services(client).llm = DroppingLLM(drop={"Counting"}, times=1)
    generate_notes(services(client), uuid.UUID(course["id"]))

    report = course_coverage(services(client), uuid.UUID(course["id"]))
    assert report.complete
    assert report.percent_cited == 100.0
    assert notes_purposes(client).count("notes_gap") == 1


def test_slide_the_model_keeps_skipping_is_reported_missing(
    client: TestClient, course: dict
) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    services(client).llm = DroppingLLM(drop={"Counting"})
    generate_notes(services(client), uuid.UUID(course["id"]))

    report = course_coverage(services(client), uuid.UUID(course["id"]))
    counting = slides_by_title(client, doc)["Counting"]
    assert [str(g.slide.id) for g in report.missing] == [counting["id"]]
    assert not report.complete
    assert report.percent_cited == round(100 * 5 / 6, 2)
    with client.app.state.sessionmaker() as session:
        cited = {
            sid
            for sec in session.scalars(select(NoteSection))
            for p in sec.points
            for sid in p["slide_ids"]
        }
    assert counting["id"] not in cited  # not silently attached to another point


def test_model_skip_needs_a_reason_and_is_not_counted_as_covered(
    client: TestClient, course: dict
) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    services(client).llm = DroppingLLM(skip={"Counting": "agenda slide"})
    generate_notes(services(client), uuid.UUID(course["id"]))

    report = course_coverage(services(client), uuid.UUID(course["id"]))
    assert [(g.slide.title, g.reason) for g in report.skipped] == [("Counting", "agenda slide")]
    assert not report.missing
    assert report.complete
    assert report.percent_cited < 100.0  # ...but not covered either


def test_citations_to_unknown_slides_are_dropped_and_counted(
    client: TestClient, course: dict
) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    services(client).llm = DroppingLLM(bogus_refs=(42,))
    sections = generate_notes(services(client), uuid.UUID(course["id"]))

    assert not [p for s in sections for p in s.points if p["text"] == "Unsupported claim."]
    report = course_coverage(services(client), uuid.UUID(course["id"]))
    # Per batch: the all-bogus point (999) and the bogus ref on the first point (42).
    assert report.invalid_citations_dropped == 2 * len(sections)
    assert report.complete


def test_slides_in_no_topic_still_get_notes(client: TestClient, course: dict) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    with client.app.state.sessionmaker() as session:
        session.execute(delete(Topic))
        session.commit()
    sections = generate_notes(services(client), uuid.UUID(course["id"]))

    assert [s.heading for s in sections] == [UNTOPICED_HEADING]
    assert course_coverage(services(client), uuid.UUID(course["id"])).complete


def test_slides_added_after_generation_show_up_missing(client: TestClient, course: dict) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES[:3]))
    generate_notes(services(client), uuid.UUID(course["id"]))
    assert course_coverage(services(client), uuid.UUID(course["id"])).complete

    later = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES[3:]))
    report = course_coverage(services(client), uuid.UUID(course["id"]))
    assert {str(g.slide.id) for g in report.missing} == {
        s["id"] for s in slides_by_title(client, later).values()
    }
    assert not report.complete

    generate_notes(services(client), uuid.UUID(course["id"]))  # regenerate: covered again
    assert course_coverage(services(client), uuid.UUID(course["id"])).complete


def test_regeneration_replaces_old_notes(client: TestClient, course: dict) -> None:
    upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    first = generate_notes(services(client), uuid.UUID(course["id"]))
    second = generate_notes(services(client), uuid.UUID(course["id"]))
    with client.app.state.sessionmaker() as session:
        stored = {s.id for s in session.scalars(select(NoteSection))}
    assert stored == {s.id for s in second}
    assert stored.isdisjoint({s.id for s in first})


# -- topic backfill is recorded, not hidden ----------------------------------------------


def test_topic_backfill_is_marked(client: TestClient, course: dict) -> None:
    services(client).llm = DroppingLLM(drop={"Counting"})
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    by_title = slides_by_title(client, doc)
    with client.app.state.sessionmaker() as session:
        sources = {str(link.slide_id): link.source for link in session.scalars(select(TopicSlide))}
    assert sources[by_title["Counting"]["id"]] == "backfill"
    assert all(v == "model" for k, v in sources.items() if k != by_title["Counting"]["id"])


def test_topics_endpoint_lists_backfilled_slides(client: TestClient, course: dict) -> None:
    services(client).llm = DroppingLLM(drop={"Counting"})
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    counting = slides_by_title(client, doc)["Counting"]["id"]
    topics = client.get(f"/courses/{course['id']}/topics").json()
    assert [sid for t in topics for sid in t["backfilled_slide_ids"]] == [counting]
    assert any(counting in t["slide_ids"] for t in topics)


# -- API ---------------------------------------------------------------------------------


def test_generate_and_read_notes_over_the_api(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    before = client.get(f"/courses/{course['id']}/coverage").json()
    assert (before["generated"], before["complete"], before["percent_cited"]) == (False, False, 0)
    assert len(before["missing"]) == 6

    res = client.post(f"/courses/{course['id']}/study-notes/generate")
    assert res.status_code == 202, res.text
    job = client.get(f"/jobs/{res.json()['id']}").json()
    assert (job["kind"], job["status"]) == ("generate_notes", "done")

    notes = client.get(f"/courses/{course['id']}/study-notes").json()
    assert notes["generated_at"] is not None
    assert notes["sections"]
    slide_ids = {s["id"] for s in slides_by_title(client, doc).values()}
    cited = {sid for sec in notes["sections"] for p in sec["points"] for sid in p["slide_ids"]}
    assert cited == slide_ids
    cov = notes["coverage"]
    assert cov == client.get(f"/courses/{course['id']}/coverage").json()
    assert cov["complete"]
    assert (cov["total_slides"], cov["slides_with_text"], cov["cited_slides"]) == (6, 6, 6)
    assert cov["percent_cited"] == 100.0
    assert cov["missing"] == cov["skipped"] == cov["no_text"] == []


def test_api_names_the_missing_slide(client: TestClient, course: dict) -> None:
    doc = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    services(client).llm = DroppingLLM(drop={"Markov chains"})
    client.post(f"/courses/{course['id']}/study-notes/generate")
    cov = client.get(f"/courses/{course['id']}/coverage").json()
    markov = slides_by_title(client, doc)["Markov chains"]
    assert not cov["complete"]
    assert cov["missing"] == [
        {
            "slide_id": markov["id"],
            "document_id": doc["id"],
            "number": markov["number"],
            "title": "Markov chains",
            "reason": None,
        }
    ]


def test_blank_slides_are_listed_not_counted(client: TestClient, document: dict) -> None:
    # The ``document`` fixture is 3 blank pages: nothing to cite, nothing hidden.
    cov = client.get(f"/courses/{document['course_id']}/coverage").json()
    assert cov["total_slides"] == 3
    assert cov["slides_with_text"] == 0
    assert [s["reason"] for s in cov["no_text"]] == ["no text could be extracted"] * 3
    assert cov["missing"] == []


def test_study_notes_endpoints_are_owner_scoped(client: TestClient) -> None:
    with client.app.state.sessionmaker() as session:
        other = User(email="someone-else@example.com")
        c = Course(user=other, title="Not yours")
        session.add_all([other, c])
        session.commit()
        course_id = c.id
    for method, url in [
        ("post", f"/courses/{course_id}/study-notes/generate"),
        ("get", f"/courses/{course_id}/study-notes"),
        ("get", f"/courses/{course_id}/coverage"),
    ]:
        assert getattr(client, method)(url).status_code == 404, url
