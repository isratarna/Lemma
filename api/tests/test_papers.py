"""Past papers: segmentation, metadata, topic mapping, labels + eval, reference answers with
the verifier on and off, trends, the slide errata, and scoping. All offline."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Job, LLMCall, Paper, Question, QuestionTopic, Slide, SlideIssueRow
from app.papers.answers import AnswerDraft
from app.papers.eval import evaluate_mapping
from app.papers.segment import normalise_label

from . import pdfgen
from .papers_helpers import (
    JsonSandbox,
    course_with_paper,
    other_users_course,
    program,
    questions,
    upload,
)

LEAVES = ["1(a)", "1(b)", "2", "3(a)", "3(b)(i)", "3(b)(ii)"]


# -- segmentation and metadata -----------------------------------------------------------


def test_past_paper_is_segmented_after_ingest(client: TestClient) -> None:
    pc = course_with_paper(client)
    qs = questions(client, pc.paper["id"])
    assert list(qs) == ["1", "1(a)", "1(b)", "2", "3", "3(a)", "3(b)", "3(b)(i)", "3(b)(ii)"]
    assert [label for label, q in qs.items() if q["is_leaf"]] == LEAVES
    assert qs["1(a)"]["parent_id"] == qs["1"]["id"]
    assert qs["3(b)(ii)"]["parent_id"] == qs["3(b)"]["id"]
    assert qs["1"]["marks"] == 6
    assert qs["1(a)"]["marks"] == 3
    assert qs["3"]["marks"] is None
    assert qs["3(a)"]["page"] == 2
    assert "binomial coefficient" in qs["1(b)"]["text"]

    with client.app.state.sessionmaker() as session:
        kinds = [j.kind for j in session.scalars(select(Job).order_by(Job.created_at))]
        paper = session.scalar(select(Paper))
    assert "segment_paper" in kinds
    assert "map_questions" in kinds
    # FakeLLM's questions are not in the paper text, so the regex segmenter was used.
    assert paper is not None
    assert paper.segmenter == "heuristic"

    res = client.get(f"/documents/{pc.paper['id']}/paper")
    assert res.status_code == 200, res.text
    meta = res.json()
    assert (meta["year"], meta["term"], meta["exam_type"]) == (2019, "Fall", "final")
    assert meta["question_count"] == 9
    assert meta["edited"] is False
    assert meta["segmenter"] == "heuristic"
    papers = client.get(f"/courses/{pc.course_id}/papers").json()
    assert [p["document_id"] for p in papers] == [pc.paper["id"]]


def test_llm_segmentation_is_used_when_grounded(client: TestClient) -> None:
    def segmenter(_system: str, _prompt: str) -> dict:
        return {
            "year": 2021,
            "term": "Spring",
            "exam_type": "midterm",
            "questions": [
                {
                    "label": "Q1",
                    "page": 1,
                    "text": "Counting with permutations and combinations.",
                    "marks": 6,
                },
                {
                    "label": "1 a",
                    "parent_label": "Q1",
                    "page": 1,
                    "text": "How many combinations of 2 items from 4 are there?",
                    "marks": 3,
                },
                {
                    "label": "Question 2",
                    "page": 1,
                    "text": "State Bayes rule and the total probability theorem.",
                    "marks": 4,
                },
            ],
        }

    pc = course_with_paper(client, responders={"PaperDraft": segmenter}, filename="paper.pdf")
    qs = questions(client, pc.paper["id"])
    assert list(qs) == ["1", "1(a)", "2"]
    assert qs["1(a)"]["parent_id"] == qs["1"]["id"]
    meta = client.get(f"/documents/{pc.paper['id']}/paper").json()
    assert meta["segmenter"] == "llm"
    assert (meta["year"], meta["term"], meta["exam_type"]) == (2021, "Spring", "midterm")


def test_paper_metadata_edit_survives_resegmentation(client: TestClient) -> None:
    pc = course_with_paper(client)
    url = f"/documents/{pc.paper['id']}/paper"
    res = client.patch(url, json={"year": 2018, "exam_type": "midterm"})
    assert res.status_code == 200, res.text
    assert (res.json()["year"], res.json()["term"], res.json()["exam_type"]) == (
        2018,
        "Fall",
        "midterm",
    )
    assert res.json()["edited"] is True
    assert client.patch(url, json={"exam_type": "exam"}).status_code == 422
    assert client.patch(url, json={"year": 1800}).status_code == 422
    assert client.patch(url, json={"colour": "red"}).status_code == 422

    before = questions(client, pc.paper["id"])
    res = client.post(f"/documents/{pc.paper['id']}/segment")
    assert res.status_code == 202, res.text
    assert res.json()["kind"] == "segment_paper"
    assert client.get(f"/jobs/{res.json()['id']}").json()["status"] == "done"
    after = questions(client, pc.paper["id"])
    assert {k: v["id"] for k, v in after.items()} == {k: v["id"] for k, v in before.items()}
    assert client.get(url).json()["year"] == 2018

    # Slide decks are not papers.
    assert client.get(f"/documents/{pc.deck['id']}/paper").status_code == 404
    assert client.get(f"/documents/{pc.deck['id']}/questions").status_code == 404


def test_label_normalisation() -> None:
    assert normalise_label("Q3 b ii") == "3(b)(ii)"
    assert normalise_label("Question 3(b)(ii)") == "3(b)(ii)"
    assert normalise_label("3.b.") == "3(b)"
    assert normalise_label("12") == "12"


# -- topic mapping -------------------------------------------------------------------------


def test_questions_are_mapped_to_topics(client: TestClient) -> None:
    pc = course_with_paper(client)
    qs = questions(client, pc.paper["id"])
    names = {label: [t["name"] for t in qs[label]["topics"]] for label in LEAVES}
    assert names == {
        "1(a)": ["Counting"],
        "1(b)": ["Counting"],
        "2": ["Conditional probability"],
        "3(a)": ["Random processes"],
        "3(b)(i)": ["Random processes"],
        "3(b)(ii)": ["Random processes"],
    }
    first = qs["1(a)"]["topics"][0]
    assert first["source"] == "auto"
    assert first["confidence"] == 0.9
    # The mapper got the topic list in system (prompt-cached) and the question in prompt.
    call = pc.llm.schema_calls("TopicMapping")[0]
    assert "Counting" in call["system"]
    assert "Random processes" in call["system"]
    assert "Question" in call["prompt"]
    assert "Candidate topics" in call["prompt"]
    assert all(c["tier"] == "fast" for c in pc.llm.schema_calls("TopicMapping"))
    # Parents are not mapped.
    assert qs["1"]["topics"] == []

    course_qs = client.get(f"/courses/{pc.course_id}/questions").json()
    assert len(course_qs) == 9
    rp = client.get(
        f"/courses/{pc.course_id}/questions", params={"topic_id": pc.topics["Random processes"]}
    ).json()
    assert [q["label"] for q in rp] == ["3(a)", "3(b)(i)", "3(b)(ii)"]


def test_manual_mapping_overrides_and_survives_remap(client: TestClient) -> None:
    pc = course_with_paper(client)
    q = questions(client, pc.paper["id"])["2"]
    url = f"/questions/{q['id']}/topics"
    res = client.put(url, json={"topic_ids": [pc.topics["Counting"], pc.topics["Counting"]]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert [t["name"] for t in body["topics"]] == ["Counting"]
    assert body["topic_source"] == "manual"
    assert [t["name"] for t in body["auto_topics"]] == ["Conditional probability"]

    res = client.post(f"/courses/{pc.course_id}/questions/map")
    assert res.status_code == 202, res.text
    again = client.get(f"/questions/{q['id']}").json()
    assert [t["name"] for t in again["topics"]] == ["Counting"]
    assert "State Bayes rule" in again["full_text"]

    assert client.put(url, json={"topic_ids": [str(uuid.uuid4())]}).status_code == 422
    res = client.put(url, json={"topic_ids": []})
    assert res.status_code == 200
    assert res.json()["topic_source"] == "auto"
    assert [t["name"] for t in res.json()["topics"]] == ["Conditional probability"]


# -- labels and the eval maths -----------------------------------------------------------


def test_evaluate_mapping_by_hand() -> None:
    gold = {"q1": ["A"], "q2": ["B"], "q3": ["A", "C"], "q4": ["C"], "q5": []}
    pred = {"q1": ["A"], "q2": ["A"], "q3": ["C", "B"], "q5": ["A"]}
    ev = evaluate_mapping(gold, pred)
    assert ev.n_questions == 4  # q5 has no gold label
    assert ev.n_predicted == 3  # q4 got nothing
    assert ev.exact_match == pytest.approx(1 / 4)
    assert ev.top1_accuracy == pytest.approx(2 / 4)  # q1 A, q3 C
    assert ev.jaccard == pytest.approx((1 + 0 + 1 / 3 + 0) / 4)
    # Pooled: tp = q1 A + q3 C = 2; predicted 1 + 1 + 2 = 4; gold 1 + 1 + 2 + 1 = 5.
    assert ev.micro_precision == pytest.approx(2 / 4)
    assert ev.micro_recall == pytest.approx(2 / 5)
    assert ev.micro_f1 == pytest.approx(2 * 0.5 * 0.4 / 0.9)
    per = {t.topic_id: t for t in ev.per_topic}
    # A: predicted q1 q2, gold q1 q3 -> p 1/2, r 1/2. B: predicted q3, gold q2 -> 0, 0.
    # C: predicted q3, gold q3 q4 -> p 1, r 1/2.
    assert (per["A"].precision, per["A"].recall) == (0.5, 0.5)
    assert (per["B"].precision, per["B"].recall, per["B"].f1) == (0.0, 0.0, 0.0)
    assert (per["C"].precision, per["C"].recall) == (1.0, 0.5)
    assert ev.macro_precision == pytest.approx((0.5 + 0 + 1) / 3)
    assert ev.macro_recall == pytest.approx((0.5 + 0 + 0.5) / 3)
    assert ev.macro_f1 == pytest.approx((0.5 + 0 + 2 / 3) / 3)


def test_evaluate_mapping_empty() -> None:
    ev = evaluate_mapping({}, {"q": ["A"]})
    assert ev.n_questions == 0
    assert ev.micro_f1 == 0.0
    assert ev.per_topic == ()


def test_label_export_import_and_eval_endpoint(client: TestClient) -> None:
    pc = course_with_paper(client)
    res = client.get(f"/courses/{pc.course_id}/mapping-eval")
    assert res.status_code == 200
    assert res.json()["n_questions"] == 0

    exported = client.get(f"/courses/{pc.course_id}/labels").json()
    assert exported["version"] == 1
    assert [q["label"] for q in exported["questions"]] == LEAVES
    assert exported["questions"][0]["auto_topics"] == ["Counting"]

    # Gold labels by name (and by paper + label, as if imported into a fresh copy). 3(a) is
    # labelled differently from the mapper; 3(b)(i) names a topic that does not exist.
    gold = {
        "1(a)": ["counting"],
        "2": ["Conditional Probability"],
        "3(a)": ["Counting"],
        "3(b)(i)": ["Nope"],
    }
    items = [
        {"paper": q["paper"], "label": q["label"], "topics": gold[q["label"]]}
        for q in exported["questions"]
        if q["label"] in gold
    ]
    items.append({"paper": "missing.pdf", "label": "9", "topics": ["Counting"]})
    res = client.post(f"/courses/{pc.course_id}/labels", json={"questions": items})
    assert res.status_code == 200, res.text
    assert res.json() == {
        "matched": 4,
        "updated": 3,
        "cleared": 0,
        "unmatched": [{"question_id": None, "paper": "missing.pdf", "label": "9"}],
        "unknown_topics": ["Nope"],
    }
    assert client.post(f"/courses/{pc.course_id}/labels", json={"x": 1}).status_code == 422

    ev = client.get(f"/courses/{pc.course_id}/mapping-eval").json()
    assert ev["n_questions"] == 3
    assert ev["top1_accuracy"] == pytest.approx(2 / 3)
    assert ev["micro_precision"] == pytest.approx(2 / 3)
    assert ev["micro_f1"] == pytest.approx(2 / 3)
    per = {t["name"]: t for t in ev["per_topic"]}
    assert per["Counting"]["support"] == 2
    assert per["Counting"]["recall"] == 0.5
    assert per["Random processes"]["precision"] == 0.0

    # Re-export: the gold labels come back as ids and names.
    again = {
        q["label"]: q for q in client.get(f"/courses/{pc.course_id}/labels").json()["questions"]
    }
    assert again["3(a)"]["topics"] == ["Counting"]
    assert again["3(a)"]["topic_ids"] == [pc.topics["Counting"]]


# -- reference answers with the verifier on and off --------------------------------------


def _answer_writer(_system: str, prompt: str) -> AnswerDraft:
    return AnswerDraft(answer="C(4,2) = 6 [1].", final_answer="7", slide_refs=[1])


def test_reference_answers_verifier_on_corrects_the_value(client: TestClient) -> None:
    pc = course_with_paper(
        client, responders={"AnswerDraft": _answer_writer, "SolutionProgram": program}
    )
    sandbox = JsonSandbox(6)
    client.app.state.services.verifier_sandbox = sandbox
    q = questions(client, pc.paper["id"])["1(a)"]
    res = client.post(f"/courses/{pc.course_id}/answers", json={"question_ids": [q["id"]]})
    assert res.status_code == 202, res.text
    assert client.get(f"/jobs/{res.json()['id']}").json()["status"] == "done"

    answer = client.get(f"/questions/{q['id']}").json()["answer"]
    assert answer["verifier_enabled"] is True
    assert answer["final_answer"] == "7"
    assert answer["verdict"] == "disagrees"
    assert answer["corrected_answer"] == "6"
    assert answer["grading_answer"] == "6"
    assert answer["slide_ids"]  # the cited slide [1] resolved to a real slide id
    assert sandbox.runs
    detail = client.get(f"/questions/{q['id']}").json()["verification"]
    assert detail["verdict"] == "disagrees"
    assert detail["prompt_version"]
    # The answer writer got the course context in system, the question in prompt.
    call = pc.llm.schema_calls("AnswerDraft")[0]
    assert "Course: Probability" in call["system"]
    assert "combinations of 2" in call["prompt"]
    with client.app.state.sessionmaker() as session:
        purposes = set(session.scalars(select(LLMCall.purpose)))
    assert {"answer", "verify"} <= purposes


def test_reference_answers_verifier_off(client: TestClient) -> None:
    client.app.state.settings.verifier_enabled = False
    pc = course_with_paper(
        client, responders={"AnswerDraft": _answer_writer, "SolutionProgram": program}
    )
    sandbox = JsonSandbox(6)
    client.app.state.services.verifier_sandbox = sandbox
    res = client.post(f"/courses/{pc.course_id}/answers", json={})
    assert res.status_code == 202, res.text
    answers = {
        label: q["answer"] for label, q in questions(client, pc.paper["id"]).items() if q["is_leaf"]
    }
    assert all(a is not None for a in answers.values())
    a = answers["1(a)"]
    assert a["verifier_enabled"] is False
    assert a["verdict"] is None
    assert a["corrected_answer"] is None
    assert a["grading_answer"] == "7"
    assert "VERIFIER_ENABLED" in a["verifier_reason"]
    assert sandbox.runs == []
    assert pc.llm.schema_calls("SolutionProgram") == []

    # A second run skips answers that exist; force re-writes them.
    calls = len(pc.llm.schema_calls("AnswerDraft"))
    client.post(f"/courses/{pc.course_id}/answers", json={})
    assert len(pc.llm.schema_calls("AnswerDraft")) == calls
    q2 = questions(client, pc.paper["id"])["2"]
    res = client.post(f"/questions/{q2['id']}/answer")
    assert res.status_code == 202
    assert client.get(f"/jobs/{res.json()['id']}").json()["status"] == "done"


def test_answers_request_validation(client: TestClient) -> None:
    pc = course_with_paper(client)
    url = f"/courses/{pc.course_id}/answers"
    assert client.post(url, json={"question_ids": [str(uuid.uuid4())]}).status_code == 422
    assert client.post(url, json={"document_id": pc.deck["id"]}).status_code == 404


# -- trends --------------------------------------------------------------------------------


def test_trends_and_backtest(client: TestClient) -> None:
    pc = course_with_paper(client)
    later = [
        [
            "Probability Midterm, Spring 2021",
            "1. Poisson arrivals with rate lambda. [10 marks]",
            "2. Bayes rule for a medical test. [10 marks]",
        ],
    ]
    upload(client, pc.course, pdfgen.paper(later), kind="past_paper", filename="mt_spring_2021.pdf")
    undated = [["Practice paper", "1. A Markov chain question. [5 marks]"]]
    nodate = upload(client, pc.course, pdfgen.paper(undated), kind="past_paper", filename="x.pdf")

    res = client.get(f"/courses/{pc.course_id}/trends")
    assert res.status_code == 200, res.text
    t = res.json()
    assert t["n_papers"] == 2
    assert t["n_sittings"] == 2
    assert [p["year"] for p in t["papers"]] == [2019, 2021]
    assert t["papers_skipped"] == [
        {"document_id": nodate["id"], "filename": "x.pdf", "reason": "year unknown"}
    ]
    by_name = {x["name"]: x for x in t["topics"]}
    assert set(by_name) == set(pc.topics)
    assert by_name["Counting"]["papers_with_topic"] == 1
    assert by_name["Random processes"]["papers_with_topic"] == 2
    # 2019: counting 6, conditional 4, random processes 7 of the 17 leaf marks.
    first = t["papers"][0]
    assert first["total_marks"] == pytest.approx(17.0)
    assert first["marks_by_topic"][pc.topics["Counting"]] == pytest.approx(6.0)
    assert by_name["Random processes"]["rank"] == 1
    assert sum(t["exam_weights"].values()) == pytest.approx(1.0)
    assert (
        t["exam_weights"][pc.topics["Random processes"]] > t["exam_weights"][pc.topics["Counting"]]
    )

    # The year fixes the skipped paper.
    client.patch(f"/documents/{nodate['id']}/paper", json={"year": 2022})
    assert client.get(f"/courses/{pc.course_id}/trends").json()["n_papers"] == 3

    bt = client.get(f"/courses/{pc.course_id}/trends/backtest", params={"k": 1}).json()
    assert bt["mode"] == "rolling"
    assert bt["k"] == 1
    assert [f["year"] for f in bt["folds"]] == [2021, 2022]
    assert bt["folds"][0]["train_papers"] == 1
    assert bt["folds"][0]["actual"] == sorted(
        [pc.topics["Random processes"], pc.topics["Conditional probability"]]
    )
    loo = client.get(
        f"/courses/{pc.course_id}/trends/backtest", params={"mode": "leave_one_out"}
    ).json()
    assert len(loo["folds"]) == 3
    assert client.get(f"/courses/{pc.course_id}/trends", params={"half_life": 0}).status_code == 422


# -- slide errata --------------------------------------------------------------------------

ERRATUM_SLIDES = [
    ("Poisson example", ["rate lambda 2 per hour", "P(X = 0) = e^-2 = 0.5"]),
    ("Definitions", ["a sample space is a set of outcomes"]),
]


def _claims(_system: str, prompt: str) -> dict:
    if "e^-2" not in prompt:
        return {"claims": []}
    return {
        "claims": [
            {
                "claim": "P(X = 0) = e^-2 = 0.5",
                "stated_value": "0.5",
                "inputs": ["lambda = 2"],
                "question": "For a Poisson variable with rate 2, compute P(X = 0).",
            }
        ]
    }


def test_check_slides_flags_errata(client: TestClient) -> None:
    pc = course_with_paper(
        client, responders={"ExtractedClaims": _claims, "SolutionProgram": program}
    )
    client.app.state.services.verifier_sandbox = JsonSandbox(0.1353352832)
    deck = upload(client, pc.course, pdfgen.deck(ERRATUM_SLIDES), filename="week4.pdf")
    res = client.post(f"/documents/{deck['id']}/check-slides")
    assert res.status_code == 202, res.text
    assert res.json()["kind"] == "check_slides"
    assert client.get(f"/jobs/{res.json()['id']}").json()["status"] == "done"

    issues = client.get(f"/documents/{deck['id']}/slide-issues").json()
    assert issues["slides"] == 2
    assert issues["slides_checked"] == 1  # the definitions slide has no digits
    assert issues["claims_checked"] == 1
    [issue] = issues["issues"]
    assert issue["stated"] == "0.5"
    assert issue["slide_number"] == 1
    assert issue["slide_title"] == "Poisson example"
    assert issue["filename"] == "week4.pdf"
    assert issue["computed"].startswith("0.135")
    assert 0 < issue["confidence"] <= 1
    assert issue["status"] == "open"
    assert issue["program"] is not None
    assert issue["output"] is not None

    errata = client.get(f"/courses/{pc.course_id}/errata").json()
    assert [i["id"] for i in errata["items"]] == [issue["id"]]
    md = client.get(f"/courses/{pc.course_id}/errata", params={"format": "markdown"})
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert "## week4.pdf" in md.text
    assert "Stated: `0.5`" in md.text

    # Unchanged slides are not re-checked; force re-checks them.
    calls = len(pc.llm.schema_calls("ExtractedClaims"))
    client.post(f"/documents/{deck['id']}/check-slides")
    assert len(pc.llm.schema_calls("ExtractedClaims")) == calls
    client.post(f"/documents/{deck['id']}/check-slides", params={"force": True})
    with client.app.state.sessionmaker() as session:
        assert len(list(session.scalars(select(SlideIssueRow)))) == 1  # replaced, not added

    # Dismissed issues leave the errata list.
    new_id = client.get(f"/documents/{deck['id']}/slide-issues").json()["issues"][0]["id"]
    res = client.patch(f"/slide-issues/{new_id}", json={"dismissed": True})
    assert res.status_code == 200
    assert res.json()["dismissed"] is True
    assert client.get(f"/courses/{pc.course_id}/errata").json()["items"] == []
    md = client.get(f"/courses/{pc.course_id}/errata", params={"format": "markdown"}).text
    assert "No numerical errors" in md
    shown = client.get(f"/documents/{deck['id']}/slide-issues", params={"include_dismissed": True})
    assert len(shown.json()["issues"]) == 1

    # Past papers are not slide decks.
    assert client.post(f"/documents/{pc.paper['id']}/check-slides").status_code == 422


def test_slide_issue_confirm_and_dismiss_status(client: TestClient) -> None:
    def _claims(_s: str, _p: str) -> dict:
        return {
            "claims": [
                {
                    "claim": "Mean 0.5",
                    "stated_value": "0.5",
                    "inputs": ["lambda = 2"],
                    "question": "What is P(X >= 1)?",
                }
            ]
        }

    pc = course_with_paper(
        client, responders={"ExtractedClaims": _claims, "SolutionProgram": program}
    )
    client.app.state.services.verifier_sandbox = JsonSandbox(0.1353352832)
    deck = upload(client, pc.course, pdfgen.deck(ERRATUM_SLIDES), filename="week4.pdf")
    client.post(f"/documents/{deck['id']}/check-slides")
    [issue] = client.get(f"/documents/{deck['id']}/slide-issues").json()["issues"]

    confirmed = client.patch(f"/slide-issues/{issue['id']}", json={"status": "confirmed"})
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["dismissed"] is False
    assert [i["status"] for i in client.get(f"/courses/{pc.course_id}/errata").json()["items"]] == [
        "confirmed"
    ]

    dismissed = client.patch(f"/slide-issues/{issue['id']}", json={"status": "dismissed"})
    assert dismissed.status_code == 200
    assert dismissed.json()["dismissed"] is True
    assert client.get(f"/courses/{pc.course_id}/errata").json()["items"] == []
    with_dis = client.get(
        f"/courses/{pc.course_id}/errata", params={"include_dismissed": True}
    ).json()
    assert [i["status"] for i in with_dis["items"]] == ["dismissed"]


# -- scoping -------------------------------------------------------------------------------


def test_past_paper_endpoints_are_owner_scoped(client: TestClient) -> None:
    course_id, doc_id, question_id = other_users_course(client)
    with client.app.state.sessionmaker() as session:
        session.add(
            SlideIssueRow(
                slide_id=_slide_for(session, doc_id, course_id),
                document_id=doc_id,
                course_id=course_id,
                claim="c",
                stated="1",
                computed="2",
                explanation="e",
                confidence=0.9,
            )
        )
        session.commit()
        issue_id = session.scalar(select(SlideIssueRow.id))
    checks = [
        ("get", f"/courses/{course_id}/papers", None),
        ("get", f"/documents/{doc_id}/paper", None),
        ("patch", f"/documents/{doc_id}/paper", {"year": 2020}),
        ("post", f"/documents/{doc_id}/segment", None),
        ("get", f"/documents/{doc_id}/questions", None),
        ("get", f"/courses/{course_id}/questions", None),
        ("get", f"/questions/{question_id}", None),
        ("put", f"/questions/{question_id}/topics", {"topic_ids": []}),
        ("post", f"/courses/{course_id}/questions/map", None),
        ("get", f"/courses/{course_id}/labels", None),
        ("post", f"/courses/{course_id}/labels", {"questions": []}),
        ("get", f"/courses/{course_id}/mapping-eval", None),
        ("post", f"/courses/{course_id}/answers", {}),
        ("post", f"/questions/{question_id}/answer", None),
        ("get", f"/courses/{course_id}/trends", None),
        ("get", f"/courses/{course_id}/trends/backtest", None),
        ("post", f"/documents/{doc_id}/check-slides", None),
        ("get", f"/documents/{doc_id}/slide-issues", None),
        ("patch", f"/slide-issues/{issue_id}", {"dismissed": True}),
        ("get", f"/courses/{course_id}/errata", None),
        ("get", f"/questions/{uuid.uuid4()}", None),
    ]
    for method, url, body in checks:
        kwargs = {"json": body} if body is not None else {}
        res = getattr(client, method)(url, **kwargs)
        assert res.status_code == 404, (method, url, res.status_code)
    with client.app.state.sessionmaker() as session:
        assert session.get(Question, question_id).text == "Q"
        assert session.scalars(select(QuestionTopic)).all() == []


def _slide_for(session, doc_id: uuid.UUID, course_id: uuid.UUID) -> uuid.UUID:
    slide = Slide(
        document_id=doc_id, course_id=course_id, page=1, number=1, bbox=[0, 0, 1, 1], text="x"
    )
    session.add(slide)
    session.flush()
    return slide.id
