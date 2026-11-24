"""A small synthetic course (generated PDFs, labels, gold answers) and a scripted offline model.

This exists so the whole harness can run with no network and no API key, in a test or as a
smoke run (``python -m eval.run --fixture``). Everything about it is made up:

- the deck, the three exam papers, the labels and the gold answers are written by this file;
- ``FixtureLLM`` is not a real model. It returns canned topics, notes, mappings and answers,
  with a few deliberate mistakes so the metrics are not all 100%.

So the numbers it produces prove that the harness works. They say nothing about Lemma. Real
numbers need a real API key and your own hand-labelled data (see eval/README.md).

``python -m eval.fixture --out DIR`` writes the input files only, as examples of the formats.
"""

import argparse
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
from pydantic import BaseModel

from app.ai.base import Usage, prompt_text
from app.ai.fake import FakeLLM
from app.config import Settings
from app.services import Services

DECK_NAME = "probability_slides.pdf"

DECK: list[tuple[str, list[str]]] = [
    ("Sample spaces", ["outcomes and events", "probability axioms", "disjoint events"]),
    (
        "Counting rules",
        ["product rule", "permutations: n! orderings", "3 people in a row: 3! = 6"],
    ),
    (
        "Combinations and subsets",
        [
            "C(n,k) = n!/(k!(n-k)!)",
            "C(4,2) = 6 combinations",
            "subsets of size 3 from 5: C(5,3) = 10",
        ],
    ),
    (
        "Conditional probability",
        ["P(A|B) = P(A and B)/P(B)", "total probability theorem", "independence"],
    ),
    (
        "Bayes rule",
        [
            "P(A|B) = P(B|A)P(A)/P(B)",
            "disease prevalence and test sensitivity",
            "base rates matter",
        ],
    ),
    ("Random variables", ["discrete random variable", "PMF p(x)", "CDF"]),
    (
        "Expected value",
        ["E[X] = sum of x p(x)", "fair die: E[X] = 3.5", "linearity of expectation"],
    ),
    (
        "Poisson distribution",
        [
            "rate lambda arrivals per hour",
            "P(N=k) = e^-lambda lambda^k / k!",
            "lambda 2: P(N=0) = 0.1353",
        ],
    ),
    ("Historical aside", ["Poisson studied horse-kick deaths", "named after Simeon Poisson"]),
]

TOPICS = {
    "Counting": [2, 3],
    "Conditional probability": [4, 5],
    "Random variables": [6, 7, 8],
}

DISEASE = "A disease has prevalence 1 percent. A test detects it with probability 0.9 and gives a"
DISEASE_Q = "false positive with probability 0.1. Find P(disease | positive)."

#: file name -> pages -> lines. One question per label; marks in square brackets.
PAPERS: dict[str, list[list[str]]] = {
    "final_fall_2019.pdf": [
        [
            "Probability Final Exam, Fall 2019",
            "Answer all questions. Calculators are allowed.",
            "1. Counting. [6 marks]",
            "(a) How many combinations of 2 items from 4 are there? [3 marks]",
            "(b) How many subsets of size 3 from 5 are there? [3 marks]",
            "2. Conditional probability. [6 marks]",
            f"(a) {DISEASE}",
            f"{DISEASE_Q} [6 marks]",
        ]
    ],
    "final_fall_2020.pdf": [
        [
            "Probability Final Exam, Fall 2020",
            "1. Arrivals follow a Poisson distribution with rate lambda 2 per hour.",
            "(a) Find the probability of no arrivals in one hour. [4 marks]",
            "(b) Find the expected number of arrivals in 3 hours. [2 marks]",
            "2. Conditional probability. [4 marks]",
            "(a) State Bayes rule and the total probability theorem. [4 marks]",
        ]
    ],
    "final_fall_2021.pdf": [
        [
            "Probability Final Exam, Fall 2021",
            "1. Random variables. [6 marks]",
            "(a) A fair die is rolled. Find the expected value of the outcome. [3 marks]",
            "(b) Define a discrete random variable. [3 marks]",
            "2. Counting. [4 marks]",
            "(a) In how many ways can 3 people be arranged in a row? [4 marks]",
        ]
    ],
}

#: (paper, label) -> gold topic names. The disease question has two on purpose: the scripted
#: mapper finds only one, so recall is below 1.
LABELS: dict[tuple[str, str], list[str]] = {
    ("final_fall_2019.pdf", "1(a)"): ["Counting"],
    ("final_fall_2019.pdf", "1(b)"): ["Counting"],
    ("final_fall_2019.pdf", "2(a)"): ["Conditional probability", "Random variables"],
    ("final_fall_2020.pdf", "1(a)"): ["Random variables"],
    ("final_fall_2020.pdf", "1(b)"): ["Random variables"],
    ("final_fall_2020.pdf", "2(a)"): ["Conditional probability"],
    ("final_fall_2021.pdf", "1(a)"): ["Random variables"],
    ("final_fall_2021.pdf", "1(b)"): ["Random variables"],
    ("final_fall_2021.pdf", "2(a)"): ["Counting"],
}


@dataclass(frozen=True)
class Script:
    """What the scripted model says about one gold question."""

    key: str  # a phrase from the question text
    gold: str
    rag: str  # Lemma's draft, with slides
    bare: str  # the draft with no slides
    plain: str  # the plain-chat baseline
    code: str  # the verifier's program (prints the true value)
    needs_context: bool = False  # the verifier only trusts a program it can ground in context


SCRIPTS = [
    Script("combinations of 2 items from 4", "6", "6", "6", "6", "v = math.comb(4, 2)"),
    Script("subsets of size 3 from 5", "10", "12", "15", "10", "v = math.comb(5, 3)"),
    Script("no arrivals in one hour", "0.1353", "0.1353", "0.5", "0.135", "v = math.exp(-2)", True),
    Script(
        "P(disease | positive)",
        "0.0833",
        "0.0833",
        "0.9",
        "0.9",
        "v = 0.01 * 0.9 / (0.01 * 0.9 + 0.99 * 0.1)",
    ),
    Script("expected value of the outcome", "3.5", "3.5", "3.5", "3.5", "v = sum(range(1, 7)) / 6"),
]

GOLD_ANSWERS: list[dict[str, Any]] = [
    {"id": "g1", "paper": "final_fall_2019.pdf", "label": "1(a)", "gold": "6"},
    {"id": "g2", "paper": "final_fall_2019.pdf", "label": "1(b)", "gold": "10"},
    {"id": "g3", "paper": "final_fall_2020.pdf", "label": "1(a)", "gold": "0.1353"},
    # Inline question text instead of a reference to a segmented question.
    {"id": "g4", "question": f"{DISEASE} {DISEASE_Q}", "gold": "0.0833", "marks": 6},
    {"id": "g5", "paper": "final_fall_2021.pdf", "label": "1(a)", "gold": "3.5"},
]


# -- the files -------------------------------------------------------------------------------


def deck_pdf() -> bytes:
    doc = pymupdf.open()
    for title, body in DECK:
        page = doc.new_page(width=792, height=612)
        page.insert_text((40, 70), title, fontsize=24)
        for i, line in enumerate(body):
            page.insert_text((60, 130 + 34 * i), f"- {line}", fontsize=16)
    return doc.tobytes()


def paper_pdf(pages: list[list[str]]) -> bytes:
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page(width=612, height=792)
        for i, line in enumerate(lines):
            page.insert_text((56, 60 + 22 * i), line, fontsize=11)
    return doc.tobytes()


def labels_file() -> dict[str, Any]:
    return {
        "version": 1,
        "questions": [
            {"paper": paper, "label": label, "topics": topics}
            for (paper, label), topics in LABELS.items()
        ],
    }


def write_inputs(directory: Path) -> dict[str, Path]:
    """Write the PDFs and the hand-made inputs. Returns their paths by role."""
    directory.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {"deck": directory / DECK_NAME}
    paths["deck"].write_bytes(deck_pdf())
    for name, pages in PAPERS.items():
        (directory / name).write_bytes(paper_pdf(pages))
    paths["papers"] = directory
    paths["labels"] = directory / "labels.json"
    paths["labels"].write_text(json.dumps(labels_file(), indent=2), encoding="utf-8")
    paths["gold"] = directory / "gold_answers.json"
    paths["gold"].write_text(
        json.dumps({"version": 1, "answers": GOLD_ANSWERS}, indent=2), encoding="utf-8"
    )
    ocr = directory / "ocr_gt"
    ocr.mkdir(exist_ok=True)
    paths["ocr_gt"] = ocr
    # Ground truth is the text as typed, one line per row.
    (ocr / "final_fall_2019.p1.txt").write_text(
        "\n".join(PAPERS["final_fall_2019.pdf"][0]), encoding="utf-8"
    )
    return paths


# -- the scripted model ----------------------------------------------------------------------

_SLIDE_LINE = re.compile(r"^\[(\d+)\] ([^:\n]+):", re.MULTILINE)
_CANDIDATE = re.compile(r"^\[(\d+)\] ([^:\n]+):", re.MULTILINE)
_MAP_WORDS = {
    "Counting": ("combination", "subset", "permut", "arranged", "counting"),
    "Conditional probability": ("disease", "bayes", "conditional", "total probability"),
    "Random variables": ("poisson", "expected", "random variable", "arrival"),
}


def _script_for(text: str) -> Script | None:
    return next((s for s in SCRIPTS if s.key in text), None)


@dataclass
class FixtureLLM(FakeLLM):
    """FakeLLM with canned, slightly flawed answers for the fixture course."""

    provider: str = "fake"
    fixture: bool = field(default=True, repr=False)

    def generate_json(  # type: ignore[override]
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Any,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Usage]:
        name = schema.__name__
        text = prompt_text(prompt)
        reply = {
            "TopicPlan": self._topics,
            "TopicMapping": self._mapping,
            "NotesDraft": self._notes,
            "AnswerDraft": self._draft,
            "SolutionProgram": self._program,
            "BaselineNotes": self._baseline_notes,
            "BaselineAnswer": self._baseline_answer,
        }.get(name)
        if reply is None:
            return super().generate_json(
                system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
            )
        self.calls.append({"method": "generate_json", "schema": schema, "tier": tier})
        data = reply(system, text)
        obj = schema.model_validate(data)
        return obj, Usage(
            model=self.model_for(tier),
            provider=self.provider,
            input_tokens=max(1, len(system + text) // 4),
            output_tokens=max(1, len(obj.model_dump_json()) // 4),
        )

    # Each responder gets (system, prompt text) and returns the schema's fields.

    def _topics(self, _system: str, text: str) -> dict[str, Any]:
        numbers = {title: int(n) for n, title in _SLIDE_LINE.findall(text)}
        out = []
        for name, deck_slides in TOPICS.items():
            refs = [numbers[DECK[i - 1][0]] for i in deck_slides if DECK[i - 1][0] in numbers]
            out.append(
                {
                    "name": name,
                    "description": f"Slides on {name.lower()}.",
                    "slide_refs": refs,
                }
            )
        return {"topics": out}

    def _mapping(self, _system: str, text: str) -> dict[str, Any]:
        question = text.split("Candidate topics", 1)[0].lower()
        section = text.split("Candidate topics", 1)[1].split("Slides found by search", 1)[0]
        picks = []
        for ref, name in _CANDIDATE.findall(section):
            if any(w in question for w in _MAP_WORDS.get(name.strip(), ())):
                picks.append({"topic_ref": int(ref), "confidence": 0.9, "slide_refs": []})
        return {"topics": picks}

    def _notes(self, _system: str, text: str) -> dict[str, Any]:
        points, skipped = [], []
        for ref, title in _SLIDE_LINE.findall(text):
            if title.strip() == "Historical aside":
                skipped.append({"slide_ref": int(ref), "reason": "an aside with nothing to revise"})
            else:
                points.append({"text": f"Revise: {title.strip()}.", "slide_refs": [int(ref)]})
        return {"points": points, "skipped": skipped}

    def _draft(self, _system: str, text: str) -> dict[str, Any]:
        script = _script_for(text)
        grounded = "No slides matched" not in text
        if script is None:
            return {"answer": "See the slides.", "final_answer": None, "slide_refs": []}
        return {
            "answer": "Worked answer from the slides [1]." if grounded else "From memory.",
            "final_answer": script.rag if grounded else script.bare,
            "slide_refs": [1] if grounded else [],
        }

    def _program(self, _system: str, text: str) -> dict[str, Any]:
        script = _script_for(text)
        if script is None or (script.needs_context and "<context>" not in text):
            return {"verifiable": False, "reason": "not enough to compute", "code": ""}
        code = (
            "import json, math\n"
            f"{script.code}\n"
            'print(json.dumps({"value": v, "unit": None, "exact": None}))\n'
        )
        return {"verifiable": True, "reason": "closed form", "code": code}

    def _baseline_notes(self, system: str, _text: str) -> dict[str, Any]:
        numbers = [int(n) for n, _t in re.findall(r"^\[(\d+)\] (.*)$", system, re.MULTILINE)]
        # Plain chat reads the whole course but only writes up the first five slides, and
        # cites one slide that does not exist.
        points = [{"text": f"Note on slide {n}.", "slides": [n]} for n in numbers[:5]]
        points.append({"text": "A claim with a made-up citation.", "slides": [99]})
        return {"sections": [{"heading": "Course notes", "points": points}]}

    def _baseline_answer(self, _system: str, text: str) -> dict[str, Any]:
        script = _script_for(text)
        return {
            "answer": "Working shown.",
            "final_answer": script.plain if script else None,
            "slides": [1],
        }


# -- the course ------------------------------------------------------------------------------


@dataclass
class FixtureCourse:
    services: Services
    course_id: Any
    inputs: dict[str, Path]
    workdir: Path
    _client: Any
    _owns_workdir: bool

    def close(self) -> None:
        self._client.__exit__(None, None, None)
        if self._owns_workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)

    def __enter__(self) -> "FixtureCourse":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def build_fixture(workdir: Path | None = None) -> FixtureCourse:
    """Create a temporary database and storage, then build the fixture course through the real
    API routes (upload, ingest, topics, segmentation, mapping, notes) with ``FixtureLLM``."""
    from alembic import command
    from alembic.config import Config
    from fastapi.testclient import TestClient

    from app.main import create_app
    from eval import API_DIR

    owns = workdir is None
    workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="lemma-eval-"))
    inputs = write_inputs(workdir / "inputs")
    url = f"sqlite:///{(workdir / 'fixture.db').as_posix()}"
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    settings = Settings(
        database_url=url,
        storage_dir=workdir / "storage",
        ai_provider="fake",
        ai_backends="",
        anthropic_api_key=None,
        embedder="local",
        voyage_api_key=None,
        inline_jobs=True,
        job_retry_base_seconds=0.0,
    )
    client = TestClient(create_app(settings))
    client.__enter__()
    try:
        services: Services = client.app.state.services
        services.llm = FixtureLLM()

        def upload(path: Path, kind: str) -> None:
            res = client.post(
                f"/courses/{course_id}/documents",
                files={"file": (path.name, path.read_bytes(), "application/pdf")},
                data={"kind": kind},
            )
            assert res.status_code == 201, res.text

        res = client.post("/courses", json={"title": "Synthetic probability course"})
        assert res.status_code == 201, res.text
        course_id = res.json()["id"]
        upload(inputs["deck"], "slides")
        for name in PAPERS:
            upload(inputs["papers"] / name, "past_paper")
        res = client.post(f"/courses/{course_id}/study-notes/generate")
        assert res.status_code == 202, res.text
        import uuid

        return FixtureCourse(services, uuid.UUID(course_id), inputs, workdir, client, owns)
    except BaseException:
        client.__exit__(None, None, None)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the synthetic fixture's input files.")
    parser.add_argument("--out", type=Path, required=True, help="directory to write into")
    args = parser.parse_args(argv)
    paths = write_inputs(args.out)
    print(
        f"Wrote the fixture inputs to {args.out}: {', '.join(sorted(p.name for p in args.out.iterdir()))}"
    )
    print(
        f"labels: {paths['labels']}\ngold answers: {paths['gold']}\nOCR ground truth: {paths['ocr_gt']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
