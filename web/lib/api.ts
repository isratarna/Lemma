/**
 * Typed client for the Lemma FastAPI backend.
 *
 * Mirrors the API contract one-to-one. All network access from the app goes
 * through `createApiClient` (or the default `api` instance), so errors are
 * always surfaced as `ApiError`.
 */
import {
  getAuthHeaders,
  handleUnauthorized,
  type AuthHeaders,
  type UnauthorizedContext,
  type UnauthorizedOutcome,
} from "./auth";
import type {
  AnswersRequest,
  AttemptResult,
  Backtest,
  DueCards,
  Errata,
  ExamSettings,
  ExamSettingsInput,
  Explanation,
  ExplanationCreate,
  ExplanationFormat,
  ExplanationSummary,
  GradeName,
  IssueStatus,
  Mastery,
  NoteCheckPreviewRequest,
  NoteCheckRequest,
  NoteFeedback,
  NoteFeedbackSummary,
  Paper,
  PaperUpdate,
  Question,
  QuestionDetail,
  Quiz,
  QuizCreate,
  QuizSummary,
  ReviewResult,
  SlideIssue,
  StudyPlan,
  Trends,
  Triage,
  VerifyRequest,
  VerifyResult,
} from "./api-types";

export * from "./api-types";

// ---------------------------------------------------------------------------
// Shapes
// ---------------------------------------------------------------------------

export type DocumentKind = "slides" | "past_paper";
export type Side = "left" | "right";

export interface Course {
  id: string;
  title: string;
  created_at: string;
  /**
   * Demo courses are readable by anyone (signed in or not) and read-only.
   * Optional: older backends don't send it. See lib/access.ts.
   */
  is_demo?: boolean;
  /** If the backend says so explicitly: whether the current user may change the course. */
  can_edit?: boolean;
  /** Not in the backend schema yet; shown on demo courses when present. */
  description?: string | null;
}

export type DocumentStatus = "uploaded" | "processing" | "ready" | "failed";

export interface Document {
  id: string;
  course_id: string;
  /** "explanation": a PDF the app generated (an explanation deck), never uploaded. */
  kind: DocumentKind | "explanation";
  filename: string;
  /** 0 until a converted upload (e.g. PPTX) has been processed. */
  page_count: number;
  status: DocumentStatus;
  /** 0..1 while processing; 1 when ready. */
  progress: number;
  /** Last ingestion error (kept while a retry is pending, and when failed). */
  error: string | null;
  slide_count: number;
  created_at: string;
}

export type JobStatus = "queued" | "running" | "done" | "failed";

export interface Job {
  id: string;
  /** "ingest_document" | "rebuild_topics" | "generate_notes" | ... */
  kind: string;
  status: JobStatus;
  progress: number;
  error: string | null;
  attempts: number;
  max_attempts: number;
  course_id: string | null;
  document_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Slide {
  id: string;
  document_id: string;
  page: number;
  index_on_page: number;
  /** [x0, y0, x1, y1] normalised 0..1 to the page, origin top-left. */
  bbox: [number, number, number, number];
  /** 1-based, sequential across the deck. */
  number: number;
  title: string | null;
  text: string;
  ocr_used: boolean;
}

export interface Topic {
  id: string;
  course_id: string;
  name: string;
  description: string;
  order: number;
  slide_ids: string[];
  /** Subset of slide_ids the topic model left out, attached here by position. */
  backfilled_slide_ids?: string[];
}

export type SearchKind = "slides" | "past_paper" | "all";

export interface SearchHit {
  slide: Slide;
  /** 0..1 (hybrid BM25 + vector). */
  score: number;
  snippet: string;
}

export interface UsageTotals {
  calls: number;
  cache_hits: number;
  input_tokens: number;
  output_tokens: number;
  cache_creation_input_tokens: number;
  cache_read_input_tokens: number;
  cost_usd: number;
  latency_ms: number;
}

export interface CourseUsage {
  course_id: string;
  total: UsageTotals;
  by_purpose: (UsageTotals & { purpose: string })[];
  by_model: (UsageTotals & { model: string })[];
  /** Wall-clock time of finished jobs for this course, by job kind. */
  processing: Record<string, { jobs: number; seconds: number }>;
}

export interface NotePoint {
  text: string;
  /** Never empty. */
  slide_ids: string[];
}

export interface NoteSection {
  id: string;
  topic_id: string | null;
  heading: string;
  order: number;
  points: NotePoint[];
  skipped: { slide_id: string; reason: string }[];
}

export interface CoverageSlide {
  slide_id: string;
  document_id: string;
  number: number;
  title: string | null;
  reason?: string | null;
}

export interface Coverage {
  course_id: string;
  generated: boolean;
  complete: boolean;
  total_slides: number;
  slides_with_text: number;
  cited_slides: number;
  /** cited_slides / slides_with_text, 0..100. */
  percent_cited: number;
  skipped: CoverageSlide[];
  no_text: CoverageSlide[];
  missing: CoverageSlide[];
  invalid_citations_dropped: number;
}

export interface StudyNotes {
  course_id: string;
  generated_at: string | null;
  sections: NoteSection[];
  coverage: Coverage;
}

/** One point: [x, y, pressure], x/y normalised 0..1 relative to the pad. */
export type StrokePoint = [number, number, number];

export interface Stroke {
  points: StrokePoint[];
  /** CSS colour, e.g. "#1f2937". */
  color: string;
  /**
   * Brush diameter in "reference pixels": the size in CSS px when the pad is
   * `PAD_REFERENCE_WIDTH` (400) px wide. Scales with the pad. See lib/strokes.ts.
   */
  size: number;
}

export interface MarginNote {
  document_id: string;
  page: number;
  side: Side;
  text: string;
  strokes: Stroke[];
  updated_at: string;
}

/** GET /me: who the API thinks is asking, and which courses are public demos. */
export interface Me {
  /** null for an anonymous demo visitor. */
  id: string | null;
  email: string | null;
  anonymous: boolean;
  auth_mode: "dev" | "supabase";
  demo_course_ids: string[];
}

export interface MarginNoteInput {
  text: string;
  strokes: Stroke[];
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

export type ApiErrorKind = "http" | "network" | "aborted" | "parse";

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  /** HTTP status, or 0 when the request never got a response. */
  readonly status: number;
  /** Parsed response body (FastAPI usually sends `{ detail }`), if any. */
  readonly body: unknown;

  constructor(kind: ApiErrorKind, status: number, message: string, body?: unknown) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
    this.body = body;
  }

  /** True for failures that may succeed if retried later. */
  get retryable(): boolean {
    if (this.kind === "network" || this.kind === "parse") return true;
    if (this.kind === "aborted") return false;
    return this.status === 408 || this.status === 429 || this.status >= 500;
  }
}

export function isApiError(e: unknown): e is ApiError {
  return e instanceof ApiError;
}

/**
 * Extract a human-readable message from a FastAPI error body.
 * Handles `{detail: "msg"}`, `{detail: [{msg, loc}]}` (422) and `{message}`.
 */
export function messageFromBody(body: unknown, fallback: string): string {
  if (typeof body === "string") {
    const text = body.trim();
    // Plain-text errors are shown; HTML error pages (proxies) are not.
    return text && !text.startsWith("<") ? text.slice(0, 300) : fallback;
  }
  if (!body || typeof body !== "object") return fallback;
  const record = body as Record<string, unknown>;
  const detail = record.detail ?? record.message ?? record.error;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const parts = detail
      .map((d) => {
        if (d && typeof d === "object" && "msg" in d) {
          const item = d as { msg: unknown; loc?: unknown };
          const loc = Array.isArray(item.loc)
            ? item.loc.filter((p) => p !== "body").join(".")
            : "";
          return loc ? `${loc}: ${String(item.msg)}` : String(item.msg);
        }
        return typeof d === "string" ? d : null;
      })
      .filter((s): s is string => Boolean(s));
    if (parts.length) return parts.join("; ");
  }
  return fallback;
}

export const FORBIDDEN_MESSAGE =
  "You can't change this course. Demo courses are read-only: sign in and create your own course to upload and edit.";

/**
 * A user-facing message for any error. A 403 is the case people hit when they
 * try to edit a demo course: the server's reason is shown as it is (the API
 * explains demo courses itself), or a read-only explanation if it gave none.
 */
export function errorMessage(e: unknown, fallback: string): string {
  if (!isApiError(e)) return fallback;
  if (e.status === 403) return messageFromBody(e.body, "") || FORBIDDEN_MESSAGE;
  return e.message || fallback;
}

function defaultStatusMessage(status: number): string {
  switch (status) {
    case 400:
      return "The request was invalid.";
    case 401:
      return "Please sign in to continue.";
    case 403:
      return FORBIDDEN_MESSAGE;
    case 404:
      return "Not found.";
    case 413:
      return "That file is too large.";
    case 415:
      return "Unsupported file type. Upload a PDF or a PowerPoint (.pptx) file.";
    case 422:
      return "Some fields were invalid.";
    default:
      return status >= 500
        ? "The server had a problem. Please try again."
        : `Request failed (${status}).`;
  }
}

// ---------------------------------------------------------------------------
// Client
// ---------------------------------------------------------------------------

export const DEFAULT_API_URL = "http://localhost:8000";

export function resolveApiBaseUrl(): string {
  const fromEnv = process.env.NEXT_PUBLIC_API_URL;
  return (fromEnv && fromEnv.trim() ? fromEnv.trim() : DEFAULT_API_URL).replace(/\/+$/, "");
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetch?: typeof fetch;
  getAuthHeaders?: () => Promise<AuthHeaders>;
  /**
   * Called on a 401: refresh the token and retry once, send the browser to
   * /login, or let the error through. Defaults to lib/auth's handler, or to
   * "let it through" when a custom `getAuthHeaders` is given (tests).
   */
  onUnauthorized?: (ctx: UnauthorizedContext) => Promise<UnauthorizedOutcome>;
}

export interface RequestOptions {
  signal?: AbortSignal;
  /** Let the request outlive the page (used when flushing on unload). */
  keepalive?: boolean;
  /** Don't go to /login on a 401 (for calls that handle anonymous visitors themselves). */
  noLoginRedirect?: boolean;
}

type SendInit = { body?: BodyInit; json?: unknown; accept?: string } & RequestOptions;

export function createApiClient(options: ApiClientOptions = {}) {
  const baseUrl = (options.baseUrl ?? resolveApiBaseUrl()).replace(/\/+$/, "");
  const doFetch: typeof fetch = options.fetch ?? ((...args) => globalThis.fetch(...args));
  const authHeaders = options.getAuthHeaders ?? getAuthHeaders;
  const onUnauthorized =
    options.onUnauthorized ??
    (options.getAuthHeaders
      ? async (): Promise<UnauthorizedOutcome> => "ignored"
      : handleUnauthorized);

  const url = (path: string) => `${baseUrl}${path}`;

  async function request(method: string, path: string, init: SendInit = {}): Promise<Response> {
    for (let attempt = 0; ; attempt++) {
      const res = await send(method, path, init);
      if (res.ok) return res;
      if (res.status === 401) {
        const outcome = await onUnauthorized({ attempt, redirect: !init.noLoginRedirect });
        if (outcome === "retry" && attempt === 0) continue;
      }
      throw await httpError(res);
    }
  }

  async function send(method: string, path: string, init: SendInit): Promise<Response> {
    const headers: Record<string, string> = { ...(await authHeaders()) };
    if (init.accept) headers.Accept = init.accept;
    let body = init.body;
    if (init.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(init.json);
    }

    let res: Response;
    try {
      res = await doFetch(url(path), {
        method,
        headers,
        body,
        signal: init.signal,
        keepalive: init.keepalive,
      });
    } catch (e) {
      if (e instanceof DOMException && e.name === "AbortError") {
        throw new ApiError("aborted", 0, "The request was cancelled.");
      }
      throw new ApiError(
        "network",
        0,
        "Can't reach the server. Check your connection or that the API is running.",
      );
    }

    return res;
  }

  async function httpError(res: Response): Promise<ApiError> {
    let parsed: unknown = undefined;
    try {
      const text = await res.text();
      try {
        parsed = text ? JSON.parse(text) : undefined;
      } catch {
        parsed = text;
      }
    } catch {
      // Body unreadable; fall back to the status message.
    }
    return new ApiError(
      "http",
      res.status,
      messageFromBody(parsed, defaultStatusMessage(res.status)),
      parsed,
    );
  }

  async function json<T>(method: string, path: string, init: SendInit = {}): Promise<T> {
    const res = await request(method, path, { accept: "application/json", ...init });
    try {
      return (await res.json()) as T;
    } catch {
      throw new ApiError("parse", res.status, "The server sent an unexpected response.");
    }
  }

  async function text(method: string, path: string, init: SendInit = {}): Promise<string> {
    const res = await request(method, path, { accept: "text/markdown, text/plain", ...init });
    try {
      return await res.text();
    } catch {
      throw new ApiError("parse", res.status, "The server sent an unexpected response.");
    }
  }

  const enc = encodeURIComponent;

  return {
    baseUrl,

    health: (o?: RequestOptions) => json<{ status: string }>("GET", "/health", o),

    /** Current user and demo course ids. Never redirects to /login (anonymous visitors call it too). */
    getMe: (o?: RequestOptions) => json<Me>("GET", "/me", { noLoginRedirect: true, ...o }),

    listCourses: (o?: RequestOptions) => json<Course[]>("GET", "/courses", o),
    getCourse: (id: string, o?: RequestOptions) =>
      json<Course>("GET", `/courses/${enc(id)}`, o),
    createCourse: (title: string, o?: RequestOptions) =>
      json<Course>("POST", "/courses", { json: { title }, ...o }),

    listDocuments: (courseId: string, o?: RequestOptions) =>
      json<Document[]>("GET", `/courses/${enc(courseId)}/documents`, o),
    getDocument: (id: string, o?: RequestOptions) =>
      json<Document>("GET", `/documents/${enc(id)}`, o),
    uploadDocument: (courseId: string, file: Blob, kind: DocumentKind, o?: RequestOptions) => {
      const form = new FormData();
      const filename = file instanceof File ? file.name : "upload.pdf";
      form.append("file", file, filename);
      form.append("kind", kind);
      // No Content-Type header: the browser sets the multipart boundary.
      return json<Document>("POST", `/courses/${enc(courseId)}/documents`, {
        body: form,
        ...o,
      });
    },

    /** URL of the PDF bytes, for pdf.js (which does its own range requests). */
    documentFileUrl: (id: string) => url(`/documents/${enc(id)}/file`),
    /** Headers pdf.js must send with the file request. */
    documentFileHeaders: () => authHeaders(),

    listNotes: (documentId: string, o?: RequestOptions) =>
      json<MarginNote[]>("GET", `/documents/${enc(documentId)}/notes`, o),
    saveNote: (
      documentId: string,
      page: number,
      side: Side,
      note: MarginNoteInput,
      o?: RequestOptions,
    ) =>
      json<MarginNote>(
        "PUT",
        `/documents/${enc(documentId)}/pages/${page}/notes/${side}`,
        { json: { text: note.text, strokes: note.strokes }, ...o },
      ),

    // -- ingestion and jobs --------------------------------------------------------
    /** Re-run ingestion; returns the queued job (or the one already active). */
    ingestDocument: (documentId: string, o?: RequestOptions) =>
      json<Job>("POST", `/documents/${enc(documentId)}/ingest`, o),
    listSlides: (documentId: string, o?: RequestOptions) =>
      json<Slide[]>("GET", `/documents/${enc(documentId)}/slides`, o),
    fetchSlideImage: async (slideId: string, o?: RequestOptions) => {
      const res = await request("GET", `/slides/${enc(slideId)}/image`, { accept: "image/png", ...o });
      return res.blob();
    },
    getJob: (jobId: string, o?: RequestOptions) => json<Job>("GET", `/jobs/${enc(jobId)}`, o),
    /** Re-queue a failed job (409 unless it failed). */
    retryJob: (jobId: string, o?: RequestOptions) =>
      json<Job>("POST", `/jobs/${enc(jobId)}/retry`, o),

    // -- course intelligence -------------------------------------------------------
    listTopics: (courseId: string, o?: RequestOptions) =>
      json<Topic[]>("GET", `/courses/${enc(courseId)}/topics`, o),
    rebuildTopics: (courseId: string, o?: RequestOptions) =>
      json<Job>("POST", `/courses/${enc(courseId)}/topics/rebuild`, o),
    generateStudyNotes: (courseId: string, o?: RequestOptions) =>
      json<Job>("POST", `/courses/${enc(courseId)}/study-notes/generate`, o),
    getStudyNotes: (courseId: string, o?: RequestOptions) =>
      json<StudyNotes>("GET", `/courses/${enc(courseId)}/study-notes`, o),
    getCoverage: (courseId: string, o?: RequestOptions) =>
      json<Coverage>("GET", `/courses/${enc(courseId)}/coverage`, o),
    search: (
      courseId: string,
      q: string,
      { kind = "slides", k = 10 }: { kind?: SearchKind; k?: number } = {},
      o?: RequestOptions,
    ) => {
      const qs = new URLSearchParams({ q, kind, k: String(k) });
      return json<SearchHit[]>("GET", `/courses/${enc(courseId)}/search?${qs}`, o);
    },
    getUsage: (courseId: string, o?: RequestOptions) =>
      json<CourseUsage>("GET", `/courses/${enc(courseId)}/usage`, o),

    // -- past papers -----------------------------------------------------------------
    listPapers: (courseId: string, o?: RequestOptions) =>
      json<Paper[]>("GET", `/courses/${enc(courseId)}/papers`, o),
    updatePaper: (documentId: string, patch: PaperUpdate, o?: RequestOptions) =>
      json<Paper>("PATCH", `/documents/${enc(documentId)}/paper`, { json: patch, ...o }),
    segmentPaper: (documentId: string, o?: RequestOptions) =>
      json<Job>("POST", `/documents/${enc(documentId)}/segment`, o),
    listCourseQuestions: (courseId: string, o?: RequestOptions) =>
      json<Question[]>("GET", `/courses/${enc(courseId)}/questions`, o),
    setQuestionTopics: (questionId: string, topicIds: string[], o?: RequestOptions) =>
      json<QuestionDetail>("PUT", `/questions/${enc(questionId)}/topics`, {
        json: { topic_ids: topicIds },
        ...o,
      }),
    mapQuestions: (courseId: string, documentId?: string | null, o?: RequestOptions) =>
      json<Job>("POST", `/courses/${enc(courseId)}/questions/map`, {
        json: { document_id: documentId ?? null },
        ...o,
      }),
    generateAnswers: (courseId: string, body: AnswersRequest = {}, o?: RequestOptions) =>
      json<Job>("POST", `/courses/${enc(courseId)}/answers`, { json: body, ...o }),
    regenerateAnswer: (questionId: string, o?: RequestOptions) =>
      json<Job>("POST", `/questions/${enc(questionId)}/answer`, o),
    verifyAnswer: (courseId: string, body: VerifyRequest, o?: RequestOptions) =>
      json<VerifyResult>("POST", `/courses/${enc(courseId)}/verify-answer`, {
        json: body,
        noLoginRedirect: true,
        ...o,
      }),

    getTrends: (courseId: string, o?: RequestOptions) =>
      json<Trends>("GET", `/courses/${enc(courseId)}/trends`, o),
    getBacktest: (courseId: string, k = 3, o?: RequestOptions) =>
      json<Backtest>("GET", `/courses/${enc(courseId)}/trends/backtest?k=${k}&mode=rolling`, o),

    // -- slide checks and errata -----------------------------------------------------
    getErrata: (courseId: string, includeDismissed = false, o?: RequestOptions) =>
      json<Errata>(
        "GET",
        `/courses/${enc(courseId)}/errata${includeDismissed ? "?include_dismissed=true" : ""}`,
        o,
      ),
    getErrataMarkdown: (courseId: string, o?: RequestOptions) =>
      text("GET", `/courses/${enc(courseId)}/errata?format=markdown`, o),
    checkSlides: (documentId: string, force = false, o?: RequestOptions) =>
      json<Job>("POST", `/documents/${enc(documentId)}/check-slides${force ? "?force=true" : ""}`, o),
    updateSlideIssue: (
      issueId: string,
      update: boolean | { dismissed?: boolean; status?: IssueStatus },
      o?: RequestOptions,
    ) => {
      const body = typeof update === "boolean" ? { dismissed: update } : update;
      return json<SlideIssue>("PATCH", `/slide-issues/${enc(issueId)}`, { json: body, ...o });
    },

    // -- quizzes ---------------------------------------------------------------------
    createQuiz: (courseId: string, body: QuizCreate, o?: RequestOptions) =>
      json<Quiz>("POST", `/courses/${enc(courseId)}/quizzes`, { json: body, ...o }),
    listQuizzes: (courseId: string, o?: RequestOptions) =>
      json<QuizSummary[]>("GET", `/courses/${enc(courseId)}/quizzes`, o),
    getQuiz: (quizId: string, o?: RequestOptions) => json<Quiz>("GET", `/quizzes/${enc(quizId)}`, o),
    answerQuizItem: (quizId: string, itemId: string, answer: string, o?: RequestOptions) =>
      json<AttemptResult>("POST", `/quizzes/${enc(quizId)}/items/${enc(itemId)}/attempts`, {
        json: { answer },
        ...o,
      }),

    // -- study -----------------------------------------------------------------------
    getDueCards: (courseId: string, limit = 50, o?: RequestOptions) =>
      json<DueCards>("GET", `/courses/${enc(courseId)}/reviews/due?limit=${limit}`, o),
    reviewCard: (cardId: string, grade: GradeName, o?: RequestOptions) =>
      json<ReviewResult>("POST", `/cards/${enc(cardId)}/review`, { json: { grade }, ...o }),
    getExam: (courseId: string, o?: RequestOptions) =>
      json<ExamSettings>("GET", `/courses/${enc(courseId)}/exam`, o),
    putExam: (courseId: string, body: ExamSettingsInput, o?: RequestOptions) =>
      json<ExamSettings>("PUT", `/courses/${enc(courseId)}/exam`, { json: body, ...o }),
    getPlan: (courseId: string, o?: RequestOptions) =>
      json<StudyPlan>("GET", `/courses/${enc(courseId)}/plan`, o),
    getTriage: (
      courseId: string,
      { hours, days }: { hours?: number; days?: number } = {},
      o?: RequestOptions,
    ) => {
      const qs = new URLSearchParams();
      if (hours !== undefined) qs.set("hours", String(hours));
      if (days !== undefined) qs.set("days", String(days));
      const q = qs.toString();
      return json<Triage>("GET", `/courses/${enc(courseId)}/triage${q ? `?${q}` : ""}`, o);
    },
    getMastery: (courseId: string, o?: RequestOptions) =>
      json<Mastery>("GET", `/courses/${enc(courseId)}/mastery`, o),

    // -- note checker (read-only feedback, kept apart from the pads) -----------------
    checkNotes: (documentId: string, body: NoteCheckRequest = {}, o?: RequestOptions) =>
      json<Job>("POST", `/documents/${enc(documentId)}/note-check`, {
        json: { pages: body.pages ?? null, sides: body.sides ?? null },
        ...o,
      }),
    previewNoteCheck: (documentId: string, body: NoteCheckPreviewRequest, o?: RequestOptions) =>
      json<NoteFeedback[]>("POST", `/documents/${enc(documentId)}/note-check/preview`, {
        json: body,
        noLoginRedirect: true,
        ...o,
      }),
    listNoteFeedback: (documentId: string, includeDismissed = false, o?: RequestOptions) =>
      json<NoteFeedback[]>(
        "GET",
        `/documents/${enc(documentId)}/note-feedback?include_dismissed=${includeDismissed}`,
        o,
      ),
    dismissNoteFeedback: (feedbackId: string, dismissed: boolean, o?: RequestOptions) =>
      json<NoteFeedback>("PATCH", `/note-feedback/${enc(feedbackId)}`, { json: { dismissed }, ...o }),
    getNoteFeedbackSummary: (courseId: string, o?: RequestOptions) =>
      json<NoteFeedbackSummary>("GET", `/courses/${enc(courseId)}/note-feedback/summary`, o),

    // -- slide explanations ------------------------------------------------------------
    createExplanation: (courseId: string, body: ExplanationCreate, o?: RequestOptions) =>
      json<ExplanationSummary>("POST", `/courses/${enc(courseId)}/explanations`, { json: body, ...o }),
    listExplanations: (courseId: string, o?: RequestOptions) =>
      json<ExplanationSummary[]>("GET", `/courses/${enc(courseId)}/explanations`, o),
    getExplanation: (id: string, o?: RequestOptions) =>
      json<Explanation>("GET", `/explanations/${enc(id)}`, o),
    deleteExplanation: async (id: string, o?: RequestOptions) => {
      await request("DELETE", `/explanations/${enc(id)}`, o);
    },
    /** The explanation as a file (sent with the auth headers, so it can't be a plain link). */
    downloadExplanation: async (id: string, format: ExplanationFormat, o?: RequestOptions) => {
      const res = await request("GET", `/explanations/${enc(id)}/files/${format}`, o);
      return { blob: await res.blob(), filename: attachmentName(res) ?? `explanation.${format}` };
    },
  };
}

/** The filename in a Content-Disposition header, if any. */
function attachmentName(res: Response): string | null {
  const header = res.headers.get("Content-Disposition") ?? "";
  const m = /filename="([^"]+)"/.exec(header);
  return m ? m[1] : null;
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** Default client, configured from NEXT_PUBLIC_API_URL. */
export const api: ApiClient = createApiClient();
