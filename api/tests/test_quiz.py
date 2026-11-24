"""Quizzes: building (past-paper, generated, mixed), grading (numeric and rubric), the BKT
update and the mistake bank. All offline."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.learning import DEFAULT_PARAMS, update
from app.models import Attempt, Card, LLMCall, Quiz, ReferenceAnswer, TopicKnowledgeRow, User
from app.papers.answers import AnswerDraft

from .papers_helpers import JsonSandbox, course_with_paper, program, questions


def _answers(final: str | None = "6"):
    def writer(_system: str, _prompt: str) -> AnswerDraft:
        return AnswerDraft(answer="Worked answer citing [1].", final_answer=final, slide_refs=[1])

    return writer


def _generated(_system: str, prompt: str) -> dict:
    n = int(prompt.rsplit("Write ", 1)[1].split(" ", 1)[0])
    return {
        "questions": [
            {
                "question": f"Generated question {i} on this topic: compute 2 + {i}.",
                "answer": f"2 + {i} = {2 + i} [1].",
                "final_answer": "100",  # wrong on purpose: the verifier corrects it
                "marks": 4,
                "slide_refs": [1],
            }
            for i in range(n)
        ]
    }


def _make(client: TestClient, body: dict, course_id: str, status: int = 202) -> dict:
    res = client.post(f"/courses/{course_id}/quizzes", json=body)
    assert res.status_code == status, res.text
    return res.json()


def _quiz(client: TestClient, quiz_id: str) -> dict:
    res = client.get(f"/quizzes/{quiz_id}")
    assert res.status_code == 200, res.text
    return res.json()


def _answer(client: TestClient, quiz: dict, item: dict, answer: str) -> dict:
    res = client.post(f"/quizzes/{quiz['id']}/items/{item['id']}/attempts", json={"answer": answer})
    assert res.status_code == 200, res.text
    return res.json()


# -- building ------------------------------------------------------------------------------


def test_past_paper_quiz_uses_stored_answers(client: TestClient) -> None:
    pc = course_with_paper(client, responders={"AnswerDraft": _answers("6")})
    client.app.state.settings.verifier_enabled = False
    client.post(f"/courses/{pc.course_id}/answers", json={})

    created = _make(client, {"mode": "past_paper", "size": 4}, pc.course_id)
    assert created["status"] == "building" or created["status"] == "ready"
    assert created["job_id"]
    job = client.get(f"/jobs/{created['job_id']}").json()
    assert job["kind"] == "build_quiz"
    assert job["status"] == "done"

    quiz = _quiz(client, created["id"])
    assert quiz["status"] == "ready"
    assert quiz["error"] is None
    assert len(quiz["items"]) == 4
    labels = {q["id"]: label for label, q in questions(client, pc.paper["id"]).items()}
    assert all(i["source"] == "past_paper" and i["question_id"] in labels for i in quiz["items"])
    assert [i["position"] for i in quiz["items"]] == [1, 2, 3, 4]
    item = quiz["items"][0]
    assert item["answer_kind"] == "numeric"
    assert item["topic_ids"]
    assert item["slide_ids"]
    # Not revealed before the first attempt.
    assert item["reference_answer"] is None
    assert item["final_answer"] is None

    summary = client.get(f"/courses/{pc.course_id}/quizzes").json()
    assert [(s["id"], s["item_count"], s["answered"]) for s in summary] == [(quiz["id"], 4, 0)]


def test_quiz_topic_filter_and_fresh_answers_stay_on_the_quiz(client: TestClient) -> None:
    pc = course_with_paper(client, responders={"AnswerDraft": _answers(None)})
    rp = pc.topics["Random processes"]
    created = _make(client, {"mode": "past_paper", "size": 10, "topic_ids": [rp]}, pc.course_id)
    quiz = _quiz(client, created["id"])
    labels = {q["id"]: label for label, q in questions(client, pc.paper["id"]).items()}
    assert sorted(labels[i["question_id"]] for i in quiz["items"]) == [
        "3(a)",
        "3(b)(i)",
        "3(b)(ii)",
    ]
    assert all(i["answer_kind"] == "text" for i in quiz["items"])
    assert quiz["notes"] == ["Only 3 past-paper question(s) match the chosen topics."]
    # The answers were drafted for the quiz only: the course's tables are untouched.
    with client.app.state.sessionmaker() as session:
        assert session.scalars(select(ReferenceAnswer)).all() == []
    assert len(pc.llm.schema_calls("AnswerDraft")) == 3


def test_generated_quiz_is_verified(client: TestClient) -> None:
    pc = course_with_paper(
        client, responders={"GeneratedQuestions": _generated, "SolutionProgram": program}
    )
    client.app.state.services.verifier_sandbox = JsonSandbox(2)
    quiz = _quiz(client, _make(client, {"mode": "generated", "size": 4}, pc.course_id)["id"])
    assert quiz["status"] == "ready"
    assert len(quiz["items"]) == 4
    assert all(i["source"] == "generated" and i["question_id"] is None for i in quiz["items"])
    calls = pc.llm.schema_calls("GeneratedQuestions")
    # Round-robin over the three topics: 2 + 1 + 1 questions in three calls.
    assert len(calls) == 3
    assert "Course: Probability" in calls[0]["system"]
    assert "Slides:" in calls[0]["prompt"]
    assert "[1]" in calls[0]["prompt"]
    assert {c["tier"] for c in calls} == {"smart"}
    topics = {t for i in quiz["items"] for t in i["topic_ids"]}
    assert topics == {str(uuid.UUID(t)) for t in pc.topics.values()}

    item = quiz["items"][0]
    assert item["answer_kind"] == "numeric"
    result = _answer(client, quiz, item, "2")
    # The verifier replaced the generated (wrong) final answer with the computed one.
    assert result["final_answer"] == "2"
    assert result["attempt"]["credit"] == 1.0
    assert _quiz(client, quiz["id"])["items"][0]["verdict"] == "disagrees"


def test_generated_quiz_without_verifier_keeps_the_answer(client: TestClient) -> None:
    client.app.state.settings.verifier_enabled = False
    pc = course_with_paper(client, responders={"GeneratedQuestions": _generated})
    quiz = _quiz(client, _make(client, {"mode": "generated", "size": 1}, pc.course_id)["id"])
    result = _answer(client, quiz, quiz["items"][0], "100")
    assert result["final_answer"] == "100"
    assert result["attempt"]["credit"] == 1.0


def test_mixed_quiz(client: TestClient) -> None:
    pc = course_with_paper(
        client,
        responders={"GeneratedQuestions": _generated, "AnswerDraft": _answers("6")},
    )
    client.app.state.settings.verifier_enabled = False
    quiz = _quiz(client, _make(client, {"mode": "mixed", "size": 5}, pc.course_id)["id"])
    sources = [i["source"] for i in quiz["items"]]
    assert sources == ["past_paper"] * 3 + ["generated"] * 2


def test_quiz_without_material_fails_with_a_reason(client: TestClient) -> None:
    course = client.post("/courses", json={"title": "Empty"}).json()
    quiz = _quiz(client, _make(client, {"mode": "mixed", "size": 3}, course["id"])["id"])
    assert quiz["status"] == "failed"
    assert "No questions" in quiz["error"]
    assert quiz["items"] == []


def test_quiz_request_validation(client: TestClient) -> None:
    pc = course_with_paper(client)
    url = f"/courses/{pc.course_id}/quizzes"
    assert client.post(url, json={"size": 0}).status_code == 422
    assert client.post(url, json={"size": 31}).status_code == 422
    assert client.post(url, json={"mode": "essay"}).status_code == 422
    assert client.post(url, json={"topic_ids": [str(uuid.uuid4())]}).status_code == 422


# -- grading, BKT and the mistake bank ---------------------------------------------------


def _numeric_quiz(client: TestClient) -> tuple:
    pc = course_with_paper(client, responders={"AnswerDraft": _answers("3/8")})
    client.app.state.settings.verifier_enabled = False
    counting = pc.topics["Counting"]
    quiz = _quiz(
        client,
        _make(client, {"mode": "past_paper", "size": 1, "topic_ids": [counting]}, pc.course_id)[
            "id"
        ],
    )
    return pc, quiz, quiz["items"][0], counting


def test_numeric_grading_updates_bkt(client: TestClient) -> None:  # noqa: PLR0915
    pc, quiz, item, counting = _numeric_quiz(client)
    result = _answer(client, quiz, item, "0.375")
    attempt = result["attempt"]
    assert attempt["credit"] == 1.0
    assert attempt["correct"] is True
    assert attempt["method"] == "numeric"
    assert result["final_answer"] == "3/8"
    assert result["mistake_card"] is None
    [change] = result["knowledge"]
    assert change["topic_id"] == counting
    assert change["name"] == "Counting"
    assert change["p_known_before"] == pytest.approx(DEFAULT_PARAMS.p_init)
    assert change["p_known_after"] == pytest.approx(update(DEFAULT_PARAMS.p_init, 1.0))
    assert change["attempts"] == 1
    # No model call for a numeric answer.
    assert pc.llm.schema_calls("RubricGrade") == []

    # A wrong answer lowers mastery and becomes a mistake card.
    wrong = _answer(client, quiz, item, "0.5")
    assert wrong["attempt"]["credit"] == 0.0
    assert wrong["attempt"]["correct"] is False
    [change2] = wrong["knowledge"]
    assert change2["p_known_before"] == pytest.approx(change["p_known_after"])
    assert change2["p_known_after"] == pytest.approx(update(change["p_known_after"], 0.0))
    card = wrong["mistake_card"]
    assert wrong["mistake_card_created"] is True
    assert card["source"] == "quiz"
    assert card["topic_id"] == counting
    assert "You wrote: 0.5" in card["front"]
    assert card["back"].startswith("3/8")
    assert card["is_due"] is True
    assert card["state"]["reps"] == 0
    assert "mistake" in card["tags"]

    # The same mistake again refreshes the same card.
    again = _answer(client, quiz, item, "0.6")
    assert again["mistake_card_created"] is False
    assert again["mistake_card"]["id"] == card["id"]
    assert "You wrote: 0.6" in again["mistake_card"]["front"]

    with client.app.state.sessionmaker() as session:
        assert len(session.scalars(select(Card)).all()) == 1
        assert len(session.scalars(select(Attempt)).all()) == 3
        row = session.get(TopicKnowledgeRow, (_dev_user(session), uuid.UUID(counting)))
        assert row.attempts == 3
        assert row.credit_total == pytest.approx(1.0)

    shown = _quiz(client, quiz["id"])["items"][0]
    assert shown["reference_answer"] == "Worked answer citing [1]."
    assert shown["final_answer"] == "3/8"
    assert [a["credit"] for a in shown["attempts"]] == [1.0, 0.0, 0.0]
    assert shown["best_credit"] == 1.0

    mastery = client.get(f"/courses/{pc.course_id}/mastery").json()
    by_name = {t["name"]: t for t in mastery["topics"]}
    assert by_name["Counting"]["attempts"] == 3
    assert by_name["Counting"]["due_cards"] == 1
    assert by_name["Counting"]["mean_credit"] == pytest.approx(1 / 3, abs=1e-3)
    assert by_name["Random processes"]["attempts"] == 0
    assert by_name["Random processes"]["p_known"] == pytest.approx(DEFAULT_PARAMS.p_init)


def _dev_user(session) -> uuid.UUID:
    return session.scalar(select(User.id).where(User.email == "dev@lemma.local"))


def test_text_answers_are_marked_with_a_rubric(client: TestClient) -> None:
    def rubric(system: str, prompt: str) -> dict:
        assert "Course: Probability" in system
        assert "fair examiner" in system
        assert "<<<\nIt is about outcomes\n>>>" in prompt
        return {"credit": 0.4, "feedback": "Partly right: mention the total probability."}

    pc = course_with_paper(
        client, responders={"AnswerDraft": _answers(None), "RubricGrade": rubric}
    )
    cp = pc.topics["Conditional probability"]
    quiz = _quiz(
        client,
        _make(client, {"mode": "past_paper", "size": 1, "topic_ids": [cp]}, pc.course_id)["id"],
    )
    item = quiz["items"][0]
    assert item["answer_kind"] == "text"
    result = _answer(client, quiz, item, "It is about outcomes")
    assert result["attempt"]["method"] == "rubric"
    assert result["attempt"]["credit"] == 0.4
    assert result["attempt"]["feedback"].startswith("Partly right")
    assert result["mistake_card"] is not None  # 0.4 < 0.5
    [call] = pc.llm.schema_calls("RubricGrade")
    assert call["tier"] == "fast"
    with client.app.state.sessionmaker() as session:
        purposes = set(session.scalars(select(LLMCall.purpose)))
    assert "grade" in purposes


def test_empty_and_prose_answers(client: TestClient) -> None:
    def rubric(_system: str, _prompt: str) -> dict:
        return {"credit": 0.75, "feedback": "Right idea."}

    pc = course_with_paper(client, responders={"AnswerDraft": _answers("6"), "RubricGrade": rubric})
    client.app.state.settings.verifier_enabled = False
    quiz = _quiz(client, _make(client, {"mode": "past_paper", "size": 1}, pc.course_id)["id"])
    item = quiz["items"][0]

    empty = _answer(client, quiz, item, "   ")
    assert empty["attempt"]["method"] == "empty"
    assert empty["attempt"]["credit"] == 0.0
    assert empty["mistake_card"] is not None
    assert pc.llm.schema_calls("RubricGrade") == []

    # A sentence where a number was expected falls back to the rubric.
    prose = _answer(client, quiz, item, "it is six because we choose two of four")
    assert prose["attempt"]["method"] == "rubric"
    assert prose["attempt"]["credit"] == 0.75
    assert prose["mistake_card"] is None

    assert (
        client.post(
            f"/quizzes/{quiz['id']}/items/{uuid.uuid4()}/attempts", json={"answer": "1"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/quizzes/{quiz['id']}/items/{item['id']}/attempts", json={"answer": "x" * 10_001}
        ).status_code
        == 422
    )


def test_quizzes_are_owner_scoped(client: TestClient) -> None:
    pc, quiz, item, _counting = _numeric_quiz(client)
    with client.app.state.sessionmaker() as session:
        other = User(email="someone@example.com")
        session.add(other)
        session.flush()
        row = session.get(Quiz, uuid.UUID(quiz["id"]))
        row.user_id = other.id
        session.commit()
    assert client.get(f"/quizzes/{quiz['id']}").status_code == 404
    res = client.post(f"/quizzes/{quiz['id']}/items/{item['id']}/attempts", json={"answer": "1"})
    assert res.status_code == 404
    assert client.get(f"/courses/{pc.course_id}/quizzes").json() == []
