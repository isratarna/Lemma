"""Study API: review cards, exam settings, plan, triage, mastery; scoping and demo access."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models import Card, CardReview, Course, User
from app.papers.answers import AnswerDraft

from .papers_helpers import course_with_paper, other_users_course


def _today():
    return datetime.now(UTC).date()


def _wrong_answer_card(client: TestClient) -> tuple:
    """A course with one mistake card (from a wrong numeric quiz answer)."""

    def writer(_system: str, _prompt: str) -> AnswerDraft:
        return AnswerDraft(answer="Six ways [1].", final_answer="6", slide_refs=[1])

    client.app.state.settings.verifier_enabled = False
    pc = course_with_paper(client, responders={"AnswerDraft": writer})
    res = client.post(
        f"/courses/{pc.course_id}/quizzes",
        json={"mode": "past_paper", "size": 1, "topic_ids": [pc.topics["Counting"]]},
    )
    quiz = client.get(f"/quizzes/{res.json()['id']}").json()
    item = quiz["items"][0]
    out = client.post(
        f"/quizzes/{quiz['id']}/items/{item['id']}/attempts", json={"answer": "5"}
    ).json()
    return pc, out["mistake_card"]


# -- review cards --------------------------------------------------------------------------


def test_review_flow(client: TestClient) -> None:
    pc, card = _wrong_answer_card(client)
    due = client.get(f"/courses/{pc.course_id}/reviews/due").json()
    assert due["due_count"] == 1
    assert due["total_cards"] == 1
    assert [c["id"] for c in due["cards"]] == [card["id"]]
    shown = due["cards"][0]
    assert set(shown["intervals"]) == {"again", "hard", "good", "easy"}
    assert shown["intervals"]["again"] <= shown["intervals"]["good"] <= shown["intervals"]["easy"]
    assert shown["state"]["phase"] == "learning"

    res = client.post(f"/cards/{card['id']}/review", json={"grade": "good"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["review"]["grade"] == 3
    assert body["review"]["interval_seconds"] > 0
    assert body["card"]["state"]["reps"] == 1
    assert body["card"]["is_due"] is False
    assert body["card"]["due"] == body["review"]["due"]

    due = client.get(f"/courses/{pc.course_id}/reviews/due").json()
    assert due["due_count"] == 0
    assert due["cards"] == []
    assert due["next_due_at"] is not None
    assert datetime.fromisoformat(due["next_due_at"]) > datetime.fromisoformat(due["now"])

    res = client.post(f"/cards/{card['id']}/review", json={"grade": 4})
    assert res.status_code == 200
    with client.app.state.sessionmaker() as session:
        logs = session.scalars(select(CardReview).order_by(CardReview.reviewed_at)).all()
        row = session.get(Card, uuid.UUID(card["id"]))
    assert [r.grade for r in logs] == [3, 4]
    assert False or row.due.isoformat() == row.state["due"]

    for bad in (0, 5, "meh", None):
        res = client.post(f"/cards/{card['id']}/review", json={"grade": bad})
        assert res.status_code == 422, bad
    assert client.post(f"/cards/{uuid.uuid4()}/review", json={"grade": 3}).status_code == 404

    cards = client.get(f"/courses/{pc.course_id}/cards").json()
    assert [c["id"] for c in cards] == [card["id"]]
    assert (
        client.get(f"/courses/{pc.course_id}/cards", params={"topic_id": str(uuid.uuid4())}).json()
        == []
    )


def test_review_due_date_is_capped_at_the_exam(client: TestClient) -> None:
    pc, card = _wrong_answer_card(client)
    tomorrow = _today() + timedelta(days=1)
    client.put(f"/courses/{pc.course_id}/exam", json={"exam_date": tomorrow.isoformat()})
    for _ in range(4):
        body = client.post(f"/cards/{card['id']}/review", json={"grade": "easy"}).json()
    exam_start = datetime.combine(tomorrow, datetime.min.time(), tzinfo=UTC)
    assert datetime.fromisoformat(body["card"]["due"]) <= exam_start


# -- exam settings -------------------------------------------------------------------------


def test_exam_settings(client: TestClient) -> None:
    course = client.post("/courses", json={"title": "C"}).json()
    url = f"/courses/{course['id']}/exam"
    default = client.get(url).json()
    assert default["saved"] is False
    assert default["exam_date"] is None
    assert (default["hours_per_day"], default["timezone"]) == (2.0, "UTC")
    assert default["days_left"] is None
    assert default["day_overrides"] == {}

    exam = (_today() + timedelta(days=10)).isoformat()
    off = (_today() + timedelta(days=2)).isoformat()
    body = {
        "exam_date": exam,
        "hours_per_day": 3.5,
        "timezone": "Asia/Dhaka",
        "day_overrides": {off: 0},
    }
    res = client.put(url, json=body)
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["saved"] is True
    assert saved["exam_date"] == exam
    assert saved["timezone"] == "Asia/Dhaka"
    assert saved["day_overrides"] == {off: 0.0}
    assert saved["days_left"] in (9, 10, 11)  # "today" is Dhaka's date
    assert client.get(url).json() == saved

    for bad in (
        {"timezone": "Mars/Olympus"},
        {"hours_per_day": 25},
        {"hours_per_day": -1},
        {"day_overrides": {off: 30}},
        {"day_overrides": {"not-a-date": 1}},
        {"exam_date": "soon"},
        {"colour": "red"},
    ):
        assert client.put(url, json=bad).status_code == 422, bad
    # PUT replaces everything: an empty body resets to the defaults (but stays saved).
    reset = client.put(url, json={}).json()
    assert reset["exam_date"] is None
    assert reset["saved"] is True


# -- plan ----------------------------------------------------------------------------------


def test_plan_without_exam_date(client: TestClient) -> None:
    pc = course_with_paper(client)
    res = client.get(f"/courses/{pc.course_id}/plan")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["plan"] is None
    assert body["exam"]["exam_date"] is None
    assert any("exam date" in n for n in body["notes"])
    # The inputs are still shown: weights from the paper, default mastery, slide hours.
    inputs = {i["name"]: i for i in body["inputs"]}
    assert set(inputs) == {"Counting", "Conditional probability", "Random processes"}
    assert inputs["Random processes"]["slide_count"] == 2
    assert inputs["Random processes"]["hours_to_learn"] == 0.5
    assert inputs["Random processes"]["exam_weight"] > inputs["Counting"]["exam_weight"]
    assert sum(i["exam_weight"] for i in body["inputs"]) == __import__("pytest").approx(1.0)
    assert body["papers_used"] == 1


def test_plan_to_the_exam(client: TestClient) -> None:
    pc, _card = _wrong_answer_card(client)
    exam = _today() + timedelta(days=4)
    client.put(
        f"/courses/{pc.course_id}/exam",
        json={"exam_date": exam.isoformat(), "hours_per_day": 1, "timezone": "UTC"},
    )
    body = client.get(f"/courses/{pc.course_id}/plan").json()
    plan = body["plan"]
    assert plan is not None
    assert plan["exam_date"] == exam.isoformat()
    assert len(plan["days"]) == 4
    assert plan["days"][-1]["is_light_day"] is True
    assert all(d["planned_minutes"] <= d["capacity_minutes"] for d in plan["days"])
    blocks = [b for d in plan["days"] for b in d["blocks"]]
    kinds = {b["kind"] for b in blocks}
    assert "learn" in kinds
    assert "review" in kinds
    learn = [b for b in blocks if b["kind"] == "learn"]
    assert all(b["topic_name"] and b["reason"] for b in learn)
    assert plan["expected_score_after"] >= plan["expected_score_before"]
    assert set(plan["projected_mastery"]) == set(pc.topics.values())

    # Exam today: no days, a pointer to triage. Exam in the past: no plan.
    client.put(f"/courses/{pc.course_id}/exam", json={"exam_date": _today().isoformat()})
    today = client.get(f"/courses/{pc.course_id}/plan").json()
    assert today["plan"]["days"] == []
    assert any("triage" in n for n in today["plan"]["notes"])
    past = (_today() - timedelta(days=3)).isoformat()
    client.put(f"/courses/{pc.course_id}/exam", json={"exam_date": past})
    gone = client.get(f"/courses/{pc.course_id}/plan").json()
    assert gone["plan"] is None
    assert any("passed" in n for n in gone["notes"])


def test_plan_for_a_course_without_topics(client: TestClient) -> None:
    course = client.post("/courses", json={"title": "Empty"}).json()
    exam = (_today() + timedelta(days=2)).isoformat()
    client.put(f"/courses/{course['id']}/exam", json={"exam_date": exam})
    body = client.get(f"/courses/{course['id']}/plan").json()
    assert body["inputs"] == []
    assert body["papers_used"] == 0
    assert body["plan"]["days"]
    assert all(not d["blocks"] for d in body["plan"]["days"])


# -- triage --------------------------------------------------------------------------------


def test_triage(client: TestClient) -> None:
    pc = course_with_paper(client)
    url = f"/courses/{pc.course_id}/triage"
    # No exam date and no hours: nothing to budget.
    res = client.get(url)
    assert res.status_code == 422
    assert "hours" in res.json()["detail"]

    res = client.get(url, params={"hours": 1, "days": 2})
    assert res.status_code == 200, res.text
    t = res.json()
    assert t["budget_minutes"] == 60
    assert t["days"] == 2
    assert t["minutes_per_day"] == 30
    assert [e["rank"] for e in t["entries"]] == list(range(1, len(t["entries"]) + 1))
    assert t["used_minutes"] <= 60
    above = [e for e in t["entries"] if e["above_cutoff"]]
    assert above
    assert t["cutoff_rank"] == above[-1]["rank"]
    rates = [e["marks_per_hour"] for e in t["entries"]]
    assert rates == sorted(rates, reverse=True)
    assert t["entries"][0]["label"] == "Random processes"

    # Without hours, the budget comes from the exam settings (one day off).
    exam = _today() + timedelta(days=3)
    off = (_today() + timedelta(days=1)).isoformat()
    client.put(
        f"/courses/{pc.course_id}/exam",
        json={"exam_date": exam.isoformat(), "hours_per_day": 2, "day_overrides": {off: 0}},
    )
    t = client.get(url).json()
    assert t["hours"] == 4
    assert t["days"] == 3
    assert t["budget_minutes"] == 240
    assert any("study budget" in n for n in t["notes"])

    slides = client.get(url, params={"hours": 2, "by": "slide"}).json()
    assert slides["by"] == "slide"
    assert {e["kind"] for e in slides["entries"]} == {"slide"}
    assert all("slide" in e["label"] for e in slides["entries"])
    rp = [e for e in slides["entries"] if e["topic_id"] == pc.topics["Random processes"]]
    assert len(rp) == 2

    assert client.get(url, params={"hours": -1}).status_code == 422
    assert client.get(url, params={"by": "page"}).status_code == 422


def test_mastery_of_a_fresh_course(client: TestClient) -> None:
    pc = course_with_paper(client)
    m = client.get(f"/courses/{pc.course_id}/mastery").json()
    assert m["mastered_topics"] == 0
    assert m["papers_used"] == 1
    assert [t["name"] for t in m["topics"]] == list(pc.topics)
    assert all(t["attempts"] == 0 and t["mean_credit"] is None for t in m["topics"])
    assert abs(m["expected_score"] - 0.2) < 1e-6  # p_init everywhere, weights sum to 1


# -- scoping and the demo course ---------------------------------------------------------


def test_study_endpoints_are_owner_scoped(client: TestClient) -> None:
    course_id, _doc, _q = other_users_course(client)
    _pc, card = _wrong_answer_card(client)
    with client.app.state.sessionmaker() as session:
        other = session.scalar(select(User).where(User.email != "dev@lemma.local"))
        row = session.get(Card, uuid.UUID(card["id"]))
        row.user_id = other.id
        session.commit()
    for method, url, body in [
        ("get", f"/courses/{course_id}/reviews/due", None),
        ("get", f"/courses/{course_id}/cards", None),
        ("get", f"/courses/{course_id}/exam", None),
        ("put", f"/courses/{course_id}/exam", {}),
        ("get", f"/courses/{course_id}/plan", None),
        ("get", f"/courses/{course_id}/triage?hours=2", None),
        ("get", f"/courses/{course_id}/mastery", None),
        ("post", f"/courses/{course_id}/quizzes", {}),
        ("get", f"/courses/{course_id}/quizzes", None),
        ("post", f"/cards/{card['id']}/review", {"grade": 3}),
    ]:
        kwargs = {"json": body} if body is not None else {}
        res = getattr(client, method)(url, **kwargs)
        assert res.status_code == 404, (method, url, res.status_code)


def test_demo_course_allows_own_study_data_but_not_course_edits(client: TestClient) -> None:
    pc = course_with_paper(client)
    with client.app.state.sessionmaker() as session:
        other = User(email="lecturer@example.com")
        session.add(other)
        session.flush()
        session.get(Course, uuid.UUID(pc.course_id)).user_id = other.id
        session.commit()
    cid = pc.course_id
    assert client.get(f"/courses/{cid}/plan").status_code == 404  # not ours, not a demo
    client.app.state.settings.demo_course_ids = [uuid.UUID(cid)]

    assert client.get(f"/courses/{cid}/trends").status_code == 200
    assert client.get(f"/courses/{cid}/plan").status_code == 200
    exam = (_today() + timedelta(days=5)).isoformat()
    assert client.put(f"/courses/{cid}/exam", json={"exam_date": exam}).status_code == 200
    res = client.post(f"/courses/{cid}/quizzes", json={"mode": "past_paper", "size": 1})
    assert res.status_code == 202, res.text
    # Writes to the course itself stay forbidden.
    assert client.post(f"/courses/{cid}/answers", json={}).status_code == 403
    assert client.post(f"/courses/{cid}/questions/map").status_code == 403
    q = client.get(f"/documents/{pc.paper['id']}/questions").json()[0]
    assert client.put(f"/questions/{q['id']}/topics", json={"topic_ids": []}).status_code == 403
    assert client.patch(f"/documents/{pc.paper['id']}/paper", json={"year": 1}).status_code in (
        403,
        422,
    )
    assert (
        client.patch(f"/documents/{pc.paper['id']}/paper", json={"year": 2000}).status_code == 403
    )
