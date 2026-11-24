"""Seed the public demo course from MIT OpenCourseWare.

Creates a course through Lemma's HTTP API and uploads the slide decks and past exams of an
MIT OCW course through the normal upload route. The PDFs are downloaded from ocw.mit.edu when
the script runs and are never stored in this repository.

    python scripts/seed_demo.py --dry-run                 # list what would be downloaded
    python scripts/seed_demo.py --limit 2                 # a small trial: 2 decks, 2 exams
    python scripts/seed_demo.py                           # 6.041 (the default), against localhost
    python scripts/seed_demo.py --course 18.05            # the fallback course
    python scripts/seed_demo.py --api-url https://api.example.com --token "$LEMMA_TOKEN"

Run it from ``api/``. It prints the course id to put in ``DEMO_COURSE_IDS``. Do that only
after seeding finishes: a demo course is read-only for everyone, the owner included.

The material is CC BY-NC-SA 4.0 (credit MIT OCW and the authors, say what was changed, share
alike, non-commercial only). The attribution text is printed at the end; see
docs/research/public-dataset.md for what the licence allows.

The credit is stored in the course's ``description`` (migration 0006). Against an older API
without that field, the script reports that the credit was not kept.
"""

import argparse
import os
import re
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx2 as httpx

OCW = "https://ocw.mit.edu"
LICENCE_NAME = "CC BY-NC-SA 4.0"
LICENCE_URL = "https://creativecommons.org/licenses/by-nc-sa/4.0/"
USER_AGENT = "lemma-demo-seed/1.0 (educational demo using MIT OpenCourseWare, CC BY-NC-SA)"
MAX_PDF_BYTES = 50 * 1024 * 1024  # the API's upload limit
DOWNLOAD_ATTEMPTS = 3

Kind = Literal["slides", "past_paper"]


@dataclass(frozen=True)
class Item:
    kind: Kind
    #: OCW resource slug: the page is /courses/<course>/resources/<slug>/ and links the PDF.
    slug: str
    #: The file name Lemma stores. It carries the year, term and exam type that the paper
    #: metadata guesser reads (see app/papers/meta.py), and is what citations show.
    filename: str


@dataclass(frozen=True)
class CourseSpec:
    key: str
    #: Path segment of the OCW course, /courses/<ocw_path>/.
    ocw_path: str
    #: The title the course gets in Lemma.
    title: str
    #: One-line credit for the description.
    credit: str
    slides: tuple[Item, ...]
    exams: tuple[Item, ...]
    #: Extra practice exams, uploaded only with --with-practice.
    practice: tuple[Item, ...] = ()
    #: Solutions: never uploaded (they would be parsed as exam questions). --solutions-dir
    #: downloads them for hand-making gold answers for the evaluation.
    solutions: tuple[Item, ...] = ()
    notes: str = ""

    def base(self) -> str:
        return f"{OCW}/courses/{self.ocw_path}"

    def resource_url(self, item: Item) -> str:
        return f"{self.base()}/resources/{item.slug}/"


def _slides(prefix: str, slugs: Sequence[str], name: Callable[[str], str]) -> tuple[Item, ...]:
    return tuple(Item("slides", f"{prefix}{s}", name(s)) for s in slugs)


def _exam(slug: str, filename: str) -> Item:
    return Item("past_paper", slug, filename)


_S041 = "mit6_041f10_"
_S1805 = "mit18_05_s22_"

#: (OCW suffix, Lemma file name). No suffix = Fall 2010, the course's own term.
_EXAMS_6041 = [
    ("quiz01", "6041_quiz1_fall_2010.pdf"),
    ("quiz01_f09", "6041_quiz1_fall_2009.pdf"),
    ("quiz01_s09", "6041_quiz1_spring_2009.pdf"),
    ("quiz02", "6041_quiz2_fall_2010.pdf"),
    ("quiz02_f09", "6041_quiz2_fall_2009.pdf"),
    ("quiz02_s08", "6041_quiz2_spring_2008.pdf"),
    ("final", "6041_final_fall_2010.pdf"),
    ("final_f09", "6041_final_fall_2009.pdf"),
    ("final_s09", "6041_final_spring_2009.pdf"),
]

# Class numbers that have slides (9, 14 and 25 do not).
_LECTURES_1805 = [
    *("01", "02", "03", "04", "05a", "05b", "06a", "06b", "07", "08"),
    *("10", "11", "12", "13", "15", "16", "17", "18", "19", "20"),
    *("21", "22", "23", "24", "26"),
]

COURSES: dict[str, CourseSpec] = {
    "6.041": CourseSpec(
        key="6.041",
        ocw_path="6-041-probabilistic-systems-analysis-and-applied-probability-fall-2010",
        title="6.041 Probabilistic Systems Analysis and Applied Probability (MIT OCW)",
        credit=(
            "MIT OpenCourseWare, 6.041 / 6.431 Probabilistic Systems Analysis and Applied "
            "Probability, Fall 2010, Prof. John Tsitsiklis"
        ),
        slides=_slides(
            _S041,
            [f"l{n:02d}" for n in range(1, 26)],
            lambda s: f"6041_lecture_{s[1:]}.pdf",
        ),
        exams=tuple(_exam(f"{_S041}{suffix}", name) for suffix, name in _EXAMS_6041),
        solutions=tuple(
            _exam(f"{_S041}{suffix}_sol", name.replace(".pdf", "_solutions.pdf"))
            for suffix, name in _EXAMS_6041
        ),
        notes=(
            "The decks put several slides on each PDF page (two columns), so ingestion has to "
            "split them: check the slide counts after seeding."
        ),
    ),
    "18.05": CourseSpec(
        key="18.05",
        ocw_path="18-05-introduction-to-probability-and-statistics-spring-2022",
        title="18.05 Introduction to Probability and Statistics (MIT OCW)",
        credit=(
            "MIT OpenCourseWare, 18.05 Introduction to Probability and Statistics, Spring "
            "2022, Dr. Jeremy Orloff and Dr. Jennifer French Kamrin"
        ),
        slides=(
            *_slides(
                _S1805, [f"lec{n}_pdf" for n in _LECTURES_1805], lambda s: f"1805_{s[:-4]}.pdf"
            ),
            Item("slides", f"{_S1805}studio1_slides_pdf", "1805_studio1_slides.pdf"),
        ),
        exams=(
            _exam(f"{_S1805}exam01_pdf", "1805_midterm1_spring_2022.pdf"),
            _exam(f"{_S1805}exam02_pdf", "1805_midterm2_spring_2022.pdf"),
            _exam(f"{_S1805}exam_final_pdf", "1805_final_spring_2022.pdf"),
        ),
        practice=(
            _exam(f"{_S1805}prac_exam01a_pdf", "1805_practice_midterm1a_spring_2022.pdf"),
            _exam(f"{_S1805}prac_exam01b_pdf", "1805_practice_midterm1b_spring_2022.pdf"),
            _exam(f"{_S1805}prac_exam02a_pdf", "1805_practice_midterm2a_spring_2022.pdf"),
            _exam(f"{_S1805}prac_exam02b_pdf", "1805_practice_midterm2b_spring_2022.pdf"),
            _exam(f"{_S1805}prac_exam_final_pdf", "1805_practice_final_spring_2022.pdf"),
        ),
        solutions=(
            _exam(f"{_S1805}exam01_sol_pdf", "1805_midterm1_spring_2022_solutions.pdf"),
            _exam(f"{_S1805}exam02_sol_pdf", "1805_midterm2_spring_2022_solutions.pdf"),
            _exam(f"{_S1805}exam_final_sol_pdf", "1805_final_spring_2022_solutions.pdf"),
        ),
        notes="One slide per page, so slide citations work without splitting.",
    ),
}
DEFAULT_COURSE = "6.041"


class SeedError(RuntimeError):
    """A failure with a message fit to print."""


# -- planning and downloading ---------------------------------------------------------------

_PDF_HREF = re.compile(r"""href=["']([^"']+?\.pdf)["']""", re.IGNORECASE)


@dataclass
class Planned:
    item: Item
    page_url: str
    pdf_url: str | None = None
    error: str | None = None


def select_items(
    spec: CourseSpec, *, limit: int | None = None, with_practice: bool = False
) -> list[Item]:
    """Slide decks first (topics are built from them), then exams. ``limit`` caps each kind."""
    exams = list(spec.exams) + (list(spec.practice) if with_practice else [])
    slides = list(spec.slides)
    if limit is not None:
        slides, exams = slides[:limit], exams[:limit]
    return slides + exams


def resolve_pdf_url(ocw: httpx.Client, spec: CourseSpec, item: Item) -> str:
    """The OCW resource page links its PDF under a content-hash name (``<hash>_L01.pdf``), so
    the real URL is read from the page at run time instead of being hard-coded."""
    page = spec.resource_url(item)
    try:
        response = ocw.get(page)
    except httpx.HTTPError as exc:
        raise SeedError(f"cannot reach {page}: {type(exc).__name__}: {exc}") from exc
    if response.status_code != httpx.codes.OK:
        raise SeedError(f"{page} answered HTTP {response.status_code}")
    # Prefer a link inside this course, and keep OCW's own order.
    links = _PDF_HREF.findall(response.text)
    own = [href for href in links if f"/courses/{spec.ocw_path}/" in href] or links
    if not own:
        raise SeedError(f"{page} has no PDF link (did OCW change the page layout?)")
    return str(httpx.URL(page).join(own[0]))


def plan(
    ocw: httpx.Client, spec: CourseSpec, items: Sequence[Item], *, resolve: bool = True
) -> list[Planned]:
    out = []
    for item in items:
        planned = Planned(item, spec.resource_url(item))
        if resolve:
            try:
                planned.pdf_url = resolve_pdf_url(ocw, spec, item)
            except SeedError as exc:
                planned.error = str(exc)
        out.append(planned)
    return out


def download_pdf(
    ocw: httpx.Client, url: str, *, sleep: Callable[[float], None] = time.sleep
) -> bytes:
    """GET a PDF with a few retries on network errors and 5xx; checks it is a PDF."""
    last = "unknown error"
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            response = ocw.get(url)
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code == httpx.codes.OK:
                body = response.content
                if not body.lstrip()[:5] == b"%PDF-":
                    raise SeedError(f"{url} did not return a PDF")
                if len(body) > MAX_PDF_BYTES:
                    raise SeedError(
                        f"{url} is {len(body) / 1024 / 1024:.0f} MB, over the "
                        f"{MAX_PDF_BYTES // 1024 // 1024} MB upload limit"
                    )
                return body
            last = f"HTTP {response.status_code}"
            if response.status_code < 500:
                break
        if attempt < DOWNLOAD_ATTEMPTS:
            sleep(1.0 * attempt)
    raise SeedError(f"could not download {url}: {last}")


# -- Lemma API ------------------------------------------------------------------------------


class Lemma:
    """The few Lemma API calls the seed needs, over any httpx-style client (``httpx2.Client``,
    or a Starlette ``TestClient`` in the tests)."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self.client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise SeedError(f"cannot reach Lemma ({method} {path}): {exc}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            hint = (
                " Set --token to a current Supabase access token."
                if response.status_code == 401
                else ""
            )
            raise SeedError(f"Lemma {method} {path} -> {response.status_code}: {detail}.{hint}")
        return response.json() if response.content else None

    def create_course(self, title: str, description: str) -> dict[str, Any]:
        # `description` is ignored by an API without that field; the caller checks the reply.
        return self.call("POST", "/courses", json={"title": title, "description": description})

    def upload(self, course_id: str, filename: str, content: bytes, kind: Kind) -> dict[str, Any]:
        return self.call(
            "POST",
            f"/courses/{course_id}/documents",
            files={"file": (filename, content, "application/pdf")},
            data={"kind": kind},
        )

    def documents(self, course_id: str) -> list[dict[str, Any]]:
        return self.call("GET", f"/courses/{course_id}/documents")

    def topics(self, course_id: str) -> list[dict[str, Any]]:
        return self.call("GET", f"/courses/{course_id}/topics")

    def papers(self, course_id: str) -> list[dict[str, Any]]:
        return self.call("GET", f"/courses/{course_id}/papers")

    def generate(self, course_id: str, path: str) -> dict[str, Any]:
        return self.call("POST", f"/courses/{course_id}/{path}")


# -- the seed -------------------------------------------------------------------------------


@dataclass
class SeedResult:
    course_id: str
    title: str
    description_saved: bool
    uploaded: list[str] = field(default_factory=list)
    skipped_existing: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    not_ready: list[str] = field(default_factory=list)
    slides: int = 0
    topics: int = 0
    questions: int = 0

    @property
    def ok(self) -> bool:
        return not self.failed and not self.not_ready


def attribution(spec: CourseSpec) -> str:
    return (
        f"{spec.credit}. Licensed {LICENCE_NAME} ({LICENCE_URL}). Source: "
        f"{spec.base()}/. Lemma splits the slides into single slides, extracts their text, "
        "maps exam questions to topics and generates study notes, quizzes and answers from "
        "them; those derived works are shared under the same licence. Not endorsed by MIT. "
        "Non-commercial use only."
    )


def wait_ready(
    lemma: Lemma,
    course_id: str,
    names: Sequence[str],
    *,
    timeout: float,
    poll: float,
    sleep: Callable[[float], None],
    say: Callable[[str], None],
) -> list[str]:
    """Wait until every named document is ready or failed. Returns those that are not ready."""
    deadline = time.monotonic() + timeout
    last = ""
    while True:
        docs = {d["filename"]: d for d in lemma.documents(course_id)}
        pending = [n for n in names if docs.get(n, {}).get("status") not in ("ready", "failed")]
        state = f"{len(names) - len(pending)}/{len(names)} documents processed"
        if state != last:
            say(f"  {state}")
            last = state
        if not pending:
            return [n for n in names if docs.get(n, {}).get("status") != "ready"]
        if time.monotonic() >= deadline:
            say(f"  gave up waiting after {timeout:.0f}s; still processing: {', '.join(pending)}")
            return [n for n in names if docs.get(n, {}).get("status") != "ready"]
        sleep(poll)


def seed(
    lemma: Lemma,
    ocw: httpx.Client,
    spec: CourseSpec,
    *,
    limit: int | None = None,
    with_practice: bool = False,
    resume: str | None = None,
    title: str | None = None,
    generate: bool = False,
    timeout: float = 1800.0,
    poll: float = 3.0,
    delay: float = 0.3,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> SeedResult:
    items = select_items(spec, limit=limit, with_practice=with_practice)
    description = attribution(spec)
    if resume:
        existing = {d["filename"] for d in lemma.documents(resume)}
        result = SeedResult(resume, title or spec.title, description_saved=True)
        say(f"Adding to course {resume} ({len(existing)} documents already there).")
    else:
        created = lemma.create_course(title or spec.title, description)
        result = SeedResult(
            created["id"],
            created["title"],
            description_saved=created.get("description") == description,
        )
        existing = set()
        say(f"Created course {created['id']}: {created['title']}")

    def upload_group(group: Sequence[Item]) -> list[str]:
        names: list[str] = []
        for item in group:
            if item.filename in existing:
                result.skipped_existing.append(item.filename)
                continue
            say(f"- {item.filename}: downloading")
            try:
                url = resolve_pdf_url(ocw, spec, item)
                content = download_pdf(ocw, url, sleep=sleep)
                doc = lemma.upload(result.course_id, item.filename, content, item.kind)
            except SeedError as exc:
                result.failed.append((item.filename, str(exc)))
                say(f"  FAILED: {exc}")
                continue
            names.append(item.filename)
            result.uploaded.append(item.filename)
            say(f"  uploaded ({len(content) / 1024:.0f} KB, {doc['page_count']} pages)")
            if delay:
                sleep(delay)
        return names

    # Decks first: topics are built from them, and exam questions are mapped to topics.
    slide_names = upload_group([i for i in items if i.kind == "slides"])
    if slide_names:
        say("Waiting for the slide decks to be processed...")
        result.not_ready += wait_ready(
            lemma, result.course_id, slide_names, timeout=timeout, poll=poll, sleep=sleep, say=say
        )
        deadline = time.monotonic() + min(timeout, 600.0)
        while not lemma.topics(result.course_id) and time.monotonic() < deadline:
            sleep(poll)
    paper_names = upload_group([i for i in items if i.kind == "past_paper"])
    if paper_names:
        say("Waiting for the past papers to be processed...")
        result.not_ready += wait_ready(
            lemma, result.course_id, paper_names, timeout=timeout, poll=poll, sleep=sleep, say=say
        )
    if generate:
        say("Starting study notes and reference answers (these use the AI model)...")
        lemma.generate(result.course_id, "study-notes/generate")
        lemma.generate(result.course_id, "answers")

    docs = lemma.documents(result.course_id)
    result.slides = sum(d["slide_count"] for d in docs if d["kind"] == "slides")
    result.topics = len(lemma.topics(result.course_id))
    result.questions = sum(p["question_count"] for p in lemma.papers(result.course_id))
    return result


def download_solutions(
    ocw: httpx.Client,
    spec: CourseSpec,
    directory: Path,
    *,
    limit: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> list[Path]:
    """Save the official solutions locally (never uploaded) for hand-making gold answers."""
    directory.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    for item in list(spec.solutions)[:limit]:
        try:
            content = download_pdf(ocw, resolve_pdf_url(ocw, spec, item), sleep=sleep)
        except SeedError as exc:
            say(f"- {item.filename}: FAILED: {exc}")
            continue
        path = directory / item.filename
        path.write_bytes(content)
        out.append(path)
        say(f"- {item.filename}: saved")
    return out


# -- command line ---------------------------------------------------------------------------


def print_plan(spec: CourseSpec, planned: Sequence[Planned], *, resolved: bool) -> None:
    print(f"{spec.title}")
    print(f"Source: {spec.base()}/  ({LICENCE_NAME})")
    print(f"{len(planned)} files:\n")
    for p in planned:
        print(f"[{p.item.kind:10}] {p.item.filename}")
        print(f"             page: {p.page_url}")
        if resolved:
            print(f"             pdf:  {p.pdf_url or 'NOT RESOLVED: ' + str(p.error)}")
    if spec.notes:
        print(f"\nNote: {spec.notes}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Seed the public demo course from MIT OpenCourseWare (see the module docs).",
    )
    p.add_argument("--course", choices=sorted(COURSES), default=DEFAULT_COURSE)
    p.add_argument("--dry-run", action="store_true", help="list the files and URLs; upload nothing")
    p.add_argument(
        "--no-resolve",
        action="store_true",
        help="with --dry-run: list the OCW page URLs without fetching them (no network)",
    )
    p.add_argument("--limit", type=int, metavar="N", help="at most N slide decks and N exams")
    p.add_argument("--with-practice", action="store_true", help="also upload practice exams")
    p.add_argument(
        "--api-url",
        default=os.environ.get("LEMMA_API_URL", "http://localhost:8000"),
        help="Lemma API (default $LEMMA_API_URL or http://localhost:8000)",
    )
    p.add_argument(
        "--token",
        default=os.environ.get("LEMMA_TOKEN"),
        help="Supabase access token (default $LEMMA_TOKEN); not needed in dev auth mode",
    )
    p.add_argument("--resume", metavar="COURSE_ID", help="add the missing files to this course")
    p.add_argument("--title", help="course title in Lemma (default from the course)")
    p.add_argument(
        "--generate",
        action="store_true",
        help="also start study notes and reference answers (uses the AI model)",
    )
    p.add_argument("--timeout", type=float, default=1800.0, help="seconds to wait per group")
    p.add_argument(
        "--solutions-dir",
        type=Path,
        help="only download the official solutions here (never uploaded), for making gold "
        "answers for the evaluation",
    )
    return p


def make_ocw_client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60.0, follow_redirects=True)


def main(
    argv: Sequence[str] | None = None, *, ocw: httpx.Client | None = None, api: Any = None
) -> int:
    args = build_parser().parse_args(argv)
    spec = COURSES[args.course]
    if args.limit is not None and args.limit < 1:
        print("error: --limit must be at least 1", file=sys.stderr)
        return 2
    ocw = ocw or make_ocw_client()
    items = select_items(spec, limit=args.limit, with_practice=args.with_practice)

    if args.dry_run:
        resolve = not args.no_resolve
        planned = plan(ocw, spec, items, resolve=resolve)
        print_plan(spec, planned, resolved=resolve)
        return 1 if any(p.error for p in planned) else 0

    if args.solutions_dir:
        saved = download_solutions(ocw, spec, args.solutions_dir, limit=args.limit)
        print(f"Saved {len(saved)} solution files to {args.solutions_dir}")
        return 0

    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    api = api or httpx.Client(base_url=args.api_url.rstrip("/"), headers=headers, timeout=300.0)
    try:
        result = seed(
            Lemma(api),
            ocw,
            spec,
            limit=args.limit,
            with_practice=args.with_practice,
            resume=args.resume,
            title=args.title,
            generate=args.generate,
            timeout=args.timeout,
        )
    except SeedError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(
        f"\nDone: {len(result.uploaded)} uploaded, {len(result.skipped_existing)} already there, "
        f"{len(result.failed)} failed. The course has {result.slides} slides, "
        f"{result.topics} topics and {result.questions} past-paper questions."
    )
    for name, why in result.failed:
        print(f"  failed: {name}: {why}", file=sys.stderr)
    for name in result.not_ready:
        print(f"  not ready: {name} (check GET /documents/<id>)", file=sys.stderr)
    print("\nCourse id for the public demo:")
    print(f"  DEMO_COURSE_IDS={result.course_id}")
    print(
        "Set it in the API's environment only after seeding is finished: demo courses are "
        "read-only for everyone, including this account."
    )
    print("\nAttribution (CC BY-NC-SA 4.0 requires showing this with the course):")
    print(f"  {attribution(spec)}")
    if not result.description_saved:
        print(
            "\nMissing in the backend: the courses table has no `description` field, so the "
            "attribution above was not saved on the course. To fix it, add `description` "
            "(nullable text) to the Course model, CourseCreate and Course schemas and a "
            "migration, then show it in the web app's demo banner. Until then, put this "
            "text in the demo page footer. The course title already names MIT OCW.",
            file=sys.stderr,
        )
    if not result.ok:
        print(f"\nRe-run with --resume {result.course_id} to retry what failed.", file=sys.stderr)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
