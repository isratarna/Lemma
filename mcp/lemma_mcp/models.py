"""Typed tool outputs. Compact on purpose: they go into the assistant's context window."""

from typing import Literal

from pydantic import BaseModel, Field


class Course(BaseModel):
    id: str
    title: str
    created_at: str


class Document(BaseModel):
    id: str
    course_id: str
    kind: Literal["slides", "past_paper"]
    filename: str
    page_count: int
    status: Literal["uploaded", "processing", "ready", "failed"]
    progress: float = Field(description="0..1 while processing")
    slide_count: int
    error: str | None = None
    message: str | None = Field(default=None, description="What to do next, when not ready")


class JobState(BaseModel):
    job_id: str
    kind: str
    status: Literal["queued", "running", "done", "failed"]
    progress: float
    error: str | None = None
    message: str


class SlideSummary(BaseModel):
    number: int
    page: int
    title: str | None
    preview: str
    url: str


class SlideList(BaseModel):
    document_id: str
    filename: str
    total: int
    offset: int
    slides: list[SlideSummary]


class SlideDetail(BaseModel):
    document_id: str
    filename: str
    number: int
    page: int
    title: str | None
    text: str
    ocr_used: bool
    url: str = Field(description="Deep link that opens the slide in the Lemma reader")
    ref: str = Field(description="Short citation, e.g. 'lecture3.pdf#12'")


class SearchHit(BaseModel):
    ref: str
    document_id: str
    number: int
    title: str | None
    score: float
    snippet: str
    url: str


class TopicOut(BaseModel):
    id: str
    name: str
    description: str
    slide_count: int
    slides: list[str] = Field(description="Slide refs like 'lecture3.pdf#12'")


class TopicList(BaseModel):
    course_id: str
    topics: list[TopicOut]
    message: str | None = None


class Citation(BaseModel):
    ref: str
    url: str


class NotePointOut(BaseModel):
    text: str
    cites: list[Citation]


class NoteSectionOut(BaseModel):
    heading: str
    points: list[NotePointOut]
    skipped: list[str] = Field(description="Slides the notes skip on purpose, with the reason")


class CoverageSummary(BaseModel):
    generated: bool
    complete: bool
    total_slides: int
    slides_with_text: int
    cited_slides: int
    percent_cited: float
    missing: list[str] = Field(description="Slides no note cites, with no excuse: silent gaps")
    skipped: list[str] = Field(description="Slides the model chose to skip, with its reason")
    no_text: list[str] = Field(description="Slides with no extractable text")
    invalid_citations_dropped: int


class StudyNotes(BaseModel):
    course_id: str
    generated: bool
    sections: list[NoteSectionOut]
    coverage: CoverageSummary
    truncated: bool = False
    message: str | None = None


class NotesJobResult(BaseModel):
    job: JobState
    coverage: CoverageSummary | None = None


class Verification(BaseModel):
    verdict: Literal["agrees", "disagrees", "unverifiable"]
    reason: str | None = None
    computed: str | None = Field(default=None, description="The value re-computed with code")
    corrected_answer: str | None = Field(
        default=None, description="Set when the verdict is 'disagrees'"
    )
    solutions_agree: bool | None = None
    duration_ms: int | None = None


class Paper(BaseModel):
    document_id: str
    filename: str
    title: str | None
    year: int | None
    term: str | None
    exam_type: str | None
    question_count: int


class TopicTag(BaseModel):
    topic_id: str
    name: str
    confidence: float | None = None
    source: str | None = None


class AnswerOut(BaseModel):
    answer: str
    final_answer: str | None
    verdict: str | None
    verified: bool = Field(description="True when the verifier checked the final answer")
    corrected_answer: str | None = None
    cites: list[str] = []


class QuestionOut(BaseModel):
    id: str
    paper: str
    label: str
    text: str
    marks: float | None
    page: int
    topics: list[TopicTag]
    topic_source: str | None
    answer: AnswerOut | None = None


class QuestionList(BaseModel):
    total: int
    returned: int
    questions: list[QuestionOut]


class TopicMapping(BaseModel):
    method: Literal["stored_mapping", "slide_search", "remapped"]
    question_id: str | None = None
    question: str | None = None
    topics: list[TopicTag]
    supporting_slides: list[str] = []
    note: str | None = None


class TrendTopic(BaseModel):
    rank: int
    topic: str
    direction: Literal["rising", "steady", "falling"]
    papers_with_topic: int
    frequency: float = Field(description="Share of papers that contain the topic, 0..1")
    marks_share: float = Field(description="Share of all marks, 0..1")
    predict_score: float = Field(description="Chance of appearing in the next paper, 0..1")
    last_seen: str | None = None
    sittings_since_seen: int | None = None


class BacktestSummary(BaseModel):
    mode: str
    k: int
    folds: int
    mean_precision: float
    mean_recall: float
    baseline_mean_precision: float
    random_mean_precision: float


class Trends(BaseModel):
    papers_used: int
    sittings: int
    unmapped_marks_share: float
    topics: list[TrendTopic]
    backtest: BacktestSummary | None = None
    message: str | None = None


class QuizItemOut(BaseModel):
    item_id: str
    position: int
    source: str
    prompt: str
    marks: float | None
    answer_kind: str
    attempts: int
    best_credit: float | None = None
    reference_answer: str | None = Field(
        default=None, description="Only revealed after the first attempt"
    )


class QuizOut(BaseModel):
    quiz_id: str
    status: Literal["building", "ready", "failed"]
    mode: str
    size: int
    error: str | None = None
    notes: list[str] = []
    items: list[QuizItemOut]
    message: str | None = None


class KnowledgeOut(BaseModel):
    topic: str
    p_known_before: float
    p_known_after: float


class AttemptResult(BaseModel):
    credit: float = Field(description="0..1 partial credit")
    correct: bool
    method: str
    feedback: str
    reference_answer: str
    final_answer: str | None
    knowledge: list[KnowledgeOut]
    mistake_card_created: bool


class ExamSettings(BaseModel):
    exam_date: str | None
    hours_per_day: float
    timezone: str
    days_left: int | None
    saved: bool


class PlanBlockOut(BaseModel):
    kind: str
    topic: str | None
    minutes: int
    reason: str
    expected_gain: float
    review_cards: int


class PlanDayOut(BaseModel):
    date: str
    capacity_minutes: int
    planned_minutes: int
    is_light_day: bool
    blocks: list[PlanBlockOut]


class StudyPlan(BaseModel):
    exam: ExamSettings
    papers_used: int
    expected_score_before: float | None = None
    expected_score_after: float | None = None
    total_days: int = 0
    days: list[PlanDayOut] = []
    notes: list[str] = []
    message: str | None = None


class TriageEntryOut(BaseModel):
    rank: int
    label: str
    minutes_allocated: int
    minutes_needed: int
    marks_per_hour: float
    expected_gain: float
    mastery: float
    exam_weight: float
    above_cutoff: bool
    reason: str


class Triage(BaseModel):
    hours: float
    days: int | None
    by: str
    budget_minutes: int
    used_minutes: int
    cutoff_rank: int = Field(description="Study ranks 1..cutoff_rank; drop the rest")
    expected_gain: float
    gain_below_cutoff: float
    entries: list[TriageEntryOut]
    notes: list[str]


class Finding(BaseModel):
    id: str
    page: int
    side: str
    status: str
    severity: str
    quote: str
    message: str
    suggestion: str
    cites: list[Citation]
    confidence: float
    stale: bool
    dismissed: bool


class NoteFeedbackList(BaseModel):
    document_id: str
    total: int
    findings: list[Finding]
    message: str | None = None


class NoteCheckResult(BaseModel):
    job: JobState
    feedback: NoteFeedbackList | None = None
