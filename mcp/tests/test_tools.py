"""The tools, through an in-process MCP client session. The HTTP API is faked (no network)."""

from pathlib import Path

import pytest

from .conftest import Session
from .fakeapi import (
    COURSE,
    FEEDBACK,
    ITEM,
    NEW_DOC,
    PAPER_DOC,
    QUESTION,
    QUIZ,
    SLIDE_1,
    SLIDES_DOC,
    TOPIC_A,
    TOPIC_B,
)

pytestmark = pytest.mark.anyio

EXPECTED_TOOLS = {
    "list_courses",
    "create_course",
    "upload_document",
    "get_document_status",
    "list_slides",
    "get_slide",
    "search_course",
    "list_topics",
    "generate_study_notes",
    "get_study_notes",
    "check_coverage",
    "verify_answer",
    "list_past_papers",
    "get_questions",
    "map_question_to_topics",
    "past_paper_trends",
    "build_quiz",
    "submit_answer",
    "get_study_plan",
    "triage",
    "check_my_notes",
    "get_note_feedback",
}


# -- discovery ----------------------------------------------------------------------------


async def test_every_requested_tool_is_listed_with_description_and_typed_output(session: Session):
    tools = {t.name: t for t in (await session.client.list_tools()).tools}
    assert set(tools) >= EXPECTED_TOOLS
    for name, tool in tools.items():
        assert tool.description and len(tool.description) > 30, name
        assert tool.output_schema, f"{name} has no typed output"
        assert tool.annotations is not None, name
    # Parameters carry descriptions, and the injected Context never leaks into the schema.
    props = tools["upload_document"].input_schema["properties"]
    assert set(props) == {"course_id", "file_path", "kind", "wait"}
    assert all("description" in p for p in props.values())
    assert tools["list_courses"].annotations.read_only_hint is True
    assert tools["upload_document"].annotations.read_only_hint is False


async def test_server_instructions_mention_slide_citations(session: Session):
    assert "deck.pdf#12" in session.server.instructions


# -- courses and documents ---------------------------------------------------------------


async def test_list_and_create_course(session: Session):
    courses = await session.call("list_courses")
    assert courses == [{"id": COURSE, "title": "Probability", "created_at": "2026-11-24T10:00:00Z"}]
    created = await session.call("create_course", title="  New course  ")
    assert created["title"] == "New course"
    assert "must not be empty" in await session.fail("create_course", title="   ")


async def test_upload_document_waits_and_reports_progress(session: Session, tmp_path: Path):
    pdf = tmp_path / "syllabus.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% fake\n")
    progress: list[tuple[float, str | None]] = []

    async def on_progress(p: float, total: float | None, message: str | None) -> None:
        progress.append((p, message))

    result = await session.client.call_tool(
        "upload_document",
        {"course_id": COURSE, "file_path": str(pdf), "kind": "past_paper"},
        progress_callback=on_progress,
    )
    assert not result.is_error
    doc = result.structured_content
    assert doc["status"] == "ready" and doc["id"] == NEW_DOC and doc["message"] is None
    upload = session.fake.uploads[0]
    assert upload["has_pdf"] and upload["has_kind"] and upload["filename_ok"]
    assert upload["content_type"].startswith("multipart/form-data")
    messages = [m for _, m in progress if m]
    assert any("processing" in m for m in messages)
    assert any("ready" in m for m in messages)


async def test_upload_document_without_wait_returns_immediately(session: Session, tmp_path: Path):
    pdf = tmp_path / "syllabus.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    doc = await session.call(
        "upload_document", course_id=COURSE, file_path=str(pdf), kind="past_paper", wait=False
    )
    assert doc["status"] == "uploaded"
    assert "get_document_status" in doc["message"]
    assert session.fake.doc_polls == 0


async def test_upload_document_rejects_bad_files_readably(session: Session, tmp_path: Path):
    missing = await session.fail(
        "upload_document", course_id=COURSE, file_path=str(tmp_path / "x.pdf")
    )
    assert "No file at" in missing
    txt = tmp_path / "notes.txt"
    txt.write_text("hello")
    assert "not a PDF or PowerPoint" in await session.fail(
        "upload_document", course_id=COURSE, file_path=str(txt)
    )
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    assert "empty" in await session.fail("upload_document", course_id=COURSE, file_path=str(empty))
    assert not session.fake.uploads


async def test_get_document_status_and_validation(session: Session):
    doc = await session.call("get_document_status", document_id=SLIDES_DOC)
    assert doc["status"] == "ready" and doc["slide_count"] == 3
    message = await session.fail("get_document_status", document_id="not-a-uuid")
    assert "must be a UUID" in message and "list_documents" in message
    assert "Not found" in await session.fail(
        "get_document_status", document_id="00000000-0000-4000-8000-000000000000"
    )


# -- slides and search --------------------------------------------------------------------


async def test_list_slides_previews_and_paginates(session: Session):
    out = await session.call("list_slides", document_id=SLIDES_DOC, limit=2)
    assert out["filename"] == "lecture1.pdf" and out["total"] == 3
    assert [s["number"] for s in out["slides"]] == [1, 2]
    first = out["slides"][0]
    assert len(first["preview"]) <= 160 and first["preview"].endswith("…")
    assert first["url"] == f"http://web.test/documents/{SLIDES_DOC}?slide=1"
    rest = await session.call("list_slides", document_id=SLIDES_DOC, limit=2, offset=2)
    assert [s["number"] for s in rest["slides"]] == [3]


async def test_get_slide_by_number_and_id_with_deep_link(session: Session):
    by_number = await session.call("get_slide", document_id=SLIDES_DOC, number=2)
    assert by_number["ref"] == "lecture1.pdf#2" and "binomial" in by_number["text"]
    assert by_number["url"].endswith(f"/documents/{SLIDES_DOC}?slide=2")
    by_id = await session.call("get_slide", document_id=SLIDES_DOC, slide_id=SLIDE_1)
    assert by_id["number"] == 1


async def test_get_slide_errors_say_what_is_valid(session: Session):
    assert "no slide 9" in await session.fail("get_slide", document_id=SLIDES_DOC, number=9)
    assert "exactly one" in await session.fail("get_slide", document_id=SLIDES_DOC)
    assert "exactly one" in await session.fail(
        "get_slide", document_id=SLIDES_DOC, number=1, slide_id=SLIDE_1
    )


async def test_search_course_returns_refs_and_links(session: Session):
    hits = await session.call("search_course", course_id=COURSE, query="bayes", k=2)
    assert [h["ref"] for h in hits] == ["lecture1.pdf#1", "lecture1.pdf#2"]
    assert hits[0]["snippet"] == "…bayes…"
    assert hits[0]["url"].endswith("?slide=1")
    req = session.fake.calls("GET", rf"/courses/{COURSE}/search")[0]
    assert dict(req.url.params) == {"q": "bayes", "k": "2", "kind": "slides"}


# -- topics, notes, coverage --------------------------------------------------------------


async def test_list_topics_resolves_slide_refs(session: Session):
    out = await session.call("list_topics", course_id=COURSE)
    names = [t["name"] for t in out["topics"]]
    assert names == ["Bayes", "Distributions"]
    assert out["topics"][1]["slides"] == ["lecture1.pdf#2", "lecture1.pdf#3"]
    assert out["topics"][1]["slide_count"] == 2


async def test_generate_study_notes_polls_the_job_and_returns_coverage(session: Session):
    progress: list[str | None] = []

    async def on_progress(p: float, total: float | None, message: str | None) -> None:
        progress.append(message)

    result = await session.client.call_tool(
        "generate_study_notes", {"course_id": COURSE}, progress_callback=on_progress
    )
    out = result.structured_content
    assert out["job"]["status"] == "done" and out["job"]["message"] == "Study notes finished."
    cov = out["coverage"]
    assert cov["cited_slides"] == 2 and cov["percent_cited"] == 66.7
    assert cov["missing"] == ["lecture1.pdf#2 (Binomial)"]
    assert cov["skipped"] == ["lecture1.pdf#3: only a formula list"]
    assert any("running" in (m or "") for m in progress)
    assert session.fake.job_polls >= 2


async def test_generate_study_notes_without_wait_hands_back_the_job(session: Session):
    out = await session.call("generate_study_notes", course_id=COURSE, wait=False)
    assert out["job"]["status"] == "queued" and out["coverage"] is None
    assert "get_job_status" in out["job"]["message"]
    status = await session.call("get_job_status", job_id=out["job"]["job_id"])
    assert status["status"] == "running"


async def test_job_timeout_returns_still_running_not_an_error(fake, config, tmp_path):
    from dataclasses import replace

    from mcp import Client

    from lemma_mcp.client import LemmaClient
    from lemma_mcp.server import build_server

    quick = replace(config, job_timeout=0.0)
    lemma = LemmaClient(quick, transport=fake.transport())
    async with Client(build_server(quick, client=lemma)) as client:
        result = await client.call_tool("generate_study_notes", {"course_id": COURSE})
    out = result.structured_content
    assert not result.is_error
    assert out["job"]["status"] == "queued"
    assert "still queued" in out["job"]["message"]
    await lemma.aclose()


async def test_failed_job_is_a_readable_error(session: Session):
    from .fakeapi import JOB, job

    session.fake.responses[("GET", f"/jobs/{JOB}")] = (
        200,
        job("failed", error="No slides in this course yet", attempts=3),
    )
    message = await session.fail("generate_study_notes", course_id=COURSE)
    assert "Study notes failed after 3 attempt(s): No slides in this course yet" in message


async def test_get_study_notes_has_citations_and_filters(session: Session):
    out = await session.call("get_study_notes", course_id=COURSE)
    assert [s["heading"] for s in out["sections"]] == ["Bayes", "Distributions"]
    point = out["sections"][0]["points"][0]
    assert point["cites"] == [
        {"ref": "lecture1.pdf#1", "url": f"http://web.test/documents/{SLIDES_DOC}?slide=1"}
    ]
    assert out["sections"][0]["skipped"] == ["lecture1.pdf#3: only a formula list"]
    only = await session.call("get_study_notes", course_id=COURSE, topic="distrib")
    assert [s["heading"] for s in only["sections"]] == ["Distributions"]
    none = await session.call("get_study_notes", course_id=COURSE, topic="zzz")
    assert none["sections"] == [] and "list_topics" in none["message"]
    capped = await session.call("get_study_notes", course_id=COURSE, max_sections=1)
    assert capped["truncated"] is True and len(capped["sections"]) == 1


async def test_get_study_notes_before_generation_says_what_to_do(session: Session):
    session.fake.notes_generated = False
    out = await session.call("get_study_notes", course_id=COURSE)
    assert out["generated"] is False and "generate_study_notes" in out["message"]


async def test_check_coverage(session: Session):
    cov = await session.call("check_coverage", course_id=COURSE)
    assert cov["complete"] is False and cov["invalid_citations_dropped"] == 1
    assert cov["missing"] == ["lecture1.pdf#2 (Binomial)"]


# -- verifier -----------------------------------------------------------------------------


async def test_verify_answer_agrees_and_disagrees(session: Session):
    ok = await session.call(
        "verify_answer", course_id=COURSE, question="P(D|+)?", candidate_answer="0.5"
    )
    assert ok["verdict"] == "agrees" and ok["corrected_answer"] is None
    bad = await session.call(
        "verify_answer",
        course_id=COURSE,
        question="P(D|+)?",
        candidate_answer="0.9",
        context="sensitivity 0.9",
        independent_check=True,
    )
    assert bad["verdict"] == "disagrees" and bad["corrected_answer"] == "0.5"
    body = session.fake.calls("POST", rf"/courses/{COURSE}/verify-answer")[-1].content
    assert b"sensitivity 0.9" in body and b'"independent_check":true' in body.replace(b" ", b"")


async def test_verify_answer_explains_when_the_endpoint_is_missing(session: Session):
    session.fake.verify_supported = False
    message = await session.fail(
        "verify_answer", course_id=COURSE, question="1+1?", candidate_answer="2"
    )
    assert "verify-answer endpoint" in message and "mcp/README.md" in message


async def test_verify_answer_unknown_course_is_not_mistaken_for_missing_endpoint(session: Session):
    session.fake.responses[("POST", f"/courses/{COURSE}/verify-answer")] = (
        404,
        {"detail": "Course not found"},
    )
    message = await session.fail(
        "verify_answer", course_id=COURSE, question="1+1?", candidate_answer="2"
    )
    assert "Course not found" in message and "endpoint yet" not in message


# -- past papers --------------------------------------------------------------------------


async def test_list_past_papers(session: Session):
    papers = await session.call("list_past_papers", course_id=COURSE)
    assert papers[0]["year"] == 2020 and papers[0]["exam_type"] == "final"
    assert papers[0]["question_count"] == 1


async def test_get_questions_with_and_without_answers(session: Session):
    plain = await session.call("get_questions", course_id=COURSE)
    q = plain["questions"][0]
    assert plain["total"] == 1 and q["paper"] == "exam2020.pdf" and q["label"] == "1(a)"
    assert q["topics"][0]["name"] == "Bayes" and q["answer"] is None
    full = await session.call("get_questions", course_id=COURSE, include_answers=True)
    answer = full["questions"][0]["answer"]
    assert answer["final_answer"] == "0.5" and answer["verified"] is True
    by_topic = await session.call("get_questions", course_id=COURSE, topic_id=TOPIC_B)
    assert by_topic["total"] == 0
    by_doc = await session.call(
        "get_questions", course_id=COURSE, document_id=PAPER_DOC, topic_id=TOPIC_A
    )
    assert by_doc["total"] == 1


async def test_map_question_to_topics_stored_mapping(session: Session):
    out = await session.call("map_question_to_topics", course_id=COURSE, question_id=QUESTION)
    assert out["method"] == "stored_mapping"
    assert out["topics"][0]["name"] == "Bayes" and out["topics"][0]["confidence"] == 0.91
    assert out["supporting_slides"] == ["lecture1.pdf#1"]


async def test_map_question_to_topics_remap_runs_the_mapper_job(session: Session):
    out = await session.call(
        "map_question_to_topics", course_id=COURSE, question_id=QUESTION, remap=True
    )
    assert out["method"] == "remapped"
    req = session.fake.calls("POST", rf"/courses/{COURSE}/questions/map")[0]
    assert PAPER_DOC.encode() in req.content


async def test_map_question_text_uses_slide_search_and_says_it_is_approximate(session: Session):
    out = await session.call(
        "map_question_to_topics", course_id=COURSE, text="Use Bayes rule to invert"
    )
    assert out["method"] == "slide_search"
    assert out["topics"][0]["name"] == "Bayes"
    assert out["topics"][0]["confidence"] > out["topics"][1]["confidence"]
    assert "Approximate" in out["note"]


async def test_map_question_needs_exactly_one_input(session: Session):
    assert "exactly one" in await session.fail("map_question_to_topics", course_id=COURSE)
    assert "exactly one" in await session.fail(
        "map_question_to_topics", course_id=COURSE, question_id=QUESTION, text="x"
    )


async def test_past_paper_trends_with_backtest(session: Session):
    out = await session.call("past_paper_trends", course_id=COURSE, top=1, backtest_k=2)
    assert out["papers_used"] == 4
    assert [t["topic"] for t in out["topics"]] == ["Bayes"]  # rank 1, even though listed second
    assert out["topics"][0]["direction"] == "rising" and out["topics"][0]["predict_score"] == 0.812
    assert out["topics"][0]["last_seen"] == "2020 (sitting 2)"
    assert out["backtest"]["k"] == 2 and out["backtest"]["mean_precision"] == 0.6
    assert out["backtest"]["baseline_mean_precision"] == 0.4
    skip = await session.call("past_paper_trends", course_id=COURSE, include_backtest=False)
    assert skip["backtest"] is None


async def test_past_paper_trends_without_papers_says_so(session: Session):
    session.fake.responses[("GET", f"/courses/{COURSE}/trends")] = (
        200,
        {
            "n_papers": 0,
            "n_sittings": 0,
            "unmapped_marks_share": 0,
            "topics": [],
            "papers_skipped": [{"filename": "a.pdf", "reason": "year unknown"}],
        },
    )
    out = await session.call("past_paper_trends", course_id=COURSE)
    assert out["topics"] == [] and "a.pdf (year unknown)" in out["message"]


# -- quizzes ------------------------------------------------------------------------------


async def test_build_quiz_waits_until_ready(session: Session):
    quiz = await session.call("build_quiz", course_id=COURSE, size=1, topic_ids=[TOPIC_A])
    assert quiz["status"] == "ready" and quiz["quiz_id"] == QUIZ
    item = quiz["items"][0]
    assert item["item_id"] == ITEM and item["reference_answer"] is None
    assert b"topic_ids" in session.fake.calls("POST", rf"/courses/{COURSE}/quizzes")[0].content


async def test_build_quiz_without_wait_and_get_quiz(session: Session):
    quiz = await session.call("build_quiz", course_id=COURSE, wait=False)
    assert quiz["status"] == "building" and "get_quiz" in quiz["message"]
    assert (await session.call("get_quiz", quiz_id=QUIZ))["status"] == "building"
    again = await session.call("get_quiz", quiz_id=QUIZ)
    assert again["status"] == "ready"


async def test_submit_answer_right_and_wrong(session: Session):
    right = await session.call("submit_answer", quiz_id=QUIZ, item_id=ITEM, answer="0.5")
    assert right["correct"] is True and right["credit"] == 1.0
    assert right["knowledge"] == [{"topic": "Bayes", "p_known_before": 0.2, "p_known_after": 0.457}]
    assert right["mistake_card_created"] is False
    wrong = await session.call("submit_answer", quiz_id=QUIZ, item_id=ITEM, answer="0.9")
    assert wrong["correct"] is False and wrong["mistake_card_created"] is True
    assert wrong["reference_answer"] == "0.5"


# -- study plan and triage ----------------------------------------------------------------


async def test_study_plan_needs_an_exam_date_then_returns_days(session: Session):
    none = await session.call("get_study_plan", course_id=COURSE)
    assert none["days"] == [] and "set_exam_settings" in none["message"]
    exam = await session.call("set_exam_settings", course_id=COURSE, exam_date="2026-12-05")
    assert exam["days_left"] == 10 and exam["saved"] is True
    plan = await session.call("get_study_plan", course_id=COURSE, days=2)
    assert plan["total_days"] == 5 and len(plan["days"]) == 2
    block = plan["days"][0]["blocks"][0]
    assert block["topic"] == "Bayes" and block["reason"]
    assert plan["expected_score_after"] > plan["expected_score_before"]
    assert plan["notes"] == ["Plan note"]


async def test_set_exam_settings_rejects_bad_dates(session: Session):
    assert "YYYY" not in await session.fail(
        "set_exam_settings", course_id=COURSE, exam_date="15/12/2026"
    )
    assert not session.fake.calls("PUT", rf"/courses/{COURSE}/exam")


async def test_triage_passes_budget_and_limits_entries(session: Session):
    out = await session.call("triage", course_id=COURSE, hours=10.0, days=3, by="slide", limit=3)
    assert out["by"] == "slide" and out["hours"] == 10.0
    assert len(out["entries"]) == 3 and out["cutoff_rank"] == 2
    assert out["entries"][0]["above_cutoff"] is True and out["entries"][2]["above_cutoff"] is False
    req = session.fake.calls("GET", rf"/courses/{COURSE}/triage")[0]
    assert dict(req.url.params) == {"hours": "10.0", "days": "3", "by": "slide"}


# -- note checker -------------------------------------------------------------------------


async def test_check_my_notes_runs_the_job_then_returns_live_findings(session: Session):
    out = await session.call(
        "check_my_notes", document_id=SLIDES_DOC, pages=[1, 2], sides=["right"]
    )
    assert out["job"]["status"] == "done"
    body = session.fake.calls("POST", rf"/documents/{SLIDES_DOC}/note-check")[0].content
    assert b'"pages":[1,2]' in body.replace(b" ", b"") and b"right" in body
    feedback = out["feedback"]
    # The dismissed finding is hidden by default.
    assert feedback["total"] == 2
    issue = next(f for f in feedback["findings"] if f["status"] == "issue")
    assert issue["id"] == FEEDBACK and issue["cites"][0]["ref"] == "lecture1.pdf#1"


async def test_check_my_notes_sends_an_empty_body_for_everything(session: Session):
    await session.call("check_my_notes", document_id=SLIDES_DOC, wait=False)
    req = session.fake.calls("POST", rf"/documents/{SLIDES_DOC}/note-check")[0]
    assert req.content in (b"{}", b"")


async def test_get_note_feedback_filters(session: Session):
    everything = await session.call(
        "get_note_feedback", document_id=SLIDES_DOC, include_dismissed=True
    )
    assert everything["total"] == 3
    issues = await session.call("get_note_feedback", document_id=SLIDES_DOC, status="issue")
    assert issues["total"] == 1
    page2 = await session.call("get_note_feedback", document_id=SLIDES_DOC, page=2)
    assert [f["status"] for f in page2["findings"]] == ["ok"]
    empty = await session.call("get_note_feedback", document_id=SLIDES_DOC, page=9)
    assert empty["total"] == 0 and "Nothing matches" in empty["message"]


async def test_note_feedback_stale_is_flagged(session: Session):
    from .fakeapi import SLIDE_1 as S1

    session.fake.responses[("GET", f"/documents/{SLIDES_DOC}/note-feedback")] = (
        200,
        [
            {
                "id": FEEDBACK,
                "document_id": SLIDES_DOC,
                "page": 1,
                "side": "left",
                "status": "issue",
                "severity": "warning",
                "quote": "[ink]",
                "message": "m",
                "suggestion": "s",
                "slide_ids": [S1],
                "confidence": 0.5,
                "stale": True,
                "dismissed": False,
                "created_at": "2026-11-24T10:00:00Z",
            }
        ],
    )
    out = await session.call("get_note_feedback", document_id=SLIDES_DOC)
    assert "stale" in out["message"]
