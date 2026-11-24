"""The Lemma MCP server: tools, resources and the wiring to the HTTP client.

Every tool is a thin call (or a few) to Lemma's HTTP API. The student's own assistant does
the writing and explaining; Lemma supplies the data and the deterministic checks.

Conventions:

- Slides are cited as ``deck.pdf#12`` (file name and slide number), each with a deep link
  that opens the slide in the Lemma web app.
- Tools that start a background job wait for it by default and report progress, and give up
  at ``LEMMA_JOB_TIMEOUT`` with the job id so the assistant can look again later.
- A failure raises ``ToolError`` with a message the assistant can act on.
"""

import functools
import re
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from lemma_mcp import __version__, models
from lemma_mcp.client import (
    LemmaClient,
    LemmaError,
    ProgressFn,
    SlideRef,
    require_uuid,
)
from lemma_mcp.config import Config

INSTRUCTIONS = """\
Lemma turns a course's slides and past papers into verified, complete study notes.

How to use these tools:
- Start with list_courses (or create_course, then upload_document for each PDF or PPTX).
- Slides are cited as 'deck.pdf#12'. Every slide result carries a deep link: give it to the
  student so they can open the slide. Never invent a slide number: use get_slide or
  search_course to check a claim against the slides.
- For maths, use verify_answer instead of trusting your own arithmetic: it re-computes the
  result with code.
- check_coverage shows which slides the study notes miss. past_paper_trends shows which
  topics the exams keep asking about. triage ranks what to study when time is short.
- The student's own margin notes are never edited. check_my_notes only reads them and
  returns feedback.
"""

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
UPLOAD_TYPES = {
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
PREVIEW_CHARS = 160
MAX_TOPIC_SLIDE_REFS = 40

CourseId = Annotated[str, Field(description="Course id (UUID), from list_courses")]
DocumentId = Annotated[str, Field(description="Document id (UUID), from list_documents")]


def _opt(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _round(value: Any, digits: int = 3) -> Any:
    return round(value, digits) if isinstance(value, float) else value


def _slide_label(number: int, title: str | None) -> str:
    return f"#{number}" + (f" ({title})" if title else "")


def build_server(
    config: Config | None = None,
    *,
    client: LemmaClient | None = None,
) -> MCPServer:
    """Create the server. Pass ``client`` to inject one (tests use a mock transport)."""
    config = config or Config.from_env()
    owns_client = client is None
    lemma = client or LemmaClient(config)

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owns_client:
                await lemma.aclose()

    mcp = MCPServer(
        "lemma",
        title="Lemma exam copilot",
        instructions=INSTRUCTIONS,
        version=__version__,
        lifespan=lifespan,
    )

    # -- registration helpers -----------------------------------------------------------

    def tool(
        title: str, *, read_only: bool = True, idempotent: bool | None = None
    ) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
        """Register a tool whose LemmaError becomes a readable ToolError."""

        def decorator(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
            @functools.wraps(fn)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                try:
                    return await fn(*args, **kwargs)
                except LemmaError as exc:
                    raise ToolError(str(exc)) from None

            mcp.tool(
                name=fn.__name__,
                title=title,
                annotations=ToolAnnotations(
                    title=title,
                    read_only_hint=read_only,
                    destructive_hint=False,
                    idempotent_hint=idempotent if idempotent is not None else read_only,
                    open_world_hint=False,
                ),
            )(wrapper)
            return fn

        return decorator

    def progress_of(ctx: Context) -> ProgressFn:
        async def report(progress: float, message: str) -> None:
            await ctx.report_progress(max(0.0, min(progress, 1.0)), 1.0, message)

        return report

    def job_state(job: dict[str, Any], label: str, *, waited: bool) -> models.JobState:
        status = job["status"]
        if status == "done":
            message = f"{label} finished."
        elif status == "failed":
            message = f"{label} failed: {job.get('error')}"
        elif waited:
            message = (
                f"{label} is still {status} after waiting {config.job_timeout:.0f}s. Call "
                f"get_job_status with job_id {job['id']} to check on it later."
            )
        else:
            message = (
                f"{label} started ({status}). Call get_job_status with job_id {job['id']} "
                "to follow it."
            )
        return models.JobState(
            job_id=job["id"],
            kind=job["kind"],
            status=status,
            progress=_round(float(job.get("progress") or 0.0)),
            error=job.get("error"),
            message=message,
        )

    async def run_job(
        job: dict[str, Any], label: str, ctx: Context, *, wait: bool
    ) -> models.JobState:
        if wait:
            job = await lemma.wait_for_job(job, label=label, progress=progress_of(ctx))
        return job_state(job, label, waited=wait)

    async def doc_names(course_id: str) -> dict[str, str]:
        docs = await lemma.get(f"/courses/{course_id}/documents")
        return {d["id"]: d["filename"] for d in docs}

    def document_out(doc: dict[str, Any], *, waited: bool = False) -> models.Document:
        status = doc["status"]
        message = None
        if status == "failed":
            message = (
                f"Processing failed: {doc.get('error') or 'unknown error'}. Fix the file and "
                "upload it again."
            )
        elif status != "ready":
            message = (
                "Still being processed"
                + (f" after waiting {config.job_timeout:.0f}s" if waited else "")
                + ". Call get_document_status with this document_id to check again."
            )
        return models.Document(
            id=doc["id"],
            course_id=doc["course_id"],
            kind=doc["kind"],
            filename=doc["filename"],
            page_count=doc["page_count"],
            status=status,
            progress=_round(float(doc.get("progress") or 0.0)),
            slide_count=doc.get("slide_count", 0),
            error=doc.get("error"),
            message=message,
        )

    def coverage_out(cov: dict[str, Any], names: dict[str, str]) -> models.CoverageSummary:
        def ref(s: dict[str, Any]) -> str:
            name = names.get(s["document_id"], "slides")
            return f"{name}{_slide_label(s['number'], s.get('title'))}"

        def with_reason(s: dict[str, Any]) -> str:
            return f"{ref(s)}: {s['reason']}" if s.get("reason") else ref(s)

        return models.CoverageSummary(
            generated=cov["generated"],
            complete=cov["complete"],
            total_slides=cov["total_slides"],
            slides_with_text=cov["slides_with_text"],
            cited_slides=cov["cited_slides"],
            percent_cited=_round(cov["percent_cited"], 1),
            missing=[ref(s) for s in cov["missing"]],
            skipped=[with_reason(s) for s in cov["skipped"]],
            no_text=[ref(s) for s in cov["no_text"]],
            invalid_citations_dropped=cov["invalid_citations_dropped"],
        )

    def refs_of(ids: list[str], index: dict[str, SlideRef]) -> list[str]:
        return [index[i].ref for i in ids if i in index]

    def cites_of(ids: list[str], index: dict[str, SlideRef]) -> list[models.Citation]:
        return [models.Citation(ref=index[i].ref, url=index[i].url) for i in ids if i in index]

    # -- courses and documents ----------------------------------------------------------

    @tool("List courses")
    async def list_courses() -> list[models.Course]:
        """List the student's courses (id, title, creation time). Start here to get a course id."""
        rows = await lemma.get("/courses")
        return [
            models.Course(id=r["id"], title=r["title"], created_at=r["created_at"]) for r in rows
        ]

    @tool("Create a course", read_only=False, idempotent=False)
    async def create_course(
        title: Annotated[str, Field(description="Course name, e.g. 'MIT 18.05 Probability'")],
    ) -> models.Course:
        """Create an empty course. Then add slides and past papers with upload_document."""
        title = title.strip()
        if not title:
            raise LemmaError("title must not be empty.")
        row = await lemma.post("/courses", {"title": title})
        return models.Course(id=row["id"], title=row["title"], created_at=row["created_at"])

    @tool("List documents")
    async def list_documents(course_id: CourseId) -> list[models.Document]:
        """List a course's uploaded slide decks and past papers with their processing status."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        rows = await lemma.get(f"/courses/{course_id}/documents")
        return [document_out(r) for r in rows]

    @tool("Upload a document", read_only=False, idempotent=False)
    async def upload_document(
        course_id: CourseId,
        file_path: Annotated[
            str, Field(description="Path of a local .pdf or .pptx file on this machine")
        ],
        kind: Annotated[
            Literal["slides", "past_paper"],
            Field(description="'slides' for lecture decks, 'past_paper' for exam papers"),
        ] = "slides",
        wait: Annotated[
            bool, Field(description="Wait until processing finishes (text, OCR, slide split)")
        ] = True,
        *,
        ctx: Context,
    ) -> models.Document:
        """Upload a lecture deck or past paper (PDF or PPTX, up to 50 MB) from a local path.

        Processing extracts text per slide, runs OCR on image-only slides and, for past
        papers, splits the paper into questions and maps them to topics. With wait=true the
        tool reports progress and returns when the document is ready or has failed.
        """
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        path = Path(file_path).expanduser()
        if not path.is_file():
            raise LemmaError(f"No file at {str(path)!r}. Give the path of a .pdf or .pptx file.")
        content_type = UPLOAD_TYPES.get(path.suffix.lower())
        if content_type is None:
            raise LemmaError(
                f"{path.name!r} is not a PDF or PowerPoint file. Only .pdf and .pptx can be "
                "uploaded; export other formats to PDF first."
            )
        size = path.stat().st_size
        if size == 0:
            raise LemmaError(f"{path.name!r} is empty.")
        if size > MAX_UPLOAD_BYTES:
            raise LemmaError(
                f"{path.name!r} is {size / 1024 / 1024:.0f} MB; the limit is "
                f"{MAX_UPLOAD_BYTES // 1024 // 1024} MB. Split or compress the file."
            )
        content = await anyio.to_thread.run_sync(path.read_bytes)
        doc = await lemma.post(
            f"/courses/{course_id}/documents",
            files={"file": (path.name, content, content_type)},
            data={"kind": kind},
            timeout=max(config.timeout, 300.0),
        )
        if wait:
            doc = await lemma.wait_for_document(doc, progress=progress_of(ctx))
        return document_out(doc, waited=wait)

    @tool("Check a document's processing status")
    async def get_document_status(document_id: DocumentId) -> models.Document:
        """Status of an uploaded document: uploaded, processing, ready or failed, with progress."""
        document_id = require_uuid(document_id, "document_id", hint="Use list_documents.")
        return document_out(await lemma.get(f"/documents/{document_id}"))

    @tool("Check a background job")
    async def get_job_status(
        job_id: Annotated[str, Field(description="Job id returned by another tool")],
    ) -> models.JobState:
        """Look up a background job that an earlier tool started and did not wait for."""
        job_id = require_uuid(job_id, "job_id")
        job = await lemma.get(f"/jobs/{job_id}")
        return job_state(job, f"Job {job['kind']}", waited=False)

    # -- slides and search --------------------------------------------------------------

    @tool("List the slides of a document")
    async def list_slides(
        document_id: DocumentId,
        limit: Annotated[int, Field(ge=1, le=200, description="How many slides to return")] = 50,
        offset: Annotated[int, Field(ge=0, description="Skip this many slides")] = 0,
    ) -> models.SlideList:
        """List a deck's slides in order: number, title, a short preview and a deep link.

        Use get_slide for the full text of one slide.
        """
        document_id = require_uuid(document_id, "document_id", hint="Use list_documents.")
        doc = await lemma.get(f"/documents/{document_id}")
        slides = await lemma.get(f"/documents/{document_id}/slides")
        page = slides[offset : offset + limit]
        return models.SlideList(
            document_id=document_id,
            filename=doc["filename"],
            total=len(slides),
            offset=offset,
            slides=[
                models.SlideSummary(
                    number=s["number"],
                    page=s["page"],
                    title=s.get("title"),
                    preview=_preview(s["text"]),
                    url=lemma.slide_url(document_id, s["number"]),
                )
                for s in page
            ],
        )

    @tool("Read one slide")
    async def get_slide(
        document_id: DocumentId,
        number: Annotated[
            int | None, Field(ge=1, description="Slide number within the document (1-based)")
        ] = None,
        slide_id: Annotated[
            str | None, Field(description="Slide id (UUID) instead of a number")
        ] = None,
    ) -> models.SlideDetail:
        """Full text of one slide plus a deep link that opens it in the Lemma reader.

        Give either number or slide_id. Always cite slides as 'ref' (file#number).
        """
        document_id = require_uuid(document_id, "document_id", hint="Use list_documents.")
        if (number is None) == (slide_id is None):
            raise LemmaError("Give exactly one of number or slide_id.")
        doc = await lemma.get(f"/documents/{document_id}")
        slides = await lemma.get(f"/documents/{document_id}/slides")
        if number is not None:
            found = next((s for s in slides if s["number"] == number), None)
            if found is None:
                raise LemmaError(
                    f"{doc['filename']} has no slide {number}; it has {len(slides)} slides "
                    f"(numbered 1 to {len(slides)})."
                    if slides
                    else f"{doc['filename']} has no slides yet (status: {doc['status']})."
                )
        else:
            wanted = require_uuid(slide_id or "", "slide_id")
            found = next((s for s in slides if s["id"] == wanted), None)
            if found is None:
                raise LemmaError(f"Slide {wanted} is not in {doc['filename']}.")
        return models.SlideDetail(
            document_id=document_id,
            filename=doc["filename"],
            number=found["number"],
            page=found["page"],
            title=found.get("title"),
            text=found["text"],
            ocr_used=found["ocr_used"],
            url=lemma.slide_url(document_id, found["number"]),
            ref=f"{doc['filename']}#{found['number']}",
        )

    @tool("Search a course's slides")
    async def search_course(
        course_id: CourseId,
        query: Annotated[str, Field(min_length=1, max_length=500, description="What to look for")],
        k: Annotated[int, Field(ge=1, le=50, description="Number of hits")] = 8,
        kind: Annotated[
            Literal["slides", "past_paper", "all"],
            Field(description="Search slide decks, past papers, or both"),
        ] = "slides",
    ) -> list[models.SearchHit]:
        """Search the course (keyword and meaning combined). Returns the best slides with a
        snippet and a deep link. Use it to ground an answer in the course material."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        hits = await lemma.get(f"/courses/{course_id}/search", q=query, k=k, kind=kind)
        names = await doc_names(course_id)
        return [
            models.SearchHit(
                ref=f"{names.get(h['slide']['document_id'], 'slides')}#{h['slide']['number']}",
                document_id=h["slide"]["document_id"],
                number=h["slide"]["number"],
                title=h["slide"].get("title"),
                score=_round(h["score"]),
                snippet=h["snippet"],
                url=lemma.slide_url(h["slide"]["document_id"], h["slide"]["number"]),
            )
            for h in hits
        ]

    # -- topics, study notes, coverage --------------------------------------------------

    async def load_topics(course_id: str) -> models.TopicList:
        rows = await lemma.get(f"/courses/{course_id}/topics")
        if not rows:
            return models.TopicList(
                course_id=course_id,
                topics=[],
                message=(
                    "No topics yet. Upload slides and wait until they are ready; topics are "
                    "built automatically after the slides are processed."
                ),
            )
        index = await lemma.slide_index(course_id)
        return models.TopicList(
            course_id=course_id,
            topics=[
                models.TopicOut(
                    id=t["id"],
                    name=t["name"],
                    description=t["description"],
                    slide_count=len(t["slide_ids"]),
                    slides=refs_of(t["slide_ids"], index)[:MAX_TOPIC_SLIDE_REFS],
                )
                for t in rows
            ],
        )

    @tool("List a course's topics")
    async def list_topics(course_id: CourseId) -> models.TopicList:
        """The course's topics, in course order, with the slides that teach each one."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        return await load_topics(course_id)

    async def load_notes(
        course_id: str, *, topic: str | None = None, max_sections: int = 40
    ) -> models.StudyNotes:
        notes = await lemma.get(f"/courses/{course_id}/study-notes")
        names = await doc_names(course_id)
        cov = coverage_out(notes["coverage"], names)
        if not notes["sections"]:
            return models.StudyNotes(
                course_id=course_id,
                generated=False,
                sections=[],
                coverage=cov,
                message="No study notes yet. Run generate_study_notes first.",
            )
        index = await lemma.slide_index(course_id)
        sections = notes["sections"]
        if topic:
            needle = topic.lower()
            sections = [s for s in sections if needle in s["heading"].lower()]
        truncated = len(sections) > max_sections
        out = [
            models.NoteSectionOut(
                heading=s["heading"],
                points=[
                    models.NotePointOut(text=p["text"], cites=cites_of(p["slide_ids"], index))
                    for p in s["points"]
                ],
                skipped=[
                    f"{index[k['slide_id']].ref}: {k['reason']}"
                    for k in s["skipped"]
                    if k["slide_id"] in index
                ],
            )
            for s in sections[:max_sections]
        ]
        message = None
        if topic and not out:
            message = f"No section heading contains {topic!r}. Use list_topics for the headings."
        elif truncated:
            message = f"Showing {max_sections} of {len(sections)} sections; filter with topic."
        return models.StudyNotes(
            course_id=course_id,
            generated=True,
            sections=out,
            coverage=cov,
            truncated=truncated,
            message=message,
        )

    @tool("Generate study notes", read_only=False, idempotent=True)
    async def generate_study_notes(
        course_id: CourseId,
        wait: Annotated[bool, Field(description="Wait for the job to finish")] = True,
        *,
        ctx: Context,
    ) -> models.NotesJobResult:
        """(Re)generate the course's study notes. Every point cites the slides it came from,
        and the coverage report shows which slides no note uses. Slow on big courses."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        job = await lemma.post(f"/courses/{course_id}/study-notes/generate")
        state = await run_job(job, "Study notes", ctx, wait=wait)
        coverage = None
        if state.status == "done":
            cov = await lemma.get(f"/courses/{course_id}/coverage")
            coverage = coverage_out(cov, await doc_names(course_id))
        return models.NotesJobResult(job=state, coverage=coverage)

    @tool("Read the study notes")
    async def get_study_notes(
        course_id: CourseId,
        topic: Annotated[
            str | None, Field(description="Only sections whose heading contains this text")
        ] = None,
        max_sections: Annotated[int, Field(ge=1, le=200)] = 40,
    ) -> models.StudyNotes:
        """The generated study notes: sections by topic, each point with citations (slide ref
        and deep link), plus the coverage summary. Run generate_study_notes first."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        return await load_notes(course_id, topic=_opt(topic), max_sections=max_sections)

    @tool("Check slide coverage")
    async def check_coverage(course_id: CourseId) -> models.CoverageSummary:
        """Prove completeness: which slides the study notes cite, and every slide they do not.

        'missing' slides are silent gaps (regenerate the notes); 'skipped' slides were left
        out on purpose with a reason; 'no_text' slides had nothing extractable.
        """
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        cov = await lemma.get(f"/courses/{course_id}/coverage")
        return coverage_out(cov, await doc_names(course_id))

    # -- verifier -----------------------------------------------------------------------

    @tool("Verify a numerical answer")
    async def verify_answer(
        course_id: CourseId,
        question: Annotated[str, Field(min_length=1, max_length=4000, description="The question")],
        candidate_answer: Annotated[
            str, Field(min_length=1, max_length=2000, description="The answer to check")
        ],
        context: Annotated[
            str | None,
            Field(description="Optional extra facts or slide text the question depends on"),
        ] = None,
        independent_check: Annotated[
            bool, Field(description="Also solve it a second, different way (slower, safer)")
        ] = False,
    ) -> models.Verification:
        """Re-compute a numerical or symbolic answer with code and compare it to the candidate.

        Returns 'agrees', 'disagrees' (with the computed value) or 'unverifiable' (prose,
        proofs and sketches cannot be checked). Use it before telling a student that a maths
        answer is right: do not rely on mental arithmetic.
        """
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        body: dict[str, Any] = {
            "question": question,
            "answer": candidate_answer,
            "independent_check": independent_check,
        }
        if context:
            body["context"] = context
        try:
            out = await lemma.post(f"/courses/{course_id}/verify-answer", body)
        except LemmaError as exc:
            # A missing route (not a missing course) means the API predates this endpoint.
            if exc.status == 405 or (exc.status == 404 and exc.detail.lower() == "not found"):
                raise LemmaError(
                    "This Lemma API does not have the verify-answer endpoint yet "
                    "(POST /courses/{course_id}/verify-answer), so answers cannot be checked "
                    "from here. Update the API; see mcp/README.md for the contract."
                ) from exc
            raise
        return models.Verification(
            verdict=out["verdict"],
            reason=out.get("reason"),
            computed=out.get("computed"),
            corrected_answer=out.get("corrected_answer"),
            solutions_agree=out.get("solutions_agree"),
            duration_ms=out.get("duration_ms"),
        )

    # -- past papers --------------------------------------------------------------------

    @tool("List past papers")
    async def list_past_papers(course_id: CourseId) -> list[models.Paper]:
        """The course's past papers with year, term, exam type and question count."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        rows = await lemma.get(f"/courses/{course_id}/papers")
        return [
            models.Paper(
                document_id=r["document_id"],
                filename=r["filename"],
                title=r.get("title"),
                year=r.get("year"),
                term=r.get("term"),
                exam_type=r.get("exam_type"),
                question_count=r["question_count"],
            )
            for r in rows
        ]

    def topic_tags(rows: list[dict[str, Any]]) -> list[models.TopicTag]:
        return [
            models.TopicTag(
                topic_id=t["topic_id"],
                name=t["name"],
                confidence=_round(t.get("confidence")),
                source=t.get("source"),
            )
            for t in rows
        ]

    @tool("Get past-paper questions")
    async def get_questions(
        course_id: CourseId,
        document_id: Annotated[
            str | None, Field(description="Only this past paper (from list_past_papers)")
        ] = None,
        topic_id: Annotated[
            str | None, Field(description="Only questions mapped to this topic (from list_topics)")
        ] = None,
        include_answers: Annotated[
            bool, Field(description="Include the model answer (checked by the verifier)")
        ] = False,
        limit: Annotated[int, Field(ge=1, le=200)] = 30,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> models.QuestionList:
        """Questions from the course's past papers, with marks and mapped topics.

        Only answerable (leaf) questions are returned. With include_answers each carries the
        reference answer and whether the verifier confirmed its final value.
        """
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        if document_id:
            doc_id = require_uuid(document_id, "document_id", hint="Use list_past_papers.")
            rows = await lemma.get(f"/documents/{doc_id}/questions")
            rows = [q for q in rows if q["is_leaf"]]
        else:
            rows = await lemma.get(
                f"/courses/{course_id}/questions",
                topic_id=require_uuid(topic_id, "topic_id", hint="Use list_topics.")
                if topic_id
                else None,
                leaves_only="true",
            )
        if document_id and topic_id:
            tid = require_uuid(topic_id, "topic_id")
            rows = [q for q in rows if any(t["topic_id"] == tid for t in q["topics"])]
        papers = {
            p["document_id"]: p["filename"] for p in await lemma.get(f"/courses/{course_id}/papers")
        }
        page = rows[offset : offset + limit]
        out = []
        for q in page:
            answer = None
            a = q.get("answer")
            if include_answers and a:
                answer = models.AnswerOut(
                    answer=a["answer"],
                    final_answer=a.get("final_answer"),
                    verdict=a.get("verdict"),
                    verified=a.get("verdict") in ("agrees", "disagrees"),
                    corrected_answer=a.get("corrected_answer"),
                    cites=[f"slide:{s[:8]}" for s in a.get("slide_ids", [])],
                )
            out.append(
                models.QuestionOut(
                    id=q["id"],
                    paper=papers.get(q["document_id"], q["document_id"]),
                    label=q["label"],
                    text=q["text"],
                    marks=q.get("marks"),
                    page=q["page"],
                    topics=topic_tags(q["topics"]),
                    topic_source=q.get("topic_source"),
                    answer=answer,
                )
            )
        return models.QuestionList(total=len(rows), returned=len(out), questions=out)

    @tool("Map a question to topics", idempotent=True)
    async def map_question_to_topics(
        course_id: CourseId,
        question_id: Annotated[
            str | None, Field(description="A past-paper question id (from get_questions)")
        ] = None,
        text: Annotated[
            str | None, Field(description="Or the text of any question, to find related topics")
        ] = None,
        remap: Annotated[
            bool, Field(description="With question_id: re-run the mapper for its paper first")
        ] = False,
        *,
        ctx: Context,
    ) -> models.TopicMapping:
        """Which course topics does a question test?

        With question_id this returns the stored mapping (a student's manual label wins over
        the automatic one), with confidence and the slides that support it. With text it
        searches the slides and ranks the topics of the best-matching slides: an
        approximation, marked as such. Use remap=true to refresh a paper's automatic mapping.
        """
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        if (question_id is None) == (text is None):
            raise LemmaError("Give exactly one of question_id or text.")
        if question_id is not None:
            qid = require_uuid(question_id, "question_id", hint="Use get_questions.")
            q = await lemma.get(f"/questions/{qid}")
            method: Literal["stored_mapping", "slide_search", "remapped"] = "stored_mapping"
            if remap:
                job = await lemma.post(
                    f"/courses/{q['course_id']}/questions/map",
                    {"document_id": q["document_id"]},
                )
                state = await run_job(job, "Topic mapping", ctx, wait=True)
                if state.status != "done":
                    raise LemmaError(state.message)
                q = await lemma.get(f"/questions/{qid}")
                method = "remapped"
            index = await lemma.slide_index(q["course_id"])
            slide_ids = list(dict.fromkeys(s for t in q["topics"] for s in t["slide_ids"]))
            note = None
            if not q["topics"]:
                note = "This question has no mapped topics yet (is its paper processed?)."
            elif q["topic_source"] == "manual":
                note = "Manual (student) labels override the automatic mapping."
            return models.TopicMapping(
                method=method,
                question_id=qid,
                question=_preview(q["full_text"], 300),
                topics=topic_tags(q["topics"]),
                supporting_slides=refs_of(slide_ids, index)[:20],
                note=note,
            )

        query = (text or "").strip()
        if not query:
            raise LemmaError("text must not be empty.")
        hits = await lemma.get(f"/courses/{course_id}/search", q=query[:500], k=8, kind="slides")
        topics = await lemma.get(f"/courses/{course_id}/topics")
        weight: dict[str, float] = defaultdict(float)
        by_topic_slides: dict[str, list[str]] = defaultdict(list)
        hit_ids = {h["slide"]["id"]: h["score"] for h in hits}
        for t in topics:
            for sid in t["slide_ids"]:
                if sid in hit_ids:
                    weight[t["id"]] += hit_ids[sid]
                    by_topic_slides[t["id"]].append(sid)
        total = sum(weight.values())
        ranked = sorted(weight, key=lambda k: -weight[k])[:3]
        names = {t["id"]: t["name"] for t in topics}
        index = await lemma.slide_index(course_id)
        support = list(dict.fromkeys(s for tid in ranked for s in by_topic_slides[tid]))
        return models.TopicMapping(
            method="slide_search",
            question=_preview(query, 300),
            topics=[
                models.TopicTag(
                    topic_id=tid,
                    name=names[tid],
                    confidence=_round(weight[tid] / total) if total else None,
                    source="search",
                )
                for tid in ranked
            ],
            supporting_slides=refs_of(support, index)[:20],
            note=(
                "Approximate: ranked from the slides that best match the text. For past-paper "
                "questions pass question_id to get the real mapping."
                if ranked
                else "No topic matched. Check that the course has slides and topics."
            ),
        )

    @tool("Past-paper trends")
    async def past_paper_trends(
        course_id: CourseId,
        top: Annotated[int, Field(ge=1, le=50, description="How many topics to return")] = 10,
        include_backtest: Annotated[
            bool, Field(description="Also report how well the prediction would have worked")
        ] = True,
        backtest_k: Annotated[
            int, Field(ge=1, le=20, description="Topics predicted per paper")
        ] = 3,
    ) -> models.Trends:
        """Which topics past papers examine most, which are rising or falling, and which are
        likely in the next paper (recency-weighted). The backtest holds out each paper in turn
        and scores the prediction against it, next to a most-frequent-topics baseline."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        t = await lemma.get(f"/courses/{course_id}/trends")
        if not t["topics"] or not t["n_papers"]:
            skipped = "; ".join(
                f"{s['filename']} ({s['reason']})" for s in t.get("papers_skipped", [])
            )
            return models.Trends(
                papers_used=0,
                sittings=0,
                unmapped_marks_share=0.0,
                topics=[],
                message=(
                    "No usable past papers yet. Upload past papers (kind past_paper) and wait "
                    "until they are ready." + (f" Skipped: {skipped}." if skipped else "")
                ),
            )
        backtest = None
        if include_backtest:
            b = await lemma.get(
                f"/courses/{course_id}/trends/backtest", k=backtest_k, mode="rolling"
            )
            if b["folds"]:
                backtest = models.BacktestSummary(
                    mode=b["mode"],
                    k=b["k"],
                    folds=len(b["folds"]),
                    mean_precision=_round(b["mean_precision"]),
                    mean_recall=_round(b["mean_recall"]),
                    baseline_mean_precision=_round(b["baseline_mean_precision"]),
                    random_mean_precision=_round(b["random_mean_precision"]),
                )
        topics = sorted(t["topics"], key=lambda x: x["rank"])[:top]
        return models.Trends(
            papers_used=t["n_papers"],
            sittings=t["n_sittings"],
            unmapped_marks_share=_round(t["unmapped_marks_share"]),
            topics=[
                models.TrendTopic(
                    rank=x["rank"],
                    topic=x["name"],
                    direction=x["direction"],
                    papers_with_topic=x["papers_with_topic"],
                    frequency=_round(x["frequency"]),
                    marks_share=_round(x["marks_share"]),
                    predict_score=_round(x["predict_score"]),
                    last_seen=(
                        f"{x['last_seen'][0]} (sitting {x['last_seen'][1]})"
                        if x.get("last_seen")
                        else None
                    ),
                    sittings_since_seen=x.get("sittings_since_seen"),
                )
                for x in topics
            ],
            backtest=backtest,
        )

    # -- quizzes ------------------------------------------------------------------------

    def quiz_out(q: dict[str, Any], *, waited: bool = False) -> models.QuizOut:
        message = None
        if q["status"] == "failed":
            message = f"Quiz build failed: {q.get('error')}"
        elif q["status"] == "building":
            message = (
                "Still building"
                + (f" after waiting {config.job_timeout:.0f}s" if waited else "")
                + ". Call get_quiz with this quiz_id to check again."
            )
        return models.QuizOut(
            quiz_id=q["id"],
            status=q["status"],
            mode=q["mode"],
            size=q["size"],
            error=q.get("error"),
            notes=q.get("notes", []),
            items=[
                models.QuizItemOut(
                    item_id=i["id"],
                    position=i["position"],
                    source=i["source"],
                    prompt=i["prompt"],
                    marks=i.get("marks"),
                    answer_kind=i["answer_kind"],
                    attempts=len(i["attempts"]),
                    best_credit=_round(i.get("best_credit")),
                    reference_answer=i.get("reference_answer"),
                )
                for i in q["items"]
            ],
            message=message,
        )

    @tool("Build a quiz", read_only=False, idempotent=False)
    async def build_quiz(
        course_id: CourseId,
        topic_ids: Annotated[
            list[str] | None, Field(description="Topic ids to practise; omit for the whole course")
        ] = None,
        size: Annotated[int, Field(ge=1, le=30, description="Number of questions")] = 10,
        mode: Annotated[
            Literal["past_paper", "generated", "mixed"],
            Field(description="Real past-paper questions, generated ones, or both"),
        ] = "mixed",
        wait: Annotated[bool, Field(description="Wait until the quiz is ready")] = True,
        *,
        ctx: Context,
    ) -> models.QuizOut:
        """Build a practice quiz in past-paper style. Present each item's prompt to the student,
        then grade their reply with submit_answer. Reference answers stay hidden until the
        student has answered that item."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        body: dict[str, Any] = {"size": size, "mode": mode}
        if topic_ids:
            body["topic_ids"] = [
                require_uuid(t, "topic_ids[]", hint="Use list_topics.") for t in topic_ids
            ]
        quiz = await lemma.post(f"/courses/{course_id}/quizzes", body)
        if wait:
            report = progress_of(ctx)
            elapsed = 0.0
            while quiz["status"] == "building" and elapsed < config.job_timeout:
                await report(0.0, f"Building quiz ({elapsed:.0f}s)")
                await anyio.sleep(config.poll_interval)
                elapsed += max(config.poll_interval, 0.001)
                quiz = await lemma.get(f"/quizzes/{quiz['id']}")
        return quiz_out(quiz, waited=wait)

    @tool("Read a quiz")
    async def get_quiz(
        quiz_id: Annotated[str, Field(description="Quiz id (UUID) from build_quiz")],
    ) -> models.QuizOut:
        """A quiz's current state: its items, which have been answered, and their best credit."""
        quiz_id = require_uuid(quiz_id, "quiz_id", hint="Use build_quiz.")
        return quiz_out(await lemma.get(f"/quizzes/{quiz_id}"))

    @tool("Submit a quiz answer", read_only=False, idempotent=False)
    async def submit_answer(
        quiz_id: Annotated[str, Field(description="Quiz id (UUID) from build_quiz")],
        item_id: Annotated[str, Field(description="Item id (UUID) from the quiz's items")],
        answer: Annotated[str, Field(max_length=10000, description="The student's answer")],
    ) -> models.AttemptResult:
        """Grade the student's answer to one quiz item. Numbers are checked by re-computation,
        free text by rubric with partial credit. Updates the student's topic mastery and, for
        a wrong answer, adds a review card to their mistake bank."""
        quiz_id = require_uuid(quiz_id, "quiz_id", hint="Use build_quiz.")
        item_id = require_uuid(item_id, "item_id", hint="Use get_quiz for the item ids.")
        res = await lemma.post(f"/quizzes/{quiz_id}/items/{item_id}/attempts", {"answer": answer})
        a = res["attempt"]
        return models.AttemptResult(
            credit=_round(a["credit"]),
            correct=a["correct"],
            method=a["method"],
            feedback=a["feedback"],
            reference_answer=res["reference_answer"],
            final_answer=res.get("final_answer"),
            knowledge=[
                models.KnowledgeOut(
                    topic=k["name"],
                    p_known_before=_round(k["p_known_before"]),
                    p_known_after=_round(k["p_known_after"]),
                )
                for k in res["knowledge"]
            ],
            mistake_card_created=res["mistake_card_created"],
        )

    # -- study plan and triage ----------------------------------------------------------

    def exam_out(e: dict[str, Any]) -> models.ExamSettings:
        return models.ExamSettings(
            exam_date=e.get("exam_date"),
            hours_per_day=e["hours_per_day"],
            timezone=e["timezone"],
            days_left=e.get("days_left"),
            saved=e["saved"],
        )

    @tool("Set the exam date", read_only=False, idempotent=True)
    async def set_exam_settings(
        course_id: CourseId,
        exam_date: Annotated[str, Field(description="Exam date as YYYY-MM-DD")],
        hours_per_day: Annotated[float, Field(ge=0, le=24, description="Study hours a day")] = 2.0,
        timezone: Annotated[str, Field(description="IANA timezone, e.g. 'Asia/Dhaka'")] = "UTC",
    ) -> models.ExamSettings:
        """Save the exam date and daily study time; get_study_plan and triage use them."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", exam_date.strip()):
            raise LemmaError(f"exam_date must look like 2026-12-15, got {exam_date!r}.")
        e = await lemma.put(
            f"/courses/{course_id}/exam",
            {
                "exam_date": exam_date.strip(),
                "hours_per_day": hours_per_day,
                "timezone": timezone.strip() or "UTC",
            },
        )
        return exam_out(e)

    @tool("Get the study plan")
    async def get_study_plan(
        course_id: CourseId,
        days: Annotated[
            int, Field(ge=1, le=60, description="How many days of the plan to return")
        ] = 7,
    ) -> models.StudyPlan:
        """The day-by-day plan up to the exam: high-mark weak topics first, a reason on every
        block, spaced-repetition reviews included. Needs an exam date (set_exam_settings)."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        p = await lemma.get(f"/courses/{course_id}/plan")
        exam = exam_out(p["exam"])
        plan = p.get("plan")
        if plan is None:
            return models.StudyPlan(
                exam=exam,
                papers_used=p["papers_used"],
                notes=p.get("notes", []),
                message=(
                    "No plan: set an exam date with set_exam_settings."
                    if exam.exam_date is None
                    else "No plan: the exam date has passed. Set a new one with set_exam_settings."
                ),
            )
        names = {i["topic_id"]: i["name"] for i in p["inputs"]}
        return models.StudyPlan(
            exam=exam,
            papers_used=p["papers_used"],
            expected_score_before=_round(plan["expected_score_before"]),
            expected_score_after=_round(plan["expected_score_after"]),
            total_days=len(plan["days"]),
            days=[
                models.PlanDayOut(
                    date=d["date"],
                    capacity_minutes=d["capacity_minutes"],
                    planned_minutes=d["planned_minutes"],
                    is_light_day=d["is_light_day"],
                    blocks=[
                        models.PlanBlockOut(
                            kind=b["kind"],
                            topic=b.get("topic_name") or names.get(b.get("topic_id") or ""),
                            minutes=b["minutes"],
                            reason=b["reason"],
                            expected_gain=_round(b["expected_gain"]),
                            review_cards=b["review_cards"],
                        )
                        for b in d["blocks"]
                    ],
                )
                for d in plan["days"][:days]
            ],
            notes=list(dict.fromkeys(p.get("notes", []) + plan.get("notes", []))),
        )

    @tool("Triage: what to study first")
    async def triage(
        course_id: CourseId,
        hours: Annotated[
            float | None, Field(ge=0, le=1000, description="Study hours left in total")
        ] = None,
        days: Annotated[int | None, Field(ge=0, le=365, description="Days left")] = None,
        by: Annotated[
            Literal["topic", "slide"], Field(description="Rank topics, or individual slides")
        ] = "topic",
        limit: Annotated[int, Field(ge=1, le=200, description="Entries to return")] = 20,
    ) -> models.Triage:
        """'The exam is in 3 days and I have 10 hours': everything ranked by expected marks per
        hour, with a cut-off rank after which the time is better spent elsewhere. Without
        hours, the budget up to the saved exam date is used."""
        course_id = require_uuid(course_id, "course_id", hint="Use list_courses.")
        t = await lemma.get(f"/courses/{course_id}/triage", hours=hours, days=days, by=by)
        return models.Triage(
            hours=_round(t["hours"]),
            days=t.get("days"),
            by=t["by"],
            budget_minutes=t["budget_minutes"],
            used_minutes=t["used_minutes"],
            cutoff_rank=t["cutoff_rank"],
            expected_gain=_round(t["expected_gain"]),
            gain_below_cutoff=_round(t["gain_below_cutoff"]),
            entries=[
                models.TriageEntryOut(
                    rank=e["rank"],
                    label=e["label"],
                    minutes_allocated=e["minutes_allocated"],
                    minutes_needed=e["minutes_needed"],
                    marks_per_hour=_round(e["marks_per_hour"]),
                    expected_gain=_round(e["expected_gain"]),
                    mastery=_round(e["mastery"]),
                    exam_weight=_round(e["exam_weight"]),
                    above_cutoff=e["above_cutoff"],
                    reason=e["reason"],
                )
                for e in t["entries"][:limit]
            ],
            notes=t.get("notes", []),
        )

    # -- the AI note checker ------------------------------------------------------------

    async def load_feedback(
        document_id: str,
        *,
        page: int | None = None,
        status: str | None = None,
        include_dismissed: bool = False,
    ) -> models.NoteFeedbackList:
        doc = await lemma.get(f"/documents/{document_id}")
        everything = await lemma.get(
            f"/documents/{document_id}/note-feedback",
            include_dismissed="true" if include_dismissed else None,
        )
        index = await lemma.slide_index(doc["course_id"])
        rows = [
            r
            for r in everything
            if (page is None or r["page"] == page)
            and (status is None or r["status"] == status)
            and (include_dismissed or not r["dismissed"])
        ]
        findings = [
            models.Finding(
                id=r["id"],
                page=r["page"],
                side=r["side"],
                status=r["status"],
                severity=r["severity"],
                quote=r["quote"],
                message=r["message"],
                suggestion=r["suggestion"],
                cites=cites_of([str(s) for s in r.get("slide_ids", [])], index),
                confidence=_round(r["confidence"]),
                stale=r["stale"],
                dismissed=r["dismissed"],
            )
            for r in rows
        ]
        message = None
        if not findings:
            message = (
                "No feedback to show. Run check_my_notes first, or loosen the filters."
                if not everything
                else "Nothing matches these filters."
            )
        elif any(f.stale for f in findings):
            message = "Some findings are stale: the note was edited after it was checked."
        return models.NoteFeedbackList(
            document_id=document_id, total=len(findings), findings=findings, message=message
        )

    @tool("Check my margin notes", read_only=False, idempotent=True)
    async def check_my_notes(
        document_id: DocumentId,
        pages: Annotated[
            list[int] | None, Field(description="Only these page numbers; omit to check all")
        ] = None,
        sides: Annotated[
            list[Literal["left", "right"]] | None, Field(description="Only these margin pads")
        ] = None,
        wait: Annotated[
            bool, Field(description="Wait for the check and return the feedback")
        ] = True,
        *,
        ctx: Context,
    ) -> models.NoteCheckResult:
        """Have Lemma check the student's own margin notes on a document against the slides.

        This only reads the notes: it never edits them. Findings quote the note, say what is
        wrong and cite the slide that shows it. Notes written in ink are read by handwriting
        OCR, so quote text there may be less exact.
        """
        document_id = require_uuid(document_id, "document_id", hint="Use list_documents.")
        body: dict[str, Any] = {}
        if pages:
            body["pages"] = pages
        if sides:
            body["sides"] = sides
        job = await lemma.post(f"/documents/{document_id}/note-check", body)
        state = await run_job(job, "Note check", ctx, wait=wait)
        feedback = await load_feedback(document_id) if state.status == "done" else None
        return models.NoteCheckResult(job=state, feedback=feedback)

    @tool("Read note feedback")
    async def get_note_feedback(
        document_id: DocumentId,
        page: Annotated[int | None, Field(ge=1, description="Only this page")] = None,
        status: Annotated[
            Literal["ok", "issue", "uncertain"] | None,
            Field(description="Only findings with this status"),
        ] = None,
        include_dismissed: Annotated[bool, Field(description="Include dismissed findings")] = False,
    ) -> models.NoteFeedbackList:
        """The note checker's findings for a document: the quoted note, what is wrong, a
        suggestion and the slides that support it. 'stale' means the note changed since."""
        document_id = require_uuid(document_id, "document_id", hint="Use list_documents.")
        return await load_feedback(
            document_id, page=page, status=status, include_dismissed=include_dismissed
        )

    # -- resources ----------------------------------------------------------------------

    @mcp.resource("lemma://courses", mime_type="text/markdown", title="Courses")
    async def courses_resource() -> str:
        """The student's courses."""
        try:
            rows = await lemma.get("/courses")
        except LemmaError as exc:
            raise ResourceError(str(exc)) from None
        if not rows:
            return "No courses yet. Create one with the create_course tool."
        return "\n".join(f"- {r['title']} (id: {r['id']})" for r in rows)

    @mcp.resource(
        "lemma://courses/{course_id}/topics", mime_type="text/markdown", title="Course topics"
    )
    async def topics_resource(course_id: str) -> str:
        """A course's topic list with the slides that teach each topic."""
        try:
            topics = await load_topics(require_uuid(course_id, "course_id"))
        except LemmaError as exc:
            raise ResourceError(str(exc)) from None
        if not topics.topics:
            return topics.message or "No topics."
        lines = ["# Topics", ""]
        for i, t in enumerate(topics.topics, start=1):
            lines.append(f"{i}. **{t.name}** ({t.slide_count} slides): {t.description}")
            if t.slides:
                lines.append(f"   Slides: {', '.join(t.slides)}")
        return "\n".join(lines)

    @mcp.resource(
        "lemma://courses/{course_id}/study-notes",
        mime_type="text/markdown",
        title="Study notes",
    )
    async def study_notes_resource(course_id: str) -> str:
        """The generated study notes, every point followed by its slide citations."""
        try:
            notes = await load_notes(require_uuid(course_id, "course_id"), max_sections=200)
        except LemmaError as exc:
            raise ResourceError(str(exc)) from None
        if not notes.generated:
            return notes.message or "No study notes yet."
        cov = notes.coverage
        lines = [
            "# Study notes",
            "",
            f"Coverage: {cov.cited_slides} of {cov.slides_with_text} slides cited "
            f"({cov.percent_cited:g}%)" + ("; complete." if cov.complete else "."),
            "",
        ]
        for s in notes.sections:
            lines += [f"## {s.heading}", ""]
            for p in s.points:
                refs = ", ".join(f"[{c.ref}]({c.url})" for c in p.cites)
                lines.append(f"- {p.text} ({refs})")
            if s.skipped:
                lines.append("")
                lines += [f"- Skipped: {x}" for x in s.skipped]
            lines.append("")
        if cov.missing:
            lines += ["## Not covered", ""] + [f"- {m}" for m in cov.missing]
        return "\n".join(lines).rstrip() + "\n"

    return mcp
