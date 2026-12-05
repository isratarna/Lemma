"""Past papers: metadata, questions, topic mapping, labels + eval, reference answers,
trends + backtest, and the slide checker's errata."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    HTTPException,
    Query,
    Response,
    status,
)
from sqlalchemy import func, select

from app import schemas
from app.db import DbSession
from app.deps import (
    CurrentUser,
    ServicesDep,
    check_course_access,
    get_owned_course,
    get_owned_document,
    not_found,
)
from app.jobs.queue import dispatch
from app.models import (
    Course,
    Document,
    Paper,
    Question,
    QuestionTopic,
    ReferenceAnswer,
    Slide,
    SlideCheck,
    SlideIssueRow,
    Topic,
)
from app.papers import answers as paper_answers
from app.papers import labels, meta, store
from app.papers import trends as paper_trends
from app.papers.errata import errata_markdown
from app.papers.jobs import (
    enqueue_answers,
    enqueue_mapping,
    enqueue_segment,
    enqueue_slide_check,
)
from app.papers.mapping import set_manual
from app.papers.segment import ensure_paper
from app.papers.verifying import verify_final
from app.rate_limit import limit_ai_requests

router = APIRouter(tags=["past papers"])


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _past_paper(db: DbSession, user: CurrentUser, document_id: uuid.UUID) -> Document:
    document = get_owned_document(db, user, document_id)
    if document.kind != "past_paper":
        raise not_found("Past paper")
    return document


def _job(job: Any) -> schemas.Job:
    return schemas.Job.model_validate(job)


# -- serialisers ---------------------------------------------------------------------------


def _topic_rows(
    rows: list[QuestionTopic], names: dict[uuid.UUID, str]
) -> list[schemas.QuestionTopic]:
    return [
        schemas.QuestionTopic(
            topic_id=r.topic_id,
            name=names.get(r.topic_id, ""),
            source=r.source,  # type: ignore[arg-type]
            confidence=r.confidence,
            slide_ids=[uuid.UUID(s) for s in r.slide_ids],
        )
        for r in rows
        if r.topic_id in names
    ]


def _answer(row: ReferenceAnswer | None) -> schemas.ReferenceAnswer | None:
    if row is None:
        return None
    detail = row.verification if isinstance(row.verification, dict) else {}
    return schemas.ReferenceAnswer(
        answer=row.answer,
        final_answer=row.final_answer,
        slide_ids=[uuid.UUID(s) for s in row.slide_ids],
        verifier_enabled=row.verifier_enabled,
        verdict=row.verdict,  # type: ignore[arg-type]
        verifier_reason=row.verifier_reason,
        computed=row.computed,
        corrected_answer=row.corrected_answer,
        grading_answer=row.corrected_answer or row.final_answer,
        program=detail.get("program"),
        output=detail.get("output"),
        method=detail.get("method"),
        attempts=detail.get("attempts"),
        model=row.model,
        created_at=row.created_at,
    )


def _questions_out(
    db: DbSession, course_id: uuid.UUID, qs: list[Question], *, all_qs: list[Question]
) -> list[schemas.Question]:
    names = {t.id: t.name for t in store.course_topics(db, course_id)}
    parents = {q.parent_id for q in all_qs if q.parent_id is not None}
    ids = [q.id for q in qs]
    sources = store.topics_by_source(db, ids)
    answers = {
        a.question_id: a
        for a in (
            db.scalars(select(ReferenceAnswer).where(ReferenceAnswer.question_id.in_(ids)))
            if ids
            else []
        )
    }
    out = []
    for q in qs:
        by_source = sources.get(q.id, {})
        manual = _topic_rows(by_source.get("manual", []), names)
        auto = _topic_rows(by_source.get("auto", []), names)
        effective = manual or auto
        out.append(
            schemas.Question(
                id=q.id,
                document_id=q.document_id,
                course_id=q.course_id,
                parent_id=q.parent_id,
                label=q.label,
                order=q.order,
                text=q.text,
                marks=q.marks,
                page=q.page,
                has_figure=q.has_figure,
                is_leaf=q.id not in parents,
                topics=effective,
                topic_source=("manual" if manual else "auto") if effective else None,
                auto_topics=auto,
                answer=_answer(answers.get(q.id)),
            )
        )
    return out


def _question_detail(db: DbSession, q: Question) -> schemas.QuestionDetail:
    all_qs = store.questions_of(db, document_id=q.document_id)
    [base] = _questions_out(db, q.course_id, [q], all_qs=all_qs)
    answer = db.scalar(select(ReferenceAnswer).where(ReferenceAnswer.question_id == q.id))
    return schemas.QuestionDetail(
        **base.model_dump(),
        full_text=store.full_text(q, {x.id: x for x in all_qs}),
        verification=answer.verification if answer else None,
    )


def _paper_out(db: DbSession, document: Document, paper: Paper | None) -> schemas.Paper:
    count = db.scalar(select(func.count(Question.id)).where(Question.document_id == document.id))
    guessed = meta.from_filename(document.filename)
    return schemas.Paper(
        document_id=document.id,
        course_id=document.course_id,
        filename=document.filename,
        title=paper.title if paper else None,
        year=paper.year if paper else guessed.year,
        term=paper.term if paper else guessed.term,
        exam_type=(paper.exam_type if paper else guessed.exam_type),  # type: ignore[arg-type]
        edited=paper.edited if paper else False,
        segmenter=paper.segmenter if paper else None,  # type: ignore[arg-type]
        segmented_at=paper.segmented_at if paper else None,
        question_count=int(count or 0),
    )


def _owned_question(db: DbSession, user: CurrentUser, question_id: uuid.UUID) -> Question:
    row = db.execute(
        select(Question, Course)
        .join(Course, Question.course_id == Course.id)
        .where(Question.id == question_id)
    ).first()
    if row is None:
        raise not_found("Question")
    question, course = row
    check_course_access(user, course, what="Question")
    return question


# -- papers --------------------------------------------------------------------------------


@router.get("/courses/{course_id}/papers")
def list_papers(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[schemas.Paper]:
    course = get_owned_course(db, user, course_id)
    rows = db.execute(
        select(Document, Paper)
        .outerjoin(Paper, Paper.document_id == Document.id)
        .where(Document.course_id == course.id, Document.kind == "past_paper")
        .order_by(Document.created_at, Document.id)
    ).all()
    return [_paper_out(db, d, p) for d, p in rows]


@router.get("/documents/{document_id}/paper")
def get_paper(document_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Paper:
    """Year / term / exam type. Before segmentation the values are guessed from the filename."""
    document = _past_paper(db, user, document_id)
    paper = db.scalar(select(Paper).where(Paper.document_id == document.id))
    return _paper_out(db, document, paper)


@router.patch("/documents/{document_id}/paper")
def update_paper(
    document_id: uuid.UUID, body: schemas.PaperUpdate, db: DbSession, user: CurrentUser
) -> schemas.Paper:
    """Correct the metadata. Re-segmenting never overwrites an edited paper."""
    document = _past_paper(db, user, document_id)
    paper = ensure_paper(db, document)
    for field in body.model_fields_set:
        value = getattr(body, field)
        if isinstance(value, str) and not value:
            value = None
        setattr(paper, field, value)
    paper.edited = True
    db.commit()
    return _paper_out(db, document, paper)


@router.post(
    "/documents/{document_id}/segment",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def segment(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Job:
    """Re-split the paper into questions (then re-map them). Runs after ingestion anyway."""
    document = _past_paper(db, user, document_id)
    job = enqueue_segment(db, services, document.course_id, document.id, user_id=user.id)
    dispatch(services, job.id, background)
    return _job(job)


# -- questions -----------------------------------------------------------------------------


@router.get("/documents/{document_id}/questions")
def document_questions(
    document_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> list[schemas.Question]:
    document = _past_paper(db, user, document_id)
    qs = store.questions_of(db, document_id=document.id)
    return _questions_out(db, document.course_id, qs, all_qs=qs)


@router.get("/courses/{course_id}/questions")
def course_questions(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    topic_id: uuid.UUID | None = None,
    leaves_only: bool = False,
) -> list[schemas.Question]:
    """Every question of the course's papers (paper order). ``topic_id`` keeps questions whose
    effective mapping includes that topic (leaf questions only)."""
    course = get_owned_course(db, user, course_id)
    all_qs = store.questions_of(db, course_id=course.id)
    qs = store.leaves(all_qs) if leaves_only or topic_id is not None else all_qs
    out = _questions_out(db, course.id, qs, all_qs=all_qs)
    if topic_id is not None:
        out = [q for q in out if any(t.topic_id == topic_id for t in q.topics)]
    return out


@router.get("/questions/{question_id}")
def get_question(
    question_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> schemas.QuestionDetail:
    return _question_detail(db, _owned_question(db, user, question_id))


@router.put("/questions/{question_id}/topics")
def set_question_topics(
    question_id: uuid.UUID,
    body: schemas.QuestionTopicsUpdate,
    db: DbSession,
    user: CurrentUser,
) -> schemas.QuestionDetail:
    """Set the manual (gold) topics; ``[]`` clears them so the mapper's topics apply."""
    question = _owned_question(db, user, question_id)
    valid = set(
        db.scalars(
            select(Topic.id).where(
                Topic.course_id == question.course_id, Topic.id.in_(body.topic_ids)
            )
        )
    )
    unknown = [str(t) for t in body.topic_ids if t not in valid]
    if unknown:
        raise _unprocessable(f"Unknown topic(s) for this course: {', '.join(unknown)}")
    set_manual(db, question, body.topic_ids)
    db.commit()
    return _question_detail(db, question)


@router.post(
    "/courses/{course_id}/questions/map",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def map_course_questions(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
    body: Annotated[schemas.MapRequest | None, Body()] = None,
) -> schemas.Job:
    """Re-run the automatic topic mapping (manual labels are kept)."""
    course = get_owned_course(db, user, course_id)
    document_id = body.document_id if body else None
    if document_id is not None:
        doc = db.get(Document, document_id)
        if doc is None or doc.course_id != course.id or doc.kind != "past_paper":
            raise not_found("Past paper")
    job = enqueue_mapping(db, services, course.id, document_id, user_id=user.id)
    dispatch(services, job.id, background)
    return _job(job)


# -- labels and the mapping eval ---------------------------------------------------------


@router.get("/courses/{course_id}/labels")
def export_labels(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> dict[str, Any]:
    """Hand labels as JSON (edit ``topic_ids`` or ``topics`` per question, then import)."""
    course = get_owned_course(db, user, course_id)
    return labels.export_labels(db, course.id)


@router.post("/courses/{course_id}/labels")
def import_labels(
    course_id: uuid.UUID,
    data: Annotated[dict[str, Any], Body()],
    db: DbSession,
    user: CurrentUser,
) -> schemas.LabelImportResult:
    """Apply a labels file (the export format) as manual topics."""
    course = get_owned_course(db, user, course_id)
    if not isinstance(data.get("questions"), list):
        raise _unprocessable("Expected a labels file with a 'questions' list.")
    result = labels.import_labels(db, course.id, data)
    db.commit()
    return schemas.LabelImportResult(**result)


@router.get("/courses/{course_id}/mapping-eval")
def mapping_eval(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    min_confidence: Annotated[float, Query(ge=0, le=1)] = 0.0,
) -> schemas.MappingEval:
    """Accuracy and micro/macro F1 of the auto mapping against the manual labels."""
    course = get_owned_course(db, user, course_id)
    result, names = labels.course_mapping_eval(db, course.id, min_confidence=min_confidence)
    data = result.to_dict()
    per_topic = [
        schemas.TopicScore(**s, name=names.get(uuid.UUID(s["topic_id"]), ""))
        for s in data.pop("per_topic")
    ]
    return schemas.MappingEval(
        course_id=course.id, min_confidence=min_confidence, per_topic=per_topic, **data
    )


# -- reference answers ---------------------------------------------------------------------


@router.post(
    "/courses/{course_id}/answers",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def generate_answers(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
    body: Annotated[schemas.AnswersRequest | None, Body()] = None,
) -> schemas.Job:
    """(Re)generate reference answers, checked by the verifier when VERIFIER_ENABLED."""
    course = get_owned_course(db, user, course_id)
    body = body or schemas.AnswersRequest()
    if body.document_id is not None:
        doc = db.get(Document, body.document_id)
        if doc is None or doc.course_id != course.id or doc.kind != "past_paper":
            raise not_found("Past paper")
    question_ids = body.question_ids
    if question_ids is not None:
        found = set(
            db.scalars(
                select(Question.id).where(
                    Question.course_id == course.id, Question.id.in_(question_ids)
                )
            )
        )
        missing = [str(q) for q in question_ids if q not in found]
        if missing:
            raise _unprocessable(f"Unknown question(s) for this course: {', '.join(missing)}")
    job = enqueue_answers(
        db,
        services,
        course.id,
        body.document_id,
        user_id=user.id,
        question_ids=question_ids,
        force=body.force,
    )
    dispatch(services, job.id, background)
    return _job(job)


@router.post(
    "/questions/{question_id}/answer",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def regenerate_answer(
    question_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Job:
    """Re-generate this question's reference answer (replacing the old one)."""
    question = _owned_question(db, user, question_id)
    job = enqueue_answers(
        db,
        services,
        question.course_id,
        None,
        user_id=user.id,
        question_ids=[question.id],
        force=True,
    )
    dispatch(services, job.id, background)
    return _job(job)


# -- trends --------------------------------------------------------------------------------


@router.get("/courses/{course_id}/trends")
def trends(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    half_life: Annotated[float, Query(gt=0, le=50)] = 3.0,
) -> schemas.Trends:
    """Which topics past papers examine, how many marks they carry, and what is likely next."""
    course = get_owned_course(db, user, course_id)
    data = paper_trends.load(db, course.id)
    report = paper_trends.report(data, half_life=half_life)
    weights, _ = paper_trends.exam_weights(db, course.id)
    names = data.topic_names
    return schemas.Trends(
        course_id=course.id,
        n_papers=report.n_papers,
        n_sittings=report.n_sittings,
        total_marks=report.total_marks,
        unmapped_marks_share=report.unmapped_marks_share,
        half_life_sittings=report.half_life_sittings,
        papers=[
            schemas.TrendPaper(
                document_id=p.document_id,
                filename=p.filename,
                year=p.year or 0,
                term=p.term,
                exam_type=p.exam_type,  # type: ignore[arg-type]
                sitting=p.sitting,
                questions=p.questions,
                total_marks=p.total_marks,
                marks_by_topic={uuid.UUID(k): v for k, v in p.marks_by_topic.items()},
            )
            for p in data.papers
        ],
        papers_skipped=[schemas.SkippedPaper(**s) for s in data.skipped],
        topics=[
            schemas.TopicTrend(
                topic_id=uuid.UUID(t.topic_id),
                name=names.get(t.topic_id, ""),
                rank=t.rank,
                papers_with_topic=t.papers_with_topic,
                frequency=t.frequency,
                total_marks=t.total_marks,
                marks_share=t.marks_share,
                trend_score=t.trend_score,
                trend_slope=t.trend_slope,
                direction=t.direction.value,
                last_seen=t.last_seen,
                sittings_since_seen=t.sittings_since_seen,
                predict_score=t.predict_score,
            )
            for t in report.topics
            if t.topic_id in names
        ],
        exam_weights={uuid.UUID(k): v for k, v in weights.items()},
    )


@router.get("/courses/{course_id}/trends/backtest")
def backtest(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    k: Annotated[int, Query(ge=1, le=20)] = 3,
    mode: Literal["rolling", "leave_one_out"] = "rolling",
) -> schemas.Backtest:
    """Hold out each paper and score the top-k predicted topics against it (``rolling``
    trains only on earlier sittings: the honest "predict the next exam" number)."""
    course = get_owned_course(db, user, course_id)
    data = paper_trends.load(db, course.id)
    result = paper_trends.backtest(data, k=k, mode=mode)
    papers = {str(p.document_id): p for p in data.papers}
    folds = []
    for f in result.folds:
        paper = papers[f.held_out_paper_id]
        folds.append(
            schemas.BacktestFold(
                held_out_document_id=paper.document_id,
                filename=paper.filename,
                year=f.sitting[0],
                sitting=f.sitting[1],
                train_papers=f.train_papers,
                predicted=[uuid.UUID(t) for t in f.predicted],
                actual=[uuid.UUID(t) for t in f.actual],
                hits=f.hits,
                precision=f.precision,
                recall=f.recall,
                baseline_predicted=[uuid.UUID(t) for t in f.baseline_predicted],
                baseline_precision=f.baseline_precision,
                baseline_recall=f.baseline_recall,
                random_precision=f.random_precision,
            )
        )
    return schemas.Backtest(
        course_id=course.id,
        k=result.k,
        mode=result.mode,
        folds=folds,
        mean_precision=result.mean_precision,
        mean_recall=result.mean_recall,
        baseline_mean_precision=result.baseline_mean_precision,
        baseline_mean_recall=result.baseline_mean_recall,
        random_mean_precision=result.random_mean_precision,
        topic_names={uuid.UUID(k): v for k, v in data.topic_names.items()},
    )


# -- slide checks and errata ---------------------------------------------------------------


def _issues(db: DbSession, where: Any, *, include_dismissed: bool) -> list[schemas.SlideIssue]:
    query = (
        select(SlideIssueRow, Slide, Document)
        .join(Slide, Slide.id == SlideIssueRow.slide_id)
        .join(Document, Document.id == SlideIssueRow.document_id)
        .where(where)
        .order_by(Document.created_at, Document.id, Slide.number, SlideIssueRow.created_at)
    )
    if not include_dismissed:
        query = query.where(SlideIssueRow.dismissed.is_(False))
    return [
        schemas.SlideIssue(
            id=issue.id,
            slide_id=slide.id,
            document_id=document.id,
            filename=document.filename,
            slide_number=slide.number,
            page=slide.page,
            slide_title=slide.title,
            claim=issue.claim,
            stated=issue.stated,
            computed=issue.computed,
            explanation=issue.explanation,
            confidence=issue.confidence,
            inputs=list(issue.inputs),
            status=issue.status,  # type: ignore[arg-type]
            dismissed=issue.dismissed,
            program=issue.program,
            output=issue.output,
            created_at=issue.created_at,
        )
        for issue, slide, document in db.execute(query)
    ]


@router.post(
    "/documents/{document_id}/check-slides",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def check_slides(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
    force: bool = False,
) -> schemas.Job:
    """Re-compute the worked numerical examples on a deck's slides (``force`` re-checks
    slides whose content has not changed since their last check)."""
    document = get_owned_document(db, user, document_id)
    if document.kind != "slides":
        raise _unprocessable("Only slide decks are checked for errors.")
    job = enqueue_slide_check(
        db, services, document.course_id, document.id, user_id=user.id, force=force
    )
    dispatch(services, job.id, background)
    return _job(job)


@router.get("/documents/{document_id}/slide-issues")
def slide_issues(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    include_dismissed: bool = False,
) -> schemas.SlideIssues:
    document = get_owned_document(db, user, document_id)
    slides = db.scalar(select(func.count(Slide.id)).where(Slide.document_id == document.id))
    checked, claims, last = db.execute(
        select(
            func.count(SlideCheck.slide_id),
            func.coalesce(func.sum(SlideCheck.claims), 0),
            func.max(SlideCheck.checked_at),
        ).where(SlideCheck.document_id == document.id)
    ).one()
    return schemas.SlideIssues(
        document_id=document.id,
        slides=int(slides or 0),
        slides_checked=int(checked or 0),
        claims_checked=int(claims or 0),
        last_checked_at=last,
        issues=_issues(
            db, SlideIssueRow.document_id == document.id, include_dismissed=include_dismissed
        ),
    )


@router.patch("/slide-issues/{issue_id}")
def update_slide_issue(
    issue_id: uuid.UUID, body: schemas.SlideIssueUpdate, db: DbSession, user: CurrentUser
) -> schemas.SlideIssue:
    """Confirm a flagged erratum, mark it as a false alarm (``dismissed``), or reopen it."""
    row = db.execute(
        select(SlideIssueRow, Course)
        .join(Course, Course.id == SlideIssueRow.course_id)
        .where(SlideIssueRow.id == issue_id)
    ).first()
    if row is None:
        raise not_found("Slide issue")
    issue, course = row
    check_course_access(user, course, what="Slide issue")
    if body.status is not None:
        issue.status = body.status
        issue.dismissed = body.status == "dismissed"
    elif body.dismissed is not None:
        issue.dismissed = body.dismissed
        issue.status = "dismissed" if body.dismissed else "open"
    db.commit()
    [out] = _issues(db, SlideIssueRow.id == issue.id, include_dismissed=True)
    return out


@router.get("/courses/{course_id}/errata", response_model=None)
def errata(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    format: Literal["json", "markdown"] = "json",
    include_dismissed: bool = False,
) -> schemas.Errata | Response:
    """Every open/confirmed slide issue of the course, for the lecturer. ``format=markdown``
    returns ``text/markdown`` ready to paste into an email."""
    course = get_owned_course(db, user, course_id)
    items = _issues(db, SlideIssueRow.course_id == course.id, include_dismissed=include_dismissed)
    checked = db.scalar(
        select(func.count(SlideCheck.slide_id))
        .join(Document, Document.id == SlideCheck.document_id)
        .where(Document.course_id == course.id)
    )
    now = datetime.now(UTC)
    if format == "markdown":
        text = errata_markdown(
            course.title, [i.model_dump() for i in items], generated=now.strftime("%d %B %Y")
        )
        return Response(content=text, media_type="text/markdown; charset=utf-8")
    return schemas.Errata(
        course_id=course.id,
        course_title=course.title,
        generated_at=now,
        slides_checked=int(checked or 0),
        items=items,
    )


# -- ad-hoc answer check ---------------------------------------------------------------------


@router.post("/courses/{course_id}/verify-answer", dependencies=[Depends(limit_ai_requests)])
def verify_answer_endpoint(
    course_id: uuid.UUID,
    body: schemas.VerifyRequest,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
) -> schemas.VerifyResult:
    """Check any question/answer pair with the verifier. Stores nothing, so demo courses
    may use it too."""
    course = get_owned_course(db, user, course_id, write=False)
    course_uuid = course.id
    context = body.context
    if context is None:  # ground it in the course, like reference answers are
        context = paper_answers.context_text(
            paper_answers.retrieve(services, course_uuid, body.question[:1500], 6)
        )
    db.close()  # no transaction is held while the verifier calls the model
    out = verify_final(
        services,
        course_id=course_uuid,
        question=body.question,
        final_answer=body.answer,
        context=context,
        independent_check=body.independent_check,
    )
    detail = out.detail or {}
    verdict = out.verdict if out.verdict in ("agrees", "disagrees") else "unverifiable"
    reason = out.reason
    if not out.enabled and reason is None:
        reason = "The verifier is switched off on this server (VERIFIER_ENABLED=false)."
    return schemas.VerifyResult(
        verdict=verdict,
        reason=reason,
        computed=out.computed,
        corrected_answer=out.corrected,
        solutions_agree=detail.get("solutions_agree"),
        duration_ms=detail.get("duration_ms"),
        program=detail.get("program"),
        output=detail.get("output"),
        method=detail.get("method"),
        attempts=detail.get("attempts"),
    )
