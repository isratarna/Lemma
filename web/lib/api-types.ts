/**
 * Response and request shapes for past papers, trends, errata, quizzes, study
 * (reviews, exam settings, plan, triage, mastery) and the note checker.
 * Mirrors api/app/schemas.py; re-exported from ./api.
 */
import type { Coverage, Job, JobStatus, Side } from "./api";

// -- past papers ---------------------------------------------------------------------

export type ExamType = "quiz" | "midterm" | "final" | "other";
export type Verdict = "agrees" | "disagrees" | "unverifiable";
export type TopicSource = "auto" | "manual";

export interface Paper {
  document_id: string;
  course_id: string;
  filename: string;
  title: string | null;
  year: number | null;
  term: string | null;
  exam_type: ExamType | null;
  /** True once the student corrected the metadata (never overwritten after that). */
  edited: boolean;
  segmenter: "llm" | "heuristic" | null;
  segmented_at: string | null;
  question_count: number;
}

/** PATCH body: only the fields sent change; null clears one. */
export interface PaperUpdate {
  title?: string | null;
  year?: number | null;
  term?: string | null;
  exam_type?: ExamType | null;
}

export interface QuestionTopic {
  topic_id: string;
  name: string;
  source: TopicSource;
  /** 0..1; 1 for manual labels. */
  confidence: number;
  slide_ids: string[];
}

export interface ReferenceAnswer {
  answer: string;
  final_answer: string | null;
  slide_ids: string[];
  verifier_enabled: boolean;
  /** null when the verifier did not run. */
  verdict: Verdict | null;
  verifier_reason: string | null;
  computed: string | null;
  corrected_answer: string | null;
  grading_answer: string | null;
  program?: string | null;
  output?: string | null;
  method?: string | null;
  attempts?: number | null;
  model: string;
  created_at: string;
}

export interface VerifyRequest {
  question: string;
  answer: string;
  context?: string | null;
  independent_check?: boolean;
}

export interface VerifyResult {
  verdict: Verdict;
  reason: string | null;
  computed: string | null;
  corrected_answer: string | null;
  solutions_agree: boolean | null;
  duration_ms: number | null;
  program?: string | null;
  output?: string | null;
  method?: string | null;
  attempts?: number | null;
}

export interface Question {
  id: string;
  document_id: string;
  course_id: string;
  parent_id: string | null;
  label: string;
  order: number;
  text: string;
  marks: number | null;
  page: number;
  has_figure: boolean;
  /** Leaves carry marks, topics and answers; parents only hold the shared stem. */
  is_leaf: boolean;
  topics: QuestionTopic[];
  topic_source: TopicSource | null;
  auto_topics: QuestionTopic[];
  answer: ReferenceAnswer | null;
}

export interface QuestionDetail extends Question {
  full_text: string;
  verification: Record<string, unknown> | null;
}

export interface AnswersRequest {
  document_id?: string | null;
  question_ids?: string[] | null;
  force?: boolean;
}

export interface TrendPaper {
  document_id: string;
  filename: string;
  year: number;
  term: string | null;
  exam_type: ExamType | null;
  sitting: number;
  questions: number;
  total_marks: number;
  marks_by_topic: Record<string, number>;
}

export type TrendDirection = "rising" | "steady" | "falling";

export interface TopicTrend {
  topic_id: string;
  name: string;
  rank: number;
  papers_with_topic: number;
  frequency: number;
  total_marks: number;
  /** 0..1 */
  marks_share: number;
  trend_score: number;
  trend_slope: number;
  direction: TrendDirection;
  last_seen: [number, number] | null;
  sittings_since_seen: number | null;
  predict_score: number;
}

export interface Trends {
  course_id: string;
  n_papers: number;
  n_sittings: number;
  total_marks: number;
  unmapped_marks_share: number;
  half_life_sittings: number;
  papers: TrendPaper[];
  papers_skipped: { document_id: string; filename: string; reason: string }[];
  topics: TopicTrend[];
  exam_weights: Record<string, number>;
}

export interface BacktestFold {
  held_out_document_id: string;
  filename: string;
  year: number;
  sitting: number;
  train_papers: number;
  predicted: string[];
  actual: string[];
  hits: number;
  precision: number;
  recall: number;
  baseline_predicted: string[];
  baseline_precision: number;
  baseline_recall: number;
  random_precision: number;
}

export interface Backtest {
  course_id: string;
  k: number;
  mode: "rolling" | "leave_one_out";
  folds: BacktestFold[];
  mean_precision: number;
  mean_recall: number;
  baseline_mean_precision: number;
  baseline_mean_recall: number;
  random_mean_precision: number;
  topic_names: Record<string, string>;
}

export type IssueStatus = "open" | "confirmed" | "dismissed";

export interface SlideIssue {
  id: string;
  slide_id: string;
  document_id: string;
  filename: string;
  slide_number: number;
  page: number;
  slide_title: string | null;
  claim: string;
  stated: string;
  computed: string;
  explanation: string;
  confidence: number;
  inputs: string[];
  status?: IssueStatus;
  dismissed: boolean;
  program?: string | null;
  output?: string | null;
  created_at: string;
}

export interface Errata {
  course_id: string;
  course_title: string;
  generated_at: string;
  slides_checked: number;
  items: SlideIssue[];
}

// -- quizzes --------------------------------------------------------------------------

export type QuizMode = "past_paper" | "generated" | "mixed";
export type QuizStatus = "building" | "ready" | "failed";

export interface QuizCreate {
  topic_ids?: string[] | null;
  size?: number;
  mode?: QuizMode;
}

export interface AttemptOut {
  id: string;
  quiz_item_id: string | null;
  question_id: string | null;
  answer: string;
  /** 0..1 partial credit. */
  credit: number;
  correct: boolean;
  method: "numeric" | "rubric" | "empty";
  feedback: string;
  answered_at: string;
}

export interface KnowledgeChange {
  topic_id: string;
  name: string;
  p_known_before: number;
  p_known_after: number;
  attempts: number;
}

export interface CardState {
  phase: "learning" | "review" | "relearning";
  step: number | null;
  stability: number | null;
  difficulty: number | null;
  last_review: string | null;
  reps: number;
  lapses: number;
}

export type GradeName = "again" | "hard" | "good" | "easy";

export interface Card {
  id: string;
  course_id: string;
  topic_id: string | null;
  front: string;
  back: string;
  /** "quiz" | "note_checker" | "practice" */
  source: string;
  document_id: string | null;
  page: number | null;
  tags: string[];
  due: string;
  is_due: boolean;
  state: CardState;
  /** Seconds until the card is due again after each button. */
  intervals: Record<GradeName, number>;
  created_at: string;
}

export interface AttemptResult {
  attempt: AttemptOut;
  reference_answer: string;
  final_answer: string | null;
  knowledge: KnowledgeChange[];
  mistake_card: Card | null;
  mistake_card_created: boolean;
}

export interface QuizItem {
  id: string;
  position: number;
  source: "past_paper" | "generated";
  question_id: string | null;
  prompt: string;
  marks: number | null;
  topic_ids: string[];
  answer_kind: "numeric" | "text";
  slide_ids: string[];
  attempts: AttemptOut[];
  best_credit: number | null;
  /** Revealed only after the first attempt (null before). */
  reference_answer: string | null;
  final_answer: string | null;
  verdict: Verdict | null;
}

export interface Quiz {
  id: string;
  course_id: string;
  mode: QuizMode;
  size: number;
  topic_ids: string[];
  status: QuizStatus;
  error: string | null;
  notes: string[];
  job_id: string | null;
  created_at: string;
  items: QuizItem[];
}

export interface QuizSummary {
  id: string;
  course_id: string;
  mode: QuizMode;
  size: number;
  status: QuizStatus;
  created_at: string;
  item_count: number;
  answered: number;
  mean_credit: number | null;
}

// -- study: reviews, exam settings, plan, triage, mastery -----------------------------

export interface DueCards {
  course_id: string;
  now: string;
  due_count: number;
  total_cards: number;
  next_due_at: string | null;
  cards: Card[];
}

export interface ReviewResult {
  card: Card;
  review: {
    grade: number;
    reviewed_at: string;
    retrievability_before: number;
    interval_seconds: number;
    due: string;
  };
}

export interface ExamSettings {
  course_id: string;
  /** YYYY-MM-DD */
  exam_date: string | null;
  hours_per_day: number;
  timezone: string;
  day_overrides: Record<string, number>;
  today: string;
  days_left: number | null;
  saved: boolean;
  updated_at: string | null;
}

export interface ExamSettingsInput {
  exam_date: string | null;
  hours_per_day: number;
  timezone: string;
  day_overrides?: Record<string, number>;
}

export type PlanBlockKind = "learn" | "revisit" | "review" | "light_review";

export interface PlanBlock {
  date: string;
  kind: PlanBlockKind;
  topic_id: string | null;
  topic_name: string | null;
  minutes: number;
  reason: string;
  mastery_before: number | null;
  mastery_after: number | null;
  expected_gain: number;
  unlocks: string | null;
  review_cards: number;
}

export interface PlanDay {
  date: string;
  capacity_minutes: number;
  planned_minutes: number;
  is_light_day: boolean;
  blocks: PlanBlock[];
}

export interface Plan {
  today: string;
  exam_date: string;
  days: PlanDay[];
  projected_mastery: Record<string, number>;
  expected_score_before: number;
  expected_score_after: number;
  unused_minutes: number;
  unscheduled_reviews: number;
  topics_not_covered: string[];
  notes: string[];
}

export interface PlanTopicInput {
  topic_id: string;
  name: string;
  exam_weight: number;
  mastery: number;
  hours_to_learn: number;
  slide_count: number;
}

export interface StudyPlan {
  course_id: string;
  exam: ExamSettings;
  plan: Plan | null;
  inputs: PlanTopicInput[];
  papers_used: number;
  notes: string[];
}

export interface TriageEntry {
  rank: number;
  item_id: string;
  kind: "topic" | "slide";
  topic_id: string | null;
  label: string;
  exam_weight: number;
  mastery: number;
  minutes_needed: number;
  minutes_allocated: number;
  expected_gain: number;
  marks_per_hour: number;
  mastery_after: number;
  cumulative_minutes: number;
  above_cutoff: boolean;
  partial: boolean;
  reason: string;
}

export interface Triage {
  course_id: string;
  today: string;
  hours: number;
  days: number | null;
  by: "topic" | "slide";
  budget_minutes: number;
  used_minutes: number;
  /** The line goes after this rank (0: nothing fits). */
  cutoff_rank: number;
  expected_gain: number;
  gain_below_cutoff: number;
  minutes_per_day: number | null;
  entries: TriageEntry[];
  already_strong: string[];
  papers_used: number;
  notes: string[];
}

export interface TopicMastery {
  topic_id: string;
  name: string;
  order: number;
  p_known: number;
  mastered: boolean;
  attempts: number;
  mean_credit: number | null;
  last_practised_at: string | null;
  exam_weight: number;
  slide_count: number;
  hours_to_learn: number;
  due_cards: number;
}

export interface Mastery {
  course_id: string;
  expected_score: number;
  mastered_topics: number;
  papers_used: number;
  topics: TopicMastery[];
}

// -- note checker ---------------------------------------------------------------------

export type FeedbackStatus = "ok" | "issue" | "uncertain";
export type FeedbackSeverity = "error" | "warning" | "info";

/**
 * The note checker's verdict on part of one margin pad. It lives apart from the
 * pad: nothing here is ever written into a MarginNote.
 */
export interface NoteFeedback {
  id: string;
  document_id: string;
  page: number;
  side: Side;
  status: FeedbackStatus;
  severity: FeedbackSeverity;
  quote: string;
  message: string;
  suggestion: string | null;
  slide_ids: string[];
  confidence: number;
  /** The pad changed after this was checked. */
  stale: boolean;
  dismissed: boolean;
  created_at: string;
}

export interface NoteCheckRequest {
  /** null or omitted: every page. */
  pages?: number[] | null;
  /** null or omitted: both pads. */
  sides?: Side[] | null;
}

export interface NoteCheckPreviewRequest {
  page: number;
  left_text?: string;
  right_text?: string;
  left_strokes?: { points: [number, number, number][]; color: string; size: number }[];
  right_strokes?: { points: [number, number, number][]; color: string; size: number }[];
}

export interface NoteFeedbackSummary {
  checked_pads: number;
  issues: number;
  warnings: number;
  stale: number;
  by_document: { document_id: string; issues: number; warnings: number }[];
}

// -- slide explanations ---------------------------------------------------------------

export type ExplanationStyle = "simple" | "detailed" | "exam" | "beginner" | "custom";
export type ExplanationFormat = "pdf" | "html" | "pptx";

export interface ExplanationCreate {
  document_id: string;
  style: ExplanationStyle;
  /** The student's own wishes (tone, depth, language). Required for style "custom". */
  instructions?: string;
  formats: ExplanationFormat[];
}

export interface ExplanationIssue {
  /** "formula": a quoted formula isn't on the cited slides (checked in code); "review": the AI review flagged it. */
  kind: "formula" | "review";
  detail: string;
}

export interface ExplanationSlide {
  topic: string;
  title: string;
  explanation: string;
  key_terms: { term: string; meaning: string }[];
  formulas: string[];
  example: string;
  /** The original slides this explains. */
  slide_ids: string[];
  /** [first, last] page of this slide in the explanation PDF, 1-based. */
  pages: number[];
  issues: ExplanationIssue[];
}

export interface ExplanationSummary {
  id: string;
  course_id: string;
  document_id: string;
  document_filename: string;
  /** The explanation PDF, as a document with margin notes (null until written). */
  output_document_id: string | null;
  style: ExplanationStyle;
  instructions: string;
  formats: ExplanationFormat[];
  /** "done" once written; otherwise the job's status. */
  status: JobStatus;
  job: Job | null;
  slide_count: number;
  issue_count: number;
  created_at: string;
  finished_at: string | null;
}

export interface Explanation extends ExplanationSummary {
  slides: ExplanationSlide[];
  coverage: Coverage;
}
