"""Shared helpers for the past-paper, quiz and study tests (all offline).

- ``ScriptedLLM``: the app's ``FakeLLM`` with per-schema responders, so a test can make the
  mapper, answer writer, verifier or grader say something specific. Schemas without a
  responder fall back to the FakeLLM filler.
- ``JsonSandbox``: a verifier sandbox that runs nothing and "computes" a canned value.
- ``course_with_paper``: a course with the TOPIC_SLIDES deck, three known topics and the
  ``PAPER_PAGES`` past paper, segmented and mapped.
"""

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import delete, select

from app.ai.base import Usage, prompt_text
from app.ai.fake import FakeLLM
from app.models import Course, Document, Question, Slide, Topic, TopicSlide, User
from app.papers.mapping import TopicMapping
from app.verifier.sandbox.base import SandboxResult

from . import pdfgen

Responder = Callable[[str, str], BaseModel | dict[str, Any]]


@dataclass
class ScriptedLLM(FakeLLM):
    responders: dict[str, Responder] = field(default_factory=dict)

    def generate_json(self, *, system, prompt, schema, tier, max_tokens=2048):  # type: ignore[override]
        fn = self.responders.get(schema.__name__)
        if fn is None:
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
        out = fn(system, prompt_text(prompt))
        obj = out if isinstance(out, BaseModel) else schema.model_validate(out)
        return obj, Usage(model=self.model_for(tier), provider="fake", input_tokens=10)

    def schema_calls(self, name: str) -> list[dict[str, Any]]:
        return [
            c for c in self.calls if c.get("schema") is not None and c["schema"].__name__ == name
        ]


class JsonSandbox:
    """Answers every program with ``{"value": value}`` (what the verifier "computes")."""

    def __init__(self, value: Any) -> None:
        self.value = value
        self.runs: list[str] = []

    def run(self, code: str, timeout_s: float = 10.0, mem_mb: int = 512) -> SandboxResult:
        self.runs.append(code)
        line = json.dumps({"value": self.value, "unit": None, "exact": None})
        return SandboxResult(stdout=line + "\n", stderr="", exit_code=0)


def program(_system: str, _prompt: str) -> dict[str, Any]:
    return {"verifiable": True, "reason": "compute it", "code": "print('computed')"}


# -- course setup --------------------------------------------------------------------------

#: name -> (keywords in question text, titles of its slides in TOPIC_SLIDES)
TOPICS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "Counting": (("combination", "binomial", "permutation"), ("Counting",)),
    "Conditional probability": (("bayes", "total probability"), ("Conditional probability",)),
    "Random processes": (
        ("poisson", "markov", "absorbing", "steady state"),
        ("Poisson distribution", "Markov chains"),
    ),
}

_CAND = re.compile(r"^\[(\d+)\] ([^:\n]+):", re.MULTILINE)


def keyword_mapper(_system: str, prompt: str) -> dict[str, Any]:
    """A TopicMapping responder: picks the candidate topic whose keywords are in the question."""
    question = prompt.split("Candidate topics", 1)[0].lower()
    section = prompt.split("Candidate topics", 1)[1].split("Slides found by search", 1)[0]
    picks = []
    for ref, name in _CAND.findall(section):
        words = TOPICS.get(name.strip(), ((), ()))[0]
        if any(w in question for w in words):
            picks.append({"topic_ref": int(ref), "confidence": 0.9, "slide_refs": []})
    return {"topics": picks}


def upload(
    client: TestClient,
    course: dict,
    data: bytes,
    *,
    kind: str = "slides",
    filename: str = "deck.pdf",
) -> dict:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": (filename, data, "application/pdf")},
        data={"kind": kind},
    )
    assert res.status_code == 201, res.text
    return res.json()


def set_topics(client: TestClient, course_id: str) -> dict[str, str]:
    """Replace the fake topics with ``TOPICS`` linked to their slides. Returns name -> id."""
    cid = uuid.UUID(course_id)
    with client.app.state.sessionmaker() as session:
        session.execute(delete(Topic).where(Topic.course_id == cid))
        slides = {
            s.title: s
            for s in session.scalars(
                select(Slide)
                .join(Document, Document.id == Slide.document_id)
                .where(Slide.course_id == cid, Document.kind == "slides")
            )
        }
        ids: dict[str, str] = {}
        for order, (name, (_words, titles)) in enumerate(TOPICS.items()):
            topic = Topic(
                course_id=cid, name=name, description=f"About {name.lower()}.", order=order
            )
            session.add(topic)
            session.flush()
            for title in titles:
                session.add(TopicSlide(topic_id=topic.id, slide_id=slides[title].id))
            ids[name] = str(topic.id)
        session.commit()
    return ids


@dataclass
class PaperCourse:
    course: dict
    deck: dict
    paper: dict
    topics: dict[str, str]
    llm: ScriptedLLM

    @property
    def course_id(self) -> str:
        return self.course["id"]


def course_with_paper(
    client: TestClient,
    *,
    title: str = "Probability",
    responders: dict[str, Responder] | None = None,
    pages: list[list[str]] | None = None,
    filename: str = "final_fall_2019.pdf",
) -> PaperCourse:
    llm = ScriptedLLM(responders={TopicMapping.__name__: keyword_mapper, **(responders or {})})
    client.app.state.services.llm = llm
    res = client.post("/courses", json={"title": title})
    assert res.status_code == 201, res.text
    course = res.json()
    deck = upload(client, course, pdfgen.deck(pdfgen.TOPIC_SLIDES))
    topics = set_topics(client, course["id"])
    paper = upload(
        client,
        course,
        pdfgen.paper(pages or pdfgen.PAPER_PAGES),
        kind="past_paper",
        filename=filename,
    )
    return PaperCourse(course, deck, paper, topics, llm)


def questions(client: TestClient, document_id: str) -> dict[str, dict]:
    res = client.get(f"/documents/{document_id}/questions")
    assert res.status_code == 200, res.text
    return {q["label"]: q for q in res.json()}


def other_users_course(client: TestClient) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """(course id, past-paper document id, question id) owned by someone else."""
    with client.app.state.sessionmaker() as session:
        other = User(email=f"other-{uuid.uuid4().hex[:8]}@example.com")
        course = Course(user=other, title="Not yours")
        doc = Document(
            course=course,
            kind="past_paper",
            filename="x.pdf",
            content_type="application/pdf",
            size_bytes=1,
            storage_key="documents/missing.pdf",
            page_count=1,
        )
        session.add_all([other, course, doc])
        session.flush()
        q = Question(document_id=doc.id, course_id=course.id, label="1", text="Q", page=1)
        session.add(q)
        session.commit()
        return course.id, doc.id, q.id
