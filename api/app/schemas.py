"""Pydantic request/response models (the public API contract)."""

import math
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

DocumentKind = Literal["slides", "past_paper"]
# Kinds a stored document can have: uploads, plus PDFs the app generates (app.explain).
StoredDocumentKind = Literal["slides", "past_paper", "explanation"]
DocumentStatus = Literal["uploaded", "processing", "ready", "failed"]
JobStatus = Literal["queued", "running", "done", "failed"]
Side = Literal["left", "right"]

# Sanity caps for the autosave payload (the whole request body is also capped at ~2 MB).
MAX_NOTE_TEXT_CHARS = 100_000
MAX_STROKES = 5_000
MAX_POINTS_PER_STROKE = 10_000
MAX_STROKE_SIZE = 200.0


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CourseCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None
    ) = None


class CourseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None
    ) = None


class Course(ORMModel):
    id: uuid.UUID
    title: str
    description: str | None = None
    created_at: datetime


class Document(ORMModel):
    id: uuid.UUID
    course_id: uuid.UUID
    kind: StoredDocumentKind
    filename: str
    page_count: int
    status: DocumentStatus
    # 0..1 while processing; 1 when ready.
    progress: float
    # Last ingestion error (set while a retry is pending, and when failed).
    error: str | None
    slide_count: int
    created_at: datetime


class Stroke(BaseModel):
    """One ink stroke. Points are ``[x, y, pressure]`` with x/y normalised 0..1 to the pad.

    ``[x, y]`` (no pressure) is also accepted and stored with pressure 0.5. Coordinates and
    pressure are clamped into 0..1 so a pointer that slips just past the pad edge doesn't
    make the autosave fail.
    """

    model_config = ConfigDict(extra="forbid")

    points: Annotated[list[list[float]], Field(max_length=MAX_POINTS_PER_STROKE)]
    color: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[#\w(),.%\s/+-]+$"
        ),
    ]
    size: Annotated[float, Field(gt=0, le=MAX_STROKE_SIZE, allow_inf_nan=False)]

    @field_validator("points")
    @classmethod
    def _normalise_points(cls, points: list[list[float]]) -> list[list[float]]:
        out: list[list[float]] = []
        for i, p in enumerate(points):
            if len(p) not in (2, 3):
                raise ValueError(f"point {i} must be [x, y, pressure]")
            if not all(math.isfinite(v) for v in p):
                raise ValueError(f"point {i} contains a non-finite number")
            x, y = p[0], p[1]
            pressure = p[2] if len(p) == 3 else 0.5
            out.append([_clamp01(x), _clamp01(y), _clamp01(pressure)])
        return out


def _clamp01(v: float) -> float:
    return min(1.0, max(0.0, v))


class MarginNoteUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(max_length=MAX_NOTE_TEXT_CHARS)] = ""
    strokes: Annotated[list[Stroke], Field(max_length=MAX_STROKES)] = []


class MarginNote(ORMModel):
    document_id: uuid.UUID
    page: int
    side: Side
    text: str
    strokes: list[Stroke]
    updated_at: datetime


class Health(BaseModel):
    status: Literal["ok"]


# -- ingestion, jobs, topics, search, usage ----------------------------------------------


class Job(ORMModel):
    id: uuid.UUID
    kind: str
    status: JobStatus
    progress: float
    error: str | None
    attempts: int
    max_attempts: int
    course_id: uuid.UUID | None
    document_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class Slide(ORMModel):
    id: uuid.UUID
    document_id: uuid.UUID
    page: int
    index_on_page: int
    # [x0, y0, x1, y1] normalised 0..1 to the page, origin top-left.
    bbox: list[float]
    # Sequential across the deck, 1-based.
    number: int
    title: str | None
    text: str
    ocr_used: bool


class Topic(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    name: str
    description: str
    order: int
    slide_ids: list[uuid.UUID]
    # Subset of slide_ids the topic model left out of every topic; attached here by position.
    backfilled_slide_ids: list[uuid.UUID] = []


class SearchHit(BaseModel):
    slide: Slide
    score: float
    snippet: str


class UsageTotals(BaseModel):
    calls: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


class PurposeUsage(UsageTotals):
    purpose: str


class ModelUsage(UsageTotals):
    model: str


class JobTime(BaseModel):
    jobs: int
    seconds: float


class CourseUsage(BaseModel):
    course_id: uuid.UUID
    total: UsageTotals
    by_purpose: list[PurposeUsage]
    by_model: list[ModelUsage]
    # Wall-clock time of finished jobs for this course (ingestion + topics), by kind.
    processing: dict[str, JobTime]


# -- study notes and coverage (see app.notes) ------------------------------------------


class NotePoint(BaseModel):
    text: str
    # Never empty: a point without a citation is not stored.
    slide_ids: list[uuid.UUID]


class NoteSkip(BaseModel):
    slide_id: uuid.UUID
    reason: str


class NoteSectionOut(BaseModel):
    id: uuid.UUID
    # None for the section of slides that are in no topic.
    topic_id: uuid.UUID | None
    heading: str
    order: int
    points: list[NotePoint]
    skipped: list[NoteSkip]


class CoverageSlide(BaseModel):
    slide_id: uuid.UUID
    document_id: uuid.UUID
    number: int
    title: str | None
    reason: str | None = None


class Coverage(BaseModel):
    """Which slides the study notes cite, computed in code from the current slides.

    Every slide is in exactly one of: cited (counted in ``cited_slides``), ``skipped`` (the
    model gave a reason it has nothing to revise), ``no_text`` (nothing could be extracted)
    or ``missing`` (a silent gap). ``complete`` means notes exist and ``missing`` is empty.
    """

    course_id: uuid.UUID
    generated: bool
    complete: bool
    total_slides: int
    slides_with_text: int
    cited_slides: int
    # cited_slides / slides_with_text, 0..100.
    percent_cited: float
    skipped: list[CoverageSlide]
    no_text: list[CoverageSlide]
    missing: list[CoverageSlide]
    # Citations the model made to slides that were not in its prompt (dropped, not trusted).
    invalid_citations_dropped: int


class StudyNotes(BaseModel):
    course_id: uuid.UUID
    generated_at: datetime | None
    sections: list[NoteSectionOut]
    coverage: Coverage


# -- past papers (see app.papers) ----------------------------------------------------------

ExamType = Literal["quiz", "midterm", "final", "other"]
Verdict = Literal["agrees", "disagrees", "unverifiable"]
TopicSource = Literal["auto", "manual"]


class Paper(BaseModel):
    """Metadata of a past paper. Guessed from the filename and cover page when the paper
    is segmented; ``edited`` once the student changed it (never overwritten after that)."""

    document_id: uuid.UUID
    course_id: uuid.UUID
    filename: str
    title: str | None
    year: int | None
    term: str | None
    exam_type: ExamType | None
    edited: bool
    # "llm" | "heuristic" (the regex fallback); None before segmentation.
    segmenter: Literal["llm", "heuristic"] | None
    segmented_at: datetime | None
    question_count: int


class PaperUpdate(BaseModel):
    """PATCH body: only the fields sent are changed (null clears one)."""

    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    year: Annotated[int, Field(ge=1950, le=2100)] | None = None
    term: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] | None = None
    exam_type: ExamType | None = None


class QuestionTopic(BaseModel):
    topic_id: uuid.UUID
    name: str
    source: TopicSource
    # 0..1; 1 for manual labels.
    confidence: float
    # Slides that support the mapping.
    slide_ids: list[uuid.UUID]


class ReferenceAnswer(BaseModel):
    answer: str
    final_answer: str | None
    slide_ids: list[uuid.UUID]
    # Whether the verifier was switched on (VERIFIER_ENABLED) when this answer was written.
    verifier_enabled: bool
    # None when the verifier did not run (switched off, or no short final answer to check).
    verdict: Verdict | None
    verifier_reason: str | None
    computed: str | None
    # The re-computed value when the verifier disagreed; quizzes grade against it.
    corrected_answer: str | None
    # What quizzes grade against: corrected_answer, else final_answer.
    grading_answer: str | None
    program: str | None = None
    output: str | None = None
    method: str | None = None
    attempts: int | None = None
    model: str
    created_at: datetime


class Question(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    course_id: uuid.UUID
    parent_id: uuid.UUID | None
    # e.g. "3(b)(ii)"
    label: str
    order: int
    text: str
    marks: float | None
    page: int
    has_figure: bool
    # Leaves carry marks, topics and answers; parents only hold the shared stem.
    is_leaf: bool
    # The effective mapping: the manual topics if any, else the auto ones (best first).
    topics: list[QuestionTopic]
    topic_source: TopicSource | None
    # The mapper's own picks, kept even when a manual label overrides them.
    auto_topics: list[QuestionTopic]
    answer: ReferenceAnswer | None


class QuestionDetail(Question):
    # The question as a student reads it: the parents' stems, then its own text.
    full_text: str
    # Trimmed verifier result of the reference answer (program, attempts, usage).
    verification: dict[str, Any] | None


class QuestionTopicsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # [] clears the manual label, so the auto mapping applies again.
    topic_ids: Annotated[list[uuid.UUID], Field(max_length=10)]


class MapRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: uuid.UUID | None = None


class AnswersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Restrict to one paper, or to given questions; neither = every leaf question.
    document_id: uuid.UUID | None = None
    question_ids: Annotated[list[uuid.UUID], Field(max_length=500)] | None = None
    # Re-generate answers that already exist.
    force: bool = False


class LabelImportResult(BaseModel):
    matched: int
    updated: int
    cleared: int
    unmatched: list[dict[str, Any]]
    unknown_topics: list[str]


class TopicScore(BaseModel):
    topic_id: uuid.UUID
    name: str
    support: int
    predicted: int
    true_positives: int
    precision: float
    recall: float
    f1: float


class MappingEval(BaseModel):
    """The mapper's auto topics scored against the manual (gold) labels of the course."""

    course_id: uuid.UUID
    min_confidence: float
    n_questions: int
    n_predicted: int
    exact_match: float
    top1_accuracy: float
    jaccard: float
    micro_precision: float
    micro_recall: float
    micro_f1: float
    macro_precision: float
    macro_recall: float
    macro_f1: float
    per_topic: list[TopicScore]


class TrendPaper(BaseModel):
    document_id: uuid.UUID
    filename: str
    year: int
    term: str | None
    exam_type: ExamType | None
    # Orders sittings inside a year (term order x 10 + exam type order).
    sitting: int
    questions: int
    total_marks: float
    marks_by_topic: dict[uuid.UUID, float]


class SkippedPaper(BaseModel):
    document_id: uuid.UUID
    filename: str
    # "no questions found" | "year unknown"
    reason: str


class TopicTrend(BaseModel):
    topic_id: uuid.UUID
    name: str
    rank: int
    papers_with_topic: int
    frequency: float
    total_marks: float
    marks_share: float
    trend_score: float
    trend_slope: float
    direction: Literal["rising", "steady", "falling"]
    # (year, sitting) of the latest paper that had it.
    last_seen: tuple[int, int] | None
    sittings_since_seen: int | None
    predict_score: float


class Trends(BaseModel):
    course_id: uuid.UUID
    n_papers: int
    n_sittings: int
    total_marks: float
    unmapped_marks_share: float
    half_life_sittings: float
    papers: list[TrendPaper]
    papers_skipped: list[SkippedPaper]
    topics: list[TopicTrend]
    # The weights the plan and triage use (trend weights shrunk towards uniform).
    exam_weights: dict[uuid.UUID, float]


class BacktestFold(BaseModel):
    held_out_document_id: uuid.UUID
    filename: str
    year: int
    sitting: int
    train_papers: int
    predicted: list[uuid.UUID]
    actual: list[uuid.UUID]
    hits: int
    precision: float
    recall: float
    baseline_predicted: list[uuid.UUID]
    baseline_precision: float
    baseline_recall: float
    random_precision: float


class Backtest(BaseModel):
    course_id: uuid.UUID
    k: int
    mode: Literal["rolling", "leave_one_out"]
    folds: list[BacktestFold]
    mean_precision: float
    mean_recall: float
    baseline_mean_precision: float
    baseline_mean_recall: float
    random_mean_precision: float
    topic_names: dict[uuid.UUID, str]


class SlideIssue(BaseModel):
    id: uuid.UUID
    slide_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    slide_number: int
    page: int
    slide_title: str | None
    claim: str
    stated: str
    computed: str
    explanation: str
    confidence: float
    inputs: list[str]
    status: Literal["open", "confirmed", "dismissed"] = "open"
    dismissed: bool
    program: str | None = None
    output: str | None = None
    created_at: datetime


class SlideIssueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dismissed: bool | None = None
    status: Literal["open", "confirmed", "dismissed"] | None = None

    @model_validator(mode="after")
    def _has_update(self) -> "SlideIssueUpdate":
        if self.dismissed is None and self.status is None:
            raise ValueError("Provide dismissed or status")
        return self


class SlideIssues(BaseModel):
    document_id: uuid.UUID
    slides: int
    # Slides the checker has looked at (slides without digits are never sent).
    slides_checked: int
    claims_checked: int
    last_checked_at: datetime | None
    issues: list[SlideIssue]


class Errata(BaseModel):
    course_id: uuid.UUID
    course_title: str
    generated_at: datetime
    slides_checked: int
    items: list[SlideIssue]


# -- quizzes (see app.quiz) ----------------------------------------------------------------

QuizMode = Literal["past_paper", "generated", "mixed"]
QuizStatus = Literal["building", "ready", "failed"]


class QuizCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None or [] = the whole course.
    topic_ids: Annotated[list[uuid.UUID], Field(max_length=100)] | None = None
    size: Annotated[int, Field(ge=1, le=30)] = 10
    mode: QuizMode = "mixed"


class AttemptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Annotated[str, Field(max_length=10_000)]


class CardState(BaseModel):
    phase: Literal["learning", "review", "relearning"]
    step: int | None
    stability: float | None
    difficulty: float | None
    last_review: datetime | None
    reps: int
    lapses: int


class Card(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    topic_id: uuid.UUID | None
    front: str
    back: str
    # "quiz" | "note_checker" | "practice"
    source: str
    document_id: uuid.UUID | None
    page: int | None
    tags: list[str]
    due: datetime
    is_due: bool
    state: CardState
    # Seconds until due again after each button, for "Good: 3d" labels.
    intervals: dict[Literal["again", "hard", "good", "easy"], int]
    created_at: datetime


class KnowledgeChange(BaseModel):
    topic_id: uuid.UUID
    name: str
    p_known_before: float
    p_known_after: float
    attempts: int


class AttemptOut(BaseModel):
    id: uuid.UUID
    quiz_item_id: uuid.UUID | None
    question_id: uuid.UUID | None
    answer: str
    # 0..1 partial credit.
    credit: float
    # credit >= 0.8
    correct: bool
    method: Literal["numeric", "rubric", "empty"]
    feedback: str
    answered_at: datetime


class AttemptResult(BaseModel):
    attempt: AttemptOut
    reference_answer: str
    final_answer: str | None
    knowledge: list[KnowledgeChange]
    # Set when the answer was wrong (credit < 0.5): the new or refreshed mistake card.
    mistake_card: Card | None
    mistake_card_created: bool


class QuizItem(BaseModel):
    id: uuid.UUID
    position: int
    source: Literal["past_paper", "generated"]
    question_id: uuid.UUID | None
    prompt: str
    marks: float | None
    topic_ids: list[uuid.UUID]
    # "numeric": compared with the final answer; "text": marked by the model.
    answer_kind: Literal["numeric", "text"]
    slide_ids: list[uuid.UUID]
    attempts: list[AttemptOut]
    best_credit: float | None
    # Revealed only after the first attempt (null before).
    reference_answer: str | None
    final_answer: str | None
    verdict: Verdict | None


class Quiz(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    mode: QuizMode
    size: int
    topic_ids: list[uuid.UUID]
    status: QuizStatus
    error: str | None
    notes: list[str]
    job_id: uuid.UUID | None
    created_at: datetime
    items: list[QuizItem]


class QuizSummary(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    mode: QuizMode
    size: int
    status: QuizStatus
    created_at: datetime
    item_count: int
    answered: int
    # Mean best credit over answered items (None if none answered).
    mean_credit: float | None


# -- study: cards, exam settings, plan, triage, mastery (see app.study) --------------------


class DueCards(BaseModel):
    course_id: uuid.UUID
    now: datetime
    due_count: int
    total_cards: int
    # The next due time after now (None if nothing else is scheduled).
    next_due_at: datetime | None
    cards: list[Card]


GradeName = Literal["again", "hard", "good", "easy"]


class ReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 1..4 or "again" | "hard" | "good" | "easy".
    grade: Literal[1, 2, 3, 4] | GradeName


class ReviewLog(BaseModel):
    grade: int
    reviewed_at: datetime
    retrievability_before: float
    interval_seconds: int
    due: datetime


class ReviewResult(BaseModel):
    card: Card
    review: ReviewLog


MAX_DAY_OVERRIDES = 400
Hours = Annotated[float, Field(ge=0, le=24, allow_inf_nan=False)]


class ExamSettingsIn(BaseModel):
    """PUT body (the whole setting is replaced)."""

    model_config = ConfigDict(extra="forbid")

    exam_date: date | None = None
    hours_per_day: Hours = 2.0
    # IANA name, e.g. "Asia/Dhaka".
    timezone: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
    ] = "UTC"
    # Hours on given days (0 = a day off), replacing hours_per_day there.
    day_overrides: Annotated[dict[date, Hours], Field(max_length=MAX_DAY_OVERRIDES)] = {}

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        if not valid_timezone(value):
            raise ValueError(f"unknown timezone {value!r}; use an IANA name like 'Asia/Dhaka'")
        return value


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


class ExamSettings(BaseModel):
    course_id: uuid.UUID
    exam_date: date | None
    hours_per_day: float
    timezone: str
    day_overrides: dict[date, float]
    # Today in the student's timezone, and days from today to the exam (None without a date).
    today: date
    days_left: int | None
    # False until the student saves settings for this course.
    saved: bool
    updated_at: datetime | None


class PlanBlock(BaseModel):
    date: date
    kind: Literal["learn", "revisit", "review", "light_review"]
    # None for SRS review blocks.
    topic_id: uuid.UUID | None
    topic_name: str | None
    minutes: int
    reason: str
    mastery_before: float | None
    mastery_after: float | None
    expected_gain: float
    # Id of the topic this block mainly unlocks (it is a prerequisite of it), if any.
    unlocks: str | None
    review_cards: int


class PlanDay(BaseModel):
    date: date
    capacity_minutes: int
    planned_minutes: int
    is_light_day: bool
    blocks: list[PlanBlock]


class PlanTopicInput(BaseModel):
    topic_id: uuid.UUID
    name: str
    exam_weight: float
    mastery: float
    hours_to_learn: float
    slide_count: int


class Plan(BaseModel):
    today: date
    exam_date: date
    days: list[PlanDay]
    projected_mastery: dict[uuid.UUID, float]
    expected_score_before: float
    expected_score_after: float
    unused_minutes: int
    unscheduled_reviews: int
    topics_not_covered: list[uuid.UUID]
    notes: list[str]


class StudyPlan(BaseModel):
    course_id: uuid.UUID
    exam: ExamSettings
    # None without an exam date, or when it has passed (see notes).
    plan: Plan | None
    inputs: list[PlanTopicInput]
    # Past papers whose mapped questions set the exam weights (0: uniform weights).
    papers_used: int
    notes: list[str]


class TriageEntry(BaseModel):
    rank: int
    # Topic id, or slide id when by=slide.
    item_id: uuid.UUID
    kind: Literal["topic", "slide"]
    topic_id: uuid.UUID | None
    label: str
    exam_weight: float
    mastery: float
    minutes_needed: int
    minutes_allocated: int
    expected_gain: float
    marks_per_hour: float
    mastery_after: float
    cumulative_minutes: int
    above_cutoff: bool
    partial: bool
    reason: str


class Triage(BaseModel):
    course_id: uuid.UUID
    today: date
    hours: float
    days: int | None
    by: Literal["topic", "slide"]
    budget_minutes: int
    used_minutes: int
    # Draw the line after this rank (0: nothing fits).
    cutoff_rank: int
    expected_gain: float
    gain_below_cutoff: float
    minutes_per_day: int | None
    entries: list[TriageEntry]
    # Item ids already at the target mastery (or worth no marks).
    already_strong: list[uuid.UUID]
    papers_used: int
    notes: list[str]


class TopicMastery(BaseModel):
    topic_id: uuid.UUID
    name: str
    order: int
    # BKT P(known); p_init (0.2) for a topic never practised.
    p_known: float
    mastered: bool
    attempts: int
    mean_credit: float | None
    last_practised_at: datetime | None
    exam_weight: float
    slide_count: int
    hours_to_learn: float
    due_cards: int


class Mastery(BaseModel):
    course_id: uuid.UUID
    # Sum of exam_weight x p_known: rough expected share of the marks.
    expected_score: float
    mastered_topics: int
    papers_used: int
    topics: list[TopicMastery]


# -- AI note checker (app.notecheck) -----------------------------------------------------

FeedbackStatus = Literal["ok", "issue", "uncertain"]
FeedbackSeverity = Literal["error", "warning", "info"]


class NoteCheckRequest(BaseModel):
    """Which pads to check. ``null`` (or an empty body) means every non-empty pad."""

    model_config = ConfigDict(extra="forbid")

    pages: Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=2000)] | None = None
    sides: Annotated[list[Side], Field(max_length=2)] | None = None


class NoteCheckPreviewRequest(BaseModel):
    """Ephemeral one-page check for demo/read-only preview (writes nothing)."""

    model_config = ConfigDict(extra="forbid")

    page: Annotated[int, Field(ge=1)]
    left_text: Annotated[str, Field(max_length=MAX_NOTE_TEXT_CHARS)] = ""
    right_text: Annotated[str, Field(max_length=MAX_NOTE_TEXT_CHARS)] = ""
    left_strokes: Annotated[list[Stroke], Field(max_length=MAX_STROKES)] = []
    right_strokes: Annotated[list[Stroke], Field(max_length=MAX_STROKES)] = []


class NoteFeedback(ORMModel):
    id: uuid.UUID
    document_id: uuid.UUID
    page: int
    side: Side
    status: FeedbackStatus
    severity: FeedbackSeverity
    # Exact excerpt of the student's typed note, or "[ink]".
    quote: str
    message: str
    suggestion: str
    slide_ids: list[str]
    confidence: float
    # The note was edited after this feedback was produced.
    stale: bool
    dismissed: bool
    created_at: datetime


class NoteFeedbackUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dismissed: bool


class DocumentFeedbackCount(BaseModel):
    document_id: uuid.UUID
    issues: int
    warnings: int


class NoteFeedbackSummary(BaseModel):
    # Pads that have been checked at least once.
    checked_pads: int
    # Live (not dismissed, not stale) findings that are not "ok", by severity.
    issues: int
    warnings: int
    # Non-dismissed findings whose note changed after the check.
    stale: int
    by_document: list[DocumentFeedbackCount]


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
    ]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    context: Annotated[str, StringConstraints(max_length=20000)] | None = None
    independent_check: bool = False


class VerifyResult(BaseModel):
    verdict: Literal["agrees", "disagrees", "unverifiable"]
    reason: str | None = None
    computed: str | None = None
    corrected_answer: str | None = None
    solutions_agree: bool | None = None
    duration_ms: int | None = None
    program: str | None = None
    output: str | None = None
    method: str | None = None
    attempts: int | None = None


# -- slide explanations (app.explain) ----------------------------------------------------

ExplanationStyle = Literal["simple", "detailed", "exam", "beginner", "custom"]
ExplanationFormat = Literal["pdf", "html", "pptx"]


class ExplanationCreate(BaseModel):
    document_id: uuid.UUID
    style: ExplanationStyle = "simple"
    # The student's own wishes (tone, depth, language). Required for style "custom".
    instructions: str = Field(default="", max_length=1000)
    formats: list[ExplanationFormat] = Field(default_factory=lambda: ["pdf"], min_length=1)


class ExplanationTerm(BaseModel):
    term: str
    meaning: str


class ExplanationIssue(BaseModel):
    # "formula": a quoted formula is not on the cited slides (checked in code).
    # "review": the AI review found a statement the cited slides don't support.
    kind: Literal["formula", "review"]
    detail: str


class ExplanationSlide(BaseModel):
    topic: str
    title: str
    explanation: str
    key_terms: list[ExplanationTerm]
    formulas: list[str]
    example: str
    slide_ids: list[uuid.UUID]
    # First and last page of this slide in the explanation PDF (1-based).
    pages: list[int]
    issues: list[ExplanationIssue]


class ExplanationSummary(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    document_id: uuid.UUID
    document_filename: str
    output_document_id: uuid.UUID | None
    style: ExplanationStyle
    instructions: str
    formats: list[ExplanationFormat]
    # "queued" | "running" | "failed" while there is no output yet; "done" once there is.
    status: JobStatus
    job: Job | None
    slide_count: int
    issue_count: int
    created_at: datetime
    finished_at: datetime | None


class Explanation(ExplanationSummary):
    slides: list[ExplanationSlide]
    coverage: Coverage
