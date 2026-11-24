"""The demo seed script, with ocw.mit.edu mocked and a real app on a temp database."""

from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from app.papers import meta
from scripts import seed_demo
from scripts.seed_demo import COURSES, Lemma, SeedError

from .conftest import FakeOcw


def run(argv: list[str], ocw: FakeOcw, api: Any = None) -> int:
    return seed_demo.main(argv, ocw=ocw.client(), api=api)


class NoApi:
    """An API client that fails the test if anything calls it."""

    def request(self, *args: Any, **kwargs: Any) -> Any:  # pragma: no cover - failure path
        raise AssertionError(f"the API must not be called: {args}")

    def __getattr__(self, name: str) -> Any:  # pragma: no cover - failure path
        raise AssertionError(f"the API must not be called: {name}")


def papers_of(api: TestClient, course_id: str) -> dict[str, dict]:
    res = api.get(f"/courses/{course_id}/papers")
    assert res.status_code == 200, res.text
    return {p["filename"]: p for p in res.json()}


def course_id_from(out: str) -> str:
    return out.rsplit("DEMO_COURSE_IDS=", 1)[1].split(maxsplit=1)[0]


# -- the catalogue --------------------------------------------------------------------------


@pytest.mark.parametrize("key", sorted(COURSES))
def test_catalogue_is_consistent(key: str):
    spec = COURSES[key]
    items = [*spec.slides, *spec.exams, *spec.practice, *spec.solutions]
    names = [i.filename for i in items]
    assert len(names) == len(set(names)), "file names must be unique"
    slugs = [i.slug for i in items]
    assert len(slugs) == len(set(slugs))
    assert all(i.kind == "slides" for i in spec.slides)
    assert all(i.kind == "past_paper" for i in (*spec.exams, *spec.practice))
    assert all(
        spec.resource_url(i).startswith(f"{seed_demo.OCW}/courses/{spec.ocw_path}/") for i in items
    )


def test_the_6041_catalogue_matches_the_research_notes():
    spec = COURSES["6.041"]
    assert len(spec.slides) == 25 and len(spec.exams) == 9 and len(spec.solutions) == 9
    assert seed_demo.DEFAULT_COURSE == "6.041"
    assert len(COURSES["18.05"].exams) == 3 and len(COURSES["18.05"].practice) == 5


@pytest.mark.parametrize("key", sorted(COURSES))
def test_exam_file_names_give_the_paper_metadata_the_app_guesses_from(key: str):
    """Year, term and exam type come from the file name, so they must be readable there."""
    spec = COURSES[key]
    for item in (*spec.exams, *spec.practice):
        guess = meta.from_filename(item.filename)
        assert guess.year is not None, item.filename
        assert guess.term in {"Fall", "Spring"}, item.filename
        assert guess.exam_type in {"quiz", "midterm", "final"}, item.filename
    quiz = meta.from_filename("6041_quiz1_spring_2009.pdf")
    assert (quiz.year, quiz.term, quiz.exam_type) == (2009, "Spring", "quiz")


def test_select_items_puts_decks_first_and_limit_caps_each_kind():
    spec = COURSES["6.041"]
    items = seed_demo.select_items(spec, limit=2)
    assert [i.kind for i in items] == ["slides", "slides", "past_paper", "past_paper"]
    everything = seed_demo.select_items(COURSES["18.05"], with_practice=True)
    kinds = [i.kind for i in everything]
    assert kinds == sorted(kinds, key=lambda k: k != "slides")
    assert len(everything) == len(COURSES["18.05"].slides) + 3 + 5


# -- dry run --------------------------------------------------------------------------------


def test_dry_run_lists_resolved_urls_and_uploads_nothing(ocw: FakeOcw, capsys):
    assert run(["--dry-run", "--limit", "1"], ocw, api=NoApi()) == 0
    out = capsys.readouterr().out
    assert "6041_lecture_01.pdf" in out and "6041_quiz1_fall_2010.pdf" in out
    assert "resources/mit6_041f10_l01/" in out
    assert "/courses/6-041-probabilistic-systems-analysis-and-applied-probability-fall-2010/" in out
    assert "0123abcd_MIT6_041F10_L01.pdf" in out
    # Resolving reads the resource pages only: no PDF is downloaded.
    assert not any(url.endswith(".pdf") for url in ocw.requests)


def test_dry_run_without_resolving_makes_no_requests(ocw: FakeOcw, capsys):
    assert (
        run(["--dry-run", "--no-resolve", "--course", "18.05", "--limit", "2"], ocw, NoApi()) == 0
    )
    out = capsys.readouterr().out
    assert "18.05" in out and "1805_lec01.pdf" in out and "pdf:" not in out
    assert ocw.requests == []


def test_dry_run_reports_pages_that_do_not_resolve(ocw: FakeOcw, capsys):
    ocw.page_problems["mit6_041f10_l01"] = "404"
    ocw.page_problems["mit6_041f10_quiz01"] = "nolink"
    assert run(["--dry-run", "--limit", "1"], ocw, NoApi()) == 1
    out = capsys.readouterr().out
    assert "NOT RESOLVED: https://ocw.mit.edu/courses/" in out and "answered HTTP 404" in out
    assert "has no PDF link" in out


# -- seeding --------------------------------------------------------------------------------


def test_seed_uploads_decks_then_exams_through_the_normal_route(
    ocw: FakeOcw, api: TestClient, capsys
):
    assert run(["--limit", "2"], ocw, api) == 0
    captured = capsys.readouterr()
    course_id = course_id_from(captured.out)

    course = api.get(f"/courses/{course_id}").json()
    assert course["title"].startswith("6.041 Probabilistic Systems Analysis")
    assert "OCW" in course["title"]

    docs = api.get(f"/courses/{course_id}/documents").json()
    by_name = {d["filename"]: d for d in docs}
    assert list(by_name) == [
        "6041_lecture_01.pdf",
        "6041_lecture_02.pdf",
        "6041_quiz1_fall_2010.pdf",
        "6041_quiz1_fall_2009.pdf",
    ]
    assert {n: d["kind"] for n, d in by_name.items()} == {
        "6041_lecture_01.pdf": "slides",
        "6041_lecture_02.pdf": "slides",
        "6041_quiz1_fall_2010.pdf": "past_paper",
        "6041_quiz1_fall_2009.pdf": "past_paper",
    }
    assert all(d["status"] == "ready" for d in docs)
    assert by_name["6041_lecture_01.pdf"]["slide_count"] == 1
    assert len(api.get(f"/courses/{course_id}/topics").json()) > 0

    # The papers' year, term and type were read from the file names.
    papers = papers_of(api, course_id)
    fall10, fall09 = papers["6041_quiz1_fall_2010.pdf"], papers["6041_quiz1_fall_2009.pdf"]
    assert (fall10["year"], fall10["term"], fall10["exam_type"]) == (2010, "Fall", "quiz")
    assert fall09["year"] == 2009 and fall09["question_count"] > 0

    # Output: the id for DEMO_COURSE_IDS, the attribution, the licence.
    assert f"DEMO_COURSE_IDS={course_id}" in captured.out
    assert "CC BY-NC-SA 4.0" in captured.out and "Tsitsiklis" in captured.out
    assert "https://creativecommons.org/licenses/by-nc-sa/4.0/" in captured.out
    assert "only after seeding is finished" in captured.out
    assert "4 uploaded" in captured.out and "0 failed" in captured.out


def test_real_api_stores_the_description(ocw: FakeOcw, api: TestClient, capsys):
    assert run(["--limit", "1"], ocw, api) == 0
    assert "no `description` field" not in capsys.readouterr().err
    (course,) = api.get("/courses").json()
    assert "CC BY-NC-SA 4.0" in course["description"]


def test_missing_description_field_is_reported_not_hidden(ocw: FakeOcw, api: TestClient, capsys):
    class WithoutDescription(Lemma):  # an older API that drops the field
        def create_course(self, title: str, description: str) -> dict[str, Any]:
            created = super().create_course(title, description)
            return {k: v for k, v in created.items() if k != "description"}

    result = seed_demo.seed(
        WithoutDescription(api),
        ocw.client(),
        COURSES["6.041"],
        limit=1,
        sleep=lambda _: None,
        say=lambda _: None,
    )
    assert result.description_saved is False


def test_description_is_recorded_when_the_api_has_the_field(ocw: FakeOcw, api: TestClient):
    class WithDescription(Lemma):
        def create_course(self, title: str, description: str) -> dict[str, Any]:
            created = super().create_course(title, description)
            return {**created, "description": description}  # as an API that stores it would

    result = seed_demo.seed(
        WithDescription(api),
        ocw.client(),
        COURSES["6.041"],
        limit=1,
        sleep=lambda _: None,
        say=lambda _: None,
    )
    assert result.description_saved is True


def test_the_course_title_can_be_overridden(ocw: FakeOcw, api: TestClient, capsys):
    run(["--limit", "1", "--title", "Demo"], ocw, api)
    course_id = course_id_from(capsys.readouterr().out)
    assert api.get(f"/courses/{course_id}").json()["title"] == "Demo"


def test_failed_downloads_are_reported_and_resume_retries_only_those(
    ocw: FakeOcw, api: TestClient, capsys
):
    ocw.pdf_problems["mit6_041f10_l02"] = 500
    ocw.pdf_problems["mit6_041f10_quiz01"] = "notpdf"
    code = run(["--limit", "2"], ocw, api)
    captured = capsys.readouterr()
    assert code == 1
    assert "failed: 6041_lecture_02.pdf" in captured.err and "HTTP 500" in captured.err
    assert (
        "failed: 6041_quiz1_fall_2010.pdf" in captured.err
        and "did not return a PDF" in captured.err
    )
    assert "2 uploaded" in captured.out and "2 failed" in captured.out
    course_id = course_id_from(captured.out)
    assert f"--resume {course_id}" in captured.err

    ocw.pdf_problems.clear()
    assert run(["--limit", "2", "--resume", course_id], ocw, api) == 0
    out = capsys.readouterr().out
    assert "2 uploaded, 2 already there, 0 failed" in out
    names = [d["filename"] for d in api.get(f"/courses/{course_id}/documents").json()]
    assert sorted(names) == sorted(set(names)) and len(names) == 4
    assert len(api.get("/courses").json()) == 1  # no second course was created


def test_a_missing_resource_page_fails_that_file_only(ocw: FakeOcw, api: TestClient, capsys):
    ocw.page_problems["mit6_041f10_l01"] = "404"
    assert run(["--limit", "2"], ocw, api) == 1
    captured = capsys.readouterr()
    assert "failed: 6041_lecture_01.pdf" in captured.err and "answered HTTP 404" in captured.err
    assert "1 failed" in captured.out
    course_id = course_id_from(captured.out)
    names = [d["filename"] for d in api.get(f"/courses/{course_id}/documents").json()]
    assert "6041_lecture_02.pdf" in names and "6041_lecture_01.pdf" not in names


def test_transient_ocw_errors_are_retried(ocw: FakeOcw, api: TestClient):
    ocw.flaky["mit6_041f10_l01"] = 2  # two 503s, then the file
    result = seed_demo.seed(
        Lemma(api),
        ocw.client(),
        COURSES["6.041"],
        limit=1,
        sleep=lambda _: None,
        say=lambda _: None,
    )
    assert result.ok and "6041_lecture_01.pdf" in result.uploaded
    assert ocw.pdf_hits["mit6_041f10_l01"] == 3


def test_download_gives_up_after_the_attempts_and_reports_why():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, text="busy")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SeedError, match="HTTP 503"):
        seed_demo.download_pdf(client, "https://ocw.mit.edu/x.pdf", sleep=lambda _: None)
    assert len(calls) == seed_demo.DOWNLOAD_ATTEMPTS


def test_client_errors_are_not_retried():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404, text="gone")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SeedError, match="HTTP 404"):
        seed_demo.download_pdf(client, "https://ocw.mit.edu/x.pdf", sleep=lambda _: None)
    assert len(calls) == 1


def test_oversized_pdfs_are_refused(monkeypatch: pytest.MonkeyPatch, ocw: FakeOcw):
    monkeypatch.setattr(seed_demo, "MAX_PDF_BYTES", 100)
    with pytest.raises(SeedError, match="over the"):
        seed_demo.download_pdf(
            ocw.client(),
            "https://ocw.mit.edu/courses/x/0123abcd_MIT6_041F10_L01.pdf",
            sleep=lambda _: None,
        )


def test_unauthorized_explains_the_token(ocw: FakeOcw):
    class Unauthorized:
        def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            return httpx.Response(401, json={"detail": "Not authenticated"})

    with pytest.raises(SeedError, match="--token"):
        Lemma(Unauthorized()).create_course("t", "d")


def test_generate_flag_starts_notes_and_answers(ocw: FakeOcw, api: TestClient, capsys):
    assert run(["--limit", "1", "--generate"], ocw, api) == 0
    out = capsys.readouterr().out
    course_id = course_id_from(out)
    assert "study notes and reference answers" in out
    notes = api.get(f"/courses/{course_id}/study-notes").json()
    assert notes["sections"], "notes were generated"


def test_solutions_are_downloaded_to_a_folder_and_never_uploaded(
    ocw: FakeOcw, tmp_path: Path, capsys
):
    target = tmp_path / "solutions"
    assert run(["--solutions-dir", str(target), "--limit", "3"], ocw, NoApi()) == 0
    files = sorted(p.name for p in target.iterdir())
    assert files == [
        "6041_quiz1_fall_2009_solutions.pdf",
        "6041_quiz1_fall_2010_solutions.pdf",
        "6041_quiz1_spring_2009_solutions.pdf",
    ]
    assert all(p.read_bytes().startswith(b"%PDF-") for p in target.iterdir())
    assert "Saved 3 solution files" in capsys.readouterr().out


def test_bad_arguments(ocw: FakeOcw, capsys):
    assert run(["--limit", "0"], ocw, NoApi()) == 2
    assert "--limit must be at least 1" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run(["--course", "9.99"], ocw, NoApi())


def test_attribution_text_carries_the_licence_terms():
    for spec in COURSES.values():
        text = seed_demo.attribution(spec)
        assert "MIT OpenCourseWare" in text and "CC BY-NC-SA 4.0" in text
        assert spec.base() in text and "Not endorsed by MIT" in text and "Non-commercial" in text
