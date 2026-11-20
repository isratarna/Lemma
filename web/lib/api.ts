/**
 * Typed client for the Marginalia FastAPI backend.
 *
 * Mirrors the API contract one-to-one. All network access from the app goes
 * through `createApiClient` (or the default `api` instance), so errors are
 * always surfaced as `ApiError`.
 */
import { getAuthHeaders, type AuthHeaders } from "./auth";

// ---------------------------------------------------------------------------
// Shapes
// ---------------------------------------------------------------------------

export type DocumentKind = "slides" | "past_paper";
export type Side = "left" | "right";

export interface Course {
  id: string;
  title: string;
  created_at: string;
}

export interface Document {
  id: string;
  course_id: string;
  kind: DocumentKind;
  filename: string;
  page_count: number | null;
  /** Server-defined processing status, e.g. "ready". Treated as opaque. */
  status: string;
  created_at: string;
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

function defaultStatusMessage(status: number): string {
  switch (status) {
    case 400:
      return "The request was invalid.";
    case 401:
    case 403:
      return "You don't have access to this.";
    case 404:
      return "Not found.";
    case 413:
      return "That file is too large.";
    case 415:
      return "Unsupported file type. Only PDF files can be uploaded for now.";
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
}

export interface RequestOptions {
  signal?: AbortSignal;
  /** Let the request outlive the page (used when flushing on unload). */
  keepalive?: boolean;
}

export function createApiClient(options: ApiClientOptions = {}) {
  const baseUrl = (options.baseUrl ?? resolveApiBaseUrl()).replace(/\/+$/, "");
  const doFetch: typeof fetch = options.fetch ?? ((...args) => globalThis.fetch(...args));
  const authHeaders = options.getAuthHeaders ?? getAuthHeaders;

  const url = (path: string) => `${baseUrl}${path}`;

  async function request(
    method: string,
    path: string,
    init: { body?: BodyInit; json?: unknown; accept?: string } & RequestOptions = {},
  ): Promise<Response> {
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

    if (!res.ok) {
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
      throw new ApiError(
        "http",
        res.status,
        messageFromBody(parsed, defaultStatusMessage(res.status)),
        parsed,
      );
    }
    return res;
  }

  async function json<T>(
    method: string,
    path: string,
    init: Parameters<typeof request>[2] = {},
  ): Promise<T> {
    const res = await request(method, path, { accept: "application/json", ...init });
    try {
      return (await res.json()) as T;
    } catch {
      throw new ApiError("parse", res.status, "The server sent an unexpected response.");
    }
  }

  const enc = encodeURIComponent;

  return {
    baseUrl,

    health: (o?: RequestOptions) => json<{ status: string }>("GET", "/health", o),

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
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** Default client, configured from NEXT_PUBLIC_API_URL. */
export const api: ApiClient = createApiClient();
