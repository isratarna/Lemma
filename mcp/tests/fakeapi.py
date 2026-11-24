"""A small in-memory stand-in for Lemma's HTTP API, served through httpx's MockTransport.

It speaks the real response shapes (see ``api/app/schemas.py``) for the endpoints the MCP
tools call, keeps just enough state to make polling meaningful, and records every request.
No network is ever touched.
"""

import json
import re
from collections.abc import Callable
from typing import Any

import httpx2 as httpx

COURSE = "11111111-1111-4111-8111-111111111111"
SLIDES_DOC = "22222222-2222-4222-8222-222222222222"
PAPER_DOC = "33333333-3333-4333-8333-333333333333"
TOPIC_A = "44444444-4444-4444-8444-444444444444"
TOPIC_B = "55555555-5555-4555-8555-555555555555"
SLIDE_1 = "66666666-6666-4666-8666-666666666661"
SLIDE_2 = "66666666-6666-4666-8666-666666666662"
SLIDE_3 = "66666666-6666-4666-8666-666666666663"
QUESTION = "77777777-7777-4777-8777-777777777777"
QUIZ = "88888888-8888-4888-8888-888888888888"
ITEM = "99999999-9999-4999-8999-999999999999"
NEW_DOC = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
JOB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
FEEDBACK = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
NOW = "2026-11-24T10:00:00Z"


def slide(sid: str, doc: str, number: int, title: str, text: str) -> dict[str, Any]:
    return {
        "id": sid,
        "document_id": doc,
        "page": number,
        "index_on_page": 0,
        "bbox": [0, 0, 1, 1],
        "number": number,
        "title": title,
        "text": text,
        "ocr_used": False,
    }


SLIDES = [
    slide(SLIDE_1, SLIDES_DOC, 1, "Bayes rule", "P(A|B) = P(B|A) P(A) / P(B). " * 10),
    slide(SLIDE_2, SLIDES_DOC, 2, "Binomial", "The binomial distribution counts successes."),
    slide(SLIDE_3, SLIDES_DOC, 3, None, "Expected value is linear."),
]


def doc(did: str, kind: str, filename: str, **over: Any) -> dict[str, Any]:
    base = {
        "id": did,
        "course_id": COURSE,
        "kind": kind,
        "filename": filename,
        "page_count": 3,
        "status": "ready",
        "progress": 1.0,
        "error": None,
        "slide_count": 3,
        "created_at": NOW,
    }
    return base | over


def job(status: str, progress: float = 0.0, kind: str = "generate_notes", **over: Any) -> dict:
    base = {
        "id": JOB,
        "kind": kind,
        "status": status,
        "progress": progress,
        "error": None,
        "attempts": 1,
        "max_attempts": 3,
        "course_id": COURSE,
        "document_id": None,
        "created_at": NOW,
        "started_at": None,
        "finished_at": None,
    }
    return base | over


def coverage(**over: Any) -> dict[str, Any]:
    base = {
        "course_id": COURSE,
        "generated": True,
        "complete": False,
        "total_slides": 3,
        "slides_with_text": 3,
        "cited_slides": 2,
        "percent_cited": 66.666,
        "skipped": [
            {
                "slide_id": SLIDE_3,
                "document_id": SLIDES_DOC,
                "number": 3,
                "title": None,
                "reason": "only a formula list",
            }
        ],
        "no_text": [],
        "missing": [
            {
                "slide_id": SLIDE_2,
                "document_id": SLIDES_DOC,
                "number": 2,
                "title": "Binomial",
                "reason": None,
            }
        ],
        "invalid_citations_dropped": 1,
    }
    return base | over


def question(**over: Any) -> dict[str, Any]:
    base = {
        "id": QUESTION,
        "document_id": PAPER_DOC,
        "course_id": COURSE,
        "parent_id": None,
        "label": "1(a)",
        "order": 1,
        "text": "A test has 90% sensitivity. Find P(disease | positive).",
        "marks": 5.0,
        "page": 1,
        "has_figure": False,
        "is_leaf": True,
        "topics": [
            {
                "topic_id": TOPIC_A,
                "name": "Bayes",
                "source": "auto",
                "confidence": 0.91,
                "slide_ids": [SLIDE_1],
            }
        ],
        "topic_source": "auto",
        "auto_topics": [],
        "answer": {
            "answer": "By Bayes rule [1] the answer is 0.5.",
            "final_answer": "0.5",
            "slide_ids": [SLIDE_1],
            "verifier_enabled": True,
            "verdict": "agrees",
            "verifier_reason": None,
            "computed": "0.5",
            "corrected_answer": None,
            "grading_answer": "0.5",
            "model": "fake-smart",
            "created_at": NOW,
        },
    }
    return base | over


class FakeLemma:
    """Route table and state. ``responses`` overrides a route: ``{(verb, path): (code, json)}``."""

    def __init__(self, *, token: str | None = None) -> None:
        self.expected_token = token
        self.requests: list[httpx.Request] = []
        self.responses: dict[tuple[str, str], tuple[int, Any] | Callable[..., Any]] = {}
        self.uploads: list[dict[str, Any]] = []
        self.doc_polls = 0
        self.job_polls = 0
        self.quiz_polls = 0
        self.verify_supported = True
        self.notes_generated = True
        self.exam_date: str | None = None

    # -- plumbing -----------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def calls(self, method: str, path_re: str) -> list[httpx.Request]:
        return [
            r for r in self.requests if r.method == method and re.fullmatch(path_re, r.url.path)
        ]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        sent = request.headers.get("authorization")
        if self.expected_token is not None and sent != f"Bearer {self.expected_token}":
            return httpx.Response(
                401,
                json={"detail": "Not authenticated"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        key = (request.method, request.url.path)
        if key in self.responses:
            override = self.responses[key]
            if callable(override):
                return override(request)
            status, body = override
            return httpx.Response(status, json=body)
        for (method, pattern), fn in self.routes().items():
            m = re.fullmatch(pattern, request.url.path)
            if m and method == request.method:
                result = fn(request, *m.groups())
                if isinstance(result, httpx.Response):
                    return result
                status, body = result
                return httpx.Response(status, json=body)
        return httpx.Response(404, json={"detail": "Not Found"})

    # -- routes -------------------------------------------------------------------------

    def routes(self) -> dict[tuple[str, str], Callable[..., Any]]:
        u = r"([0-9a-f-]{36})"
        return {
            ("GET", "/courses"): lambda r: (
                200,
                [{"id": COURSE, "title": "Probability", "created_at": NOW}],
            ),
            ("POST", "/courses"): lambda r: (
                201,
                {"id": COURSE, "title": json.loads(r.content)["title"], "created_at": NOW},
            ),
            ("GET", rf"/courses/{u}/documents"): lambda r, c: (
                200,
                [
                    doc(SLIDES_DOC, "slides", "lecture1.pdf"),
                    doc(PAPER_DOC, "past_paper", "exam2020.pdf"),
                ],
            ),
            ("POST", rf"/courses/{u}/documents"): self.upload,
            ("GET", rf"/documents/{u}"): self.get_document,
            ("GET", rf"/documents/{u}/slides"): lambda r, d: (
                200,
                SLIDES if d == SLIDES_DOC else [],
            ),
            ("GET", rf"/jobs/{u}"): self.get_job,
            ("GET", rf"/courses/{u}/search"): self.search,
            ("GET", rf"/courses/{u}/topics"): lambda r, c: (
                200,
                [
                    {
                        "id": TOPIC_A,
                        "course_id": COURSE,
                        "name": "Bayes",
                        "description": "Conditional probability and Bayes rule",
                        "order": 1,
                        "slide_ids": [SLIDE_1],
                        "backfilled_slide_ids": [],
                    },
                    {
                        "id": TOPIC_B,
                        "course_id": COURSE,
                        "name": "Distributions",
                        "description": "Binomial and expectation",
                        "order": 2,
                        "slide_ids": [SLIDE_2, SLIDE_3],
                        "backfilled_slide_ids": [],
                    },
                ],
            ),
            ("POST", rf"/courses/{u}/study-notes/generate"): lambda r, c: (
                202,
                job("queued", kind="generate_notes"),
            ),
            ("GET", rf"/courses/{u}/study-notes"): self.study_notes,
            ("GET", rf"/courses/{u}/coverage"): lambda r, c: (200, coverage()),
            ("POST", rf"/courses/{u}/verify-answer"): self.verify,
            ("GET", rf"/courses/{u}/papers"): lambda r, c: (
                200,
                [
                    {
                        "document_id": PAPER_DOC,
                        "course_id": COURSE,
                        "filename": "exam2020.pdf",
                        "title": "Final 2020",
                        "year": 2020,
                        "term": "fall",
                        "exam_type": "final",
                        "edited": False,
                        "segmenter": "llm",
                        "segmented_at": NOW,
                        "question_count": 1,
                    }
                ],
            ),
            ("GET", rf"/documents/{u}/questions"): lambda r, d: (200, [question()]),
            ("GET", rf"/courses/{u}/questions"): self.course_questions,
            ("GET", rf"/questions/{u}"): lambda r, q: (
                200,
                question()
                | {"full_text": "Stem. A test has 90% sensitivity.", "verification": None},
            ),
            ("POST", rf"/courses/{u}/questions/map"): lambda r, c: (
                202,
                job("queued", kind="map_questions"),
            ),
            ("GET", rf"/courses/{u}/trends"): self.trends,
            ("GET", rf"/courses/{u}/trends/backtest"): self.backtest,
            ("POST", rf"/courses/{u}/quizzes"): lambda r, c: (202, self.quiz("building")),
            ("GET", rf"/quizzes/{u}"): self.get_quiz,
            ("POST", rf"/quizzes/{u}/items/{u}/attempts"): self.attempt,
            ("PUT", rf"/courses/{u}/exam"): self.put_exam,
            ("GET", rf"/courses/{u}/plan"): self.plan,
            ("GET", rf"/courses/{u}/triage"): self.triage,
            ("POST", rf"/documents/{u}/note-check"): lambda r, d: (
                202,
                job("queued", kind="check_notes", document_id=SLIDES_DOC),
            ),
            ("GET", rf"/documents/{u}/note-feedback"): self.note_feedback,
        }

    def upload(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        body = request.content
        self.uploads.append(
            {
                "content_type": request.headers.get("content-type", ""),
                "has_pdf": b"%PDF-" in body,
                "has_kind": b'name="kind"' in body and b"past_paper" in body,
                "filename_ok": b'filename="syllabus.pdf"' in body,
            }
        )
        return 201, doc(NEW_DOC, "past_paper", "syllabus.pdf", status="uploaded", progress=0.0)

    def get_document(self, request: httpx.Request, doc_id: str) -> tuple[int, Any]:
        if doc_id == NEW_DOC:
            self.doc_polls += 1
            if self.doc_polls < 2:
                return 200, doc(
                    NEW_DOC, "past_paper", "syllabus.pdf", status="processing", progress=0.5
                )
            return 200, doc(NEW_DOC, "past_paper", "syllabus.pdf")
        if doc_id == SLIDES_DOC:
            return 200, doc(SLIDES_DOC, "slides", "lecture1.pdf")
        if doc_id == PAPER_DOC:
            return 200, doc(PAPER_DOC, "past_paper", "exam2020.pdf")
        return 404, {"detail": "Document not found"}

    def get_job(self, request: httpx.Request, job_id: str) -> tuple[int, Any]:
        self.job_polls += 1
        if self.job_polls == 1:
            return 200, job("running", 0.4)
        return 200, job("done", 1.0, finished_at=NOW)

    def search(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        q = request.url.params.get("q", "")
        hits = [
            {"slide": SLIDES[0], "score": 0.9, "snippet": f"…{q}…"},
            {"slide": SLIDES[1], "score": 0.3, "snippet": "binomial"},
        ]
        return 200, hits

    def study_notes(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        if not self.notes_generated:
            return 200, {
                "course_id": COURSE,
                "generated_at": None,
                "sections": [],
                "coverage": coverage(generated=False, cited_slides=0, percent_cited=0.0),
            }
        return 200, {
            "course_id": COURSE,
            "generated_at": NOW,
            "sections": [
                {
                    "id": TOPIC_A,
                    "topic_id": TOPIC_A,
                    "heading": "Bayes",
                    "order": 1,
                    "points": [
                        {"text": "Bayes rule inverts conditionals.", "slide_ids": [SLIDE_1]}
                    ],
                    "skipped": [{"slide_id": SLIDE_3, "reason": "only a formula list"}],
                },
                {
                    "id": TOPIC_B,
                    "topic_id": TOPIC_B,
                    "heading": "Distributions",
                    "order": 2,
                    "points": [{"text": "Expectation is linear.", "slide_ids": [SLIDE_3]}],
                    "skipped": [],
                },
            ],
            "coverage": coverage(),
        }

    def verify(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        if not self.verify_supported:
            return 404, {"detail": "Not Found"}
        body = json.loads(request.content)
        right = body["answer"].strip() == "0.5"
        return 200, {
            "verdict": "agrees" if right else "disagrees",
            "reason": "matches" if right else "the computed value is 0.5",
            "computed": "0.5",
            "corrected_answer": None if right else "0.5",
            "solutions_agree": True,
            "duration_ms": 120,
        }

    def course_questions(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        topic = request.url.params.get("topic_id")
        qs = [question()]
        if topic and topic != TOPIC_A:
            qs = []
        return 200, qs

    def trends(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        def topic(tid: str, name: str, rank: int, direction: str) -> dict[str, Any]:
            return {
                "topic_id": tid,
                "name": name,
                "rank": rank,
                "papers_with_topic": 3,
                "frequency": 0.75,
                "total_marks": 30.0,
                "marks_share": 0.4,
                "trend_score": 0.4,
                "trend_slope": 0.01,
                "direction": direction,
                "last_seen": [2020, 2],
                "sittings_since_seen": 0,
                "predict_score": 0.8123456,
            }

        return 200, {
            "course_id": COURSE,
            "n_papers": 4,
            "n_sittings": 4,
            "total_marks": 100.0,
            "unmapped_marks_share": 0.05,
            "half_life_sittings": 3.0,
            "papers": [],
            "papers_skipped": [],
            "topics": [
                topic(TOPIC_B, "Distributions", 2, "falling"),
                topic(TOPIC_A, "Bayes", 1, "rising"),
            ],
            "exam_weights": {},
        }

    def backtest(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        assert request.url.params["mode"] == "rolling"
        return 200, {
            "course_id": COURSE,
            "k": int(request.url.params["k"]),
            "mode": "rolling",
            "folds": [{"held_out_document_id": PAPER_DOC}],
            "mean_precision": 0.6,
            "mean_recall": 0.5,
            "baseline_mean_precision": 0.4,
            "baseline_mean_recall": 0.3,
            "random_mean_precision": 0.2,
            "topic_names": {},
        }

    def quiz(self, status: str) -> dict[str, Any]:
        items = []
        if status == "ready":
            items = [
                {
                    "id": ITEM,
                    "position": 1,
                    "source": "past_paper",
                    "question_id": QUESTION,
                    "prompt": "Find P(disease | positive).",
                    "marks": 5.0,
                    "topic_ids": [TOPIC_A],
                    "answer_kind": "numeric",
                    "slide_ids": [SLIDE_1],
                    "attempts": [],
                    "best_credit": None,
                    "reference_answer": None,
                    "final_answer": None,
                    "verdict": None,
                }
            ]
        return {
            "id": QUIZ,
            "course_id": COURSE,
            "mode": "mixed",
            "size": 1,
            "topic_ids": [],
            "status": status,
            "error": None,
            "notes": [],
            "job_id": JOB,
            "created_at": NOW,
            "items": items,
        }

    def get_quiz(self, request: httpx.Request, quiz_id: str) -> tuple[int, Any]:
        self.quiz_polls += 1
        return 200, self.quiz("building" if self.quiz_polls < 2 else "ready")

    def attempt(self, request: httpx.Request, quiz_id: str, item_id: str) -> tuple[int, Any]:
        answer = json.loads(request.content)["answer"]
        ok = answer.strip() == "0.5"
        return 200, {
            "attempt": {
                "id": ITEM,
                "quiz_item_id": ITEM,
                "question_id": QUESTION,
                "answer": answer,
                "credit": 1.0 if ok else 0.0,
                "correct": ok,
                "method": "numeric",
                "feedback": "Correct." if ok else "Not quite.",
                "answered_at": NOW,
            },
            "reference_answer": "0.5",
            "final_answer": "0.5",
            "knowledge": [
                {
                    "topic_id": TOPIC_A,
                    "name": "Bayes",
                    "p_known_before": 0.2,
                    "p_known_after": 0.45678,
                    "attempts": 1,
                }
            ],
            "mistake_card": None,
            "mistake_card_created": not ok,
        }

    def exam(self, exam_date: str | None, *, saved: bool) -> dict[str, Any]:
        return {
            "course_id": COURSE,
            "exam_date": exam_date,
            "hours_per_day": 2.0,
            "timezone": "UTC",
            "day_overrides": {},
            "today": "2026-11-24",
            "days_left": 10 if exam_date else None,
            "saved": saved,
            "updated_at": None,
        }

    def put_exam(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        self.exam_date = json.loads(request.content)["exam_date"]
        return 200, self.exam(self.exam_date, saved=True)

    def plan(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        if self.exam_date is None:
            return 200, {
                "course_id": COURSE,
                "exam": self.exam(None, saved=False),
                "plan": None,
                "inputs": [],
                "papers_used": 0,
                "notes": [],
            }
        days = [
            {
                "date": f"2026-11-{25 + i}",
                "capacity_minutes": 120,
                "planned_minutes": 100,
                "is_light_day": False,
                "blocks": [
                    {
                        "date": f"2026-11-{25 + i}",
                        "kind": "learn",
                        "topic_id": TOPIC_A,
                        "topic_name": "Bayes",
                        "minutes": 60,
                        "reason": "High marks, weak so far",
                        "mastery_before": 0.2,
                        "mastery_after": 0.6,
                        "expected_gain": 0.07,
                        "unlocks": None,
                        "review_cards": 0,
                    }
                ],
            }
            for i in range(5)
        ]
        return 200, {
            "course_id": COURSE,
            "exam": self.exam(self.exam_date, saved=True),
            "plan": {
                "today": "2026-11-24",
                "exam_date": "2026-12-05",
                "days": days,
                "projected_mastery": {},
                "expected_score_before": 0.3,
                "expected_score_after": 0.7,
                "unused_minutes": 0,
                "unscheduled_reviews": 0,
                "topics_not_covered": [],
                "notes": ["Plan note"],
            },
            "inputs": [
                {
                    "topic_id": TOPIC_A,
                    "name": "Bayes",
                    "exam_weight": 0.5,
                    "mastery": 0.2,
                    "hours_to_learn": 2.0,
                    "slide_count": 1,
                }
            ],
            "papers_used": 4,
            "notes": [],
        }

    def triage(self, request: httpx.Request, course_id: str) -> tuple[int, Any]:
        entries = [
            {
                "rank": i + 1,
                "item_id": TOPIC_A,
                "kind": "topic",
                "topic_id": TOPIC_A,
                "label": f"Topic {i + 1}",
                "exam_weight": 0.3,
                "mastery": 0.2,
                "minutes_needed": 90,
                "minutes_allocated": 60,
                "expected_gain": 0.05,
                "marks_per_hour": 4.2,
                "mastery_after": 0.5,
                "cumulative_minutes": 60 * (i + 1),
                "above_cutoff": i < 2,
                "partial": False,
                "reason": "Worth many marks",
            }
            for i in range(4)
        ]
        hours = request.url.params.get("hours")
        return 200, {
            "course_id": COURSE,
            "today": "2026-11-24",
            "hours": float(hours) if hours else 2.0,
            "days": 3,
            "by": request.url.params.get("by", "topic"),
            "budget_minutes": 600,
            "used_minutes": 120,
            "cutoff_rank": 2,
            "expected_gain": 0.2,
            "gain_below_cutoff": 0.05,
            "minutes_per_day": 200,
            "entries": entries,
            "already_strong": [],
            "papers_used": 4,
            "notes": ["Triage note"],
        }

    def note_feedback(self, request: httpx.Request, doc_id: str) -> tuple[int, Any]:
        def row(fid: str, page: int, status: str, dismissed: bool) -> dict[str, Any]:
            return {
                "id": fid,
                "document_id": doc_id,
                "page": page,
                "side": "right",
                "status": status,
                "severity": "error" if status == "issue" else "info",
                "quote": "P(A|B) = P(A) P(B)",
                "message": "That is the formula for independent events.",
                "suggestion": "Use P(B|A) P(A) / P(B).",
                "slide_ids": [SLIDE_1],
                "confidence": 0.9,
                "stale": False,
                "dismissed": dismissed,
                "created_at": NOW,
            }

        rows = [
            row(FEEDBACK, 1, "issue", False),
            row("dddddddd-dddd-4ddd-8ddd-dddddddddddd", 2, "ok", False),
            row("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", 1, "issue", True),
        ]
        # Like the real route: dismissed findings only on request.
        if request.url.params.get("include_dismissed") != "true":
            rows = [r for r in rows if not r["dismissed"]]
        return 200, rows
