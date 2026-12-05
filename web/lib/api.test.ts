import { describe, expect, it, vi } from "vitest";
import { ApiError, FORBIDDEN_MESSAGE, createApiClient, errorMessage, messageFromBody } from "./api";

type FetchArgs = [input: RequestInfo | URL, init?: RequestInit];

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function client(respond: (...args: FetchArgs) => Response | Promise<Response>) {
  const fetchMock = vi.fn(async (...args: FetchArgs) => respond(...args));
  const api = createApiClient({
    baseUrl: "http://api.test/",
    fetch: fetchMock as unknown as typeof fetch,
    getAuthHeaders: async () => ({ Authorization: "Bearer dev" }),
  });
  return { api, fetchMock };
}

async function caught(p: Promise<unknown>): Promise<ApiError> {
  try {
    await p;
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return e as ApiError;
  }
  throw new Error("expected the call to throw");
}

describe("API client requests", () => {
  it("builds URLs from the base URL (trailing slash trimmed) and sends auth headers", async () => {
    const { api, fetchMock } = client(() => jsonResponse([]));
    await api.listCourses();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test/courses");
    expect(init?.method).toBe("GET");
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer dev");
  });

  it("treats 201 Created as success", async () => {
    const course = { id: "c1", title: "AI", created_at: "2026-01-01T00:00:00Z" };
    const { api, fetchMock } = client(() => jsonResponse(course, 201));
    await expect(api.createCourse("AI")).resolves.toEqual(course);
    const init = fetchMock.mock.calls[0][1]!;
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ title: "AI" });
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });

  it("uploads multipart with file and kind, letting the browser set Content-Type", async () => {
    const { api, fetchMock } = client(() => jsonResponse({ id: "d1" }, 201));
    const file = new File([new Uint8Array([37, 80, 68, 70])], "week1.pdf", {
      type: "application/pdf",
    });
    await api.uploadDocument("c 1", file, "past_paper");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test/courses/c%201/documents");
    const form = init!.body as FormData;
    expect(form.get("kind")).toBe("past_paper");
    expect((form.get("file") as File).name).toBe("week1.pdf");
    expect((init!.headers as Record<string, string>)["Content-Type"]).toBeUndefined();
  });

  it("PUTs a note to the page/side upsert route with text and strokes", async () => {
    const { api, fetchMock } = client(() => jsonResponse({ page: 3, side: "right" }));
    const strokes = [{ points: [[0.1, 0.2, 0.5]] as [number, number, number][], color: "#000", size: 3 }];
    await api.saveNote("d1", 3, "right", { text: "hi", strokes }, { keepalive: true });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test/documents/d1/pages/3/notes/right");
    expect(init!.method).toBe("PUT");
    expect(init!.keepalive).toBe(true);
    expect(JSON.parse(init!.body as string)).toEqual({ text: "hi", strokes });
  });

  it("exposes the file URL for pdf.js", () => {
    const { api } = client(() => jsonResponse({}));
    expect(api.documentFileUrl("d/1")).toBe("http://api.test/documents/d%2F1/file");
  });
});

describe("API client error handling", () => {
  it("uses FastAPI's string detail as the message", async () => {
    const { api } = client(() =>
      jsonResponse({ detail: "Only PDF files are supported for now; PPTX is coming later." }, 415),
    );
    const err = await caught(api.uploadDocument("c1", new Blob(["x"]), "slides"));
    expect(err.kind).toBe("http");
    expect(err.status).toBe(415);
    expect(err.message).toMatch(/Only PDF/);
    expect(err.retryable).toBe(false);
  });

  it("flattens 422 validation errors into a readable message", async () => {
    const { api } = client(() =>
      jsonResponse(
        {
          detail: [
            { loc: ["body", "title"], msg: "Field required", type: "missing" },
            { loc: ["body", "strokes", 0, "size"], msg: "Input should be > 0", type: "gt" },
          ],
        },
        422,
      ),
    );
    const err = await caught(api.createCourse(""));
    expect(err.status).toBe(422);
    expect(err.message).toBe("title: Field required; strokes.0.size: Input should be > 0");
    expect(err.retryable).toBe(false);
  });

  it("keeps custom 422 messages (e.g. page out of range) and does not retry them", async () => {
    const { api } = client(() =>
      jsonResponse({ detail: "Page 4 is out of range: document has 3 pages." }, 422),
    );
    const err = await caught(api.saveNote("d1", 4, "left", { text: "", strokes: [] }));
    expect(err.message).toBe("Page 4 is out of range: document has 3 pages.");
    expect(err.retryable).toBe(false);
  });

  it("falls back to a status message for empty or non-JSON error bodies", async () => {
    const { api } = client(() => new Response("<html>Bad gateway</html>", { status: 502 }));
    const err = await caught(api.listCourses());
    expect(err.status).toBe(502);
    expect(err.retryable).toBe(true);
    expect(err.message).toBe("The server had a problem. Please try again.");

    const { api: api2 } = client(() => new Response(null, { status: 404 }));
    const err2 = await caught(api2.getCourse("missing"));
    expect(err2.message).toBe("Not found.");
  });

  it("maps fetch failures to a retryable network error", async () => {
    const { api } = client(() => {
      throw new TypeError("Failed to fetch");
    });
    const err = await caught(api.health());
    expect(err.kind).toBe("network");
    expect(err.status).toBe(0);
    expect(err.retryable).toBe(true);
  });

  it("maps aborts to a non-retryable aborted error", async () => {
    const { api } = client(() => {
      throw new DOMException("The operation was aborted.", "AbortError");
    });
    const err = await caught(api.listCourses({ signal: AbortSignal.abort() }));
    expect(err.kind).toBe("aborted");
    expect(err.retryable).toBe(false);
  });

  it("reports malformed success bodies as parse errors", async () => {
    const { api } = client(() => new Response("not json", { status: 200 }));
    const err = await caught(api.listCourses());
    expect(err.kind).toBe("parse");
  });

  it("treats 408/429/5xx as retryable and other 4xx as not", () => {
    const make = (s: number) => new ApiError("http", s, "x");
    expect([408, 429, 500, 503].map((s) => make(s).retryable)).toEqual([true, true, true, true]);
    expect([400, 401, 403, 404, 413, 415, 422].some((s) => make(s).retryable)).toBe(false);
  });
});

describe("messageFromBody", () => {
  it("handles the shapes FastAPI and proxies return", () => {
    expect(messageFromBody({ detail: "nope" }, "fb")).toBe("nope");
    expect(messageFromBody({ message: "msg" }, "fb")).toBe("msg");
    expect(messageFromBody({ detail: [] }, "fb")).toBe("fb");
    expect(messageFromBody(null, "fb")).toBe("fb");
    expect(messageFromBody("plain text", "fb")).toBe("plain text");
    expect(messageFromBody("<html>oops</html>", "fb")).toBe("fb");
  });
});

describe("ingestion, jobs and course intelligence routes", () => {
  it("hits the documented paths with the right methods", async () => {
    const { api, fetchMock } = client(() => jsonResponse({}));
    await api.ingestDocument("d1");
    await api.listSlides("d1");
    await api.getJob("j1");
    await api.retryJob("j1");
    await api.listTopics("c1");
    await api.rebuildTopics("c1");
    await api.generateStudyNotes("c1");
    await api.getStudyNotes("c1");
    await api.getCoverage("c1");
    await api.getUsage("c1");
    const calls = fetchMock.mock.calls.map(([u, i]) => `${i!.method} ${String(u).replace("http://api.test", "")}`);
    expect(calls).toEqual([
      "POST /documents/d1/ingest",
      "GET /documents/d1/slides",
      "GET /jobs/j1",
      "POST /jobs/j1/retry",
      "GET /courses/c1/topics",
      "POST /courses/c1/topics/rebuild",
      "POST /courses/c1/study-notes/generate",
      "GET /courses/c1/study-notes",
      "GET /courses/c1/coverage",
      "GET /courses/c1/usage",
    ]);
  });

  it("hits the Phase 2 verifier, errata, and preview note-check routes", async () => {
    const { api, fetchMock } = client(() => jsonResponse({}));
    await api.verifyAnswer("c1", { question: "2+2?", answer: "4" });
    await api.getErrata("c1", true);
    await api.updateSlideIssue("i1", { status: "confirmed" });
    await api.previewNoteCheck("d1", { page: 1, left_text: "Bayes note" });
    const calls = fetchMock.mock.calls.map(([u, i]) => `${i!.method} ${String(u).replace("http://api.test", "")}`);
    expect(calls).toEqual([
      "POST /courses/c1/verify-answer",
      "GET /courses/c1/errata?include_dismissed=true",
      "PATCH /slide-issues/i1",
      "POST /documents/d1/note-check/preview",
    ]);
  });

  it("encodes search queries", async () => {
    const { api, fetchMock } = client(() => jsonResponse([]));
    await api.search("c1", "bayes & priors", { kind: "all", k: 5 });
    expect(fetchMock.mock.calls[0][0]).toBe("http://api.test/courses/c1/search?q=bayes+%26+priors&kind=all&k=5");
  });
});

describe("401 and 403 handling", () => {
  function authClient(
    statuses: number[],
    outcome: "retry" | "redirected" | "ignored",
  ) {
    let i = 0;
    const fetchMock = vi.fn(async () => {
      const s = statuses[Math.min(i++, statuses.length - 1)];
      return s === 200 ? jsonResponse([]) : jsonResponse({ detail: "Not authenticated" }, s);
    });
    let token = 0;
    const onUnauthorized = vi.fn(async () => outcome);
    const api = createApiClient({
      baseUrl: "http://api.test",
      fetch: fetchMock as unknown as typeof fetch,
      getAuthHeaders: async () => ({ Authorization: `Bearer t${token++}` }),
      onUnauthorized,
    });
    return { api, fetchMock, onUnauthorized };
  }

  it("refreshes and retries once with fresh headers", async () => {
    const { api, fetchMock, onUnauthorized } = authClient([401, 200], "retry");
    await expect(api.listCourses()).resolves.toEqual([]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onUnauthorized).toHaveBeenCalledWith({ attempt: 0, redirect: true });
    const headers = fetchMock.mock.calls.map((c) => ((c as unknown as FetchArgs)[1]!.headers as Record<string, string>).Authorization);
    expect(headers).toEqual(["Bearer t0", "Bearer t1"]);
  });

  it("asks for a redirect when the retry is still unauthorised, and never loops", async () => {
    const { api, fetchMock, onUnauthorized } = authClient([401, 401, 401], "retry");
    const err = await caught(api.listCourses());
    expect(err.status).toBe(401);
    expect(err.message).toBe("Not authenticated");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(onUnauthorized.mock.calls.map((c) => (c as unknown as [{ attempt: number }])[0].attempt)).toEqual([0, 1]);
  });

  it("passes noLoginRedirect through", async () => {
    const { api, onUnauthorized } = authClient([401], "ignored");
    await caught(api.listCourses({ noLoginRedirect: true }));
    expect(onUnauthorized).toHaveBeenCalledWith({ attempt: 0, redirect: false });
  });

  it("does not consult the auth handler for other errors", async () => {
    const { api, onUnauthorized } = authClient([403], "retry");
    const err = await caught(api.rebuildTopics("c1"));
    expect(err.status).toBe(403);
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("explains 403s as read-only access", () => {
    expect(errorMessage(new ApiError("http", 403, "x", undefined), "fb")).toBe(FORBIDDEN_MESSAGE);
    expect(errorMessage(new ApiError("http", 403, "x", { detail: "Demo courses are read-only" }), "fb")).toBe(
      "Demo courses are read-only",
    );
    expect(errorMessage(new ApiError("http", 404, "Not found."), "fb")).toBe("Not found.");
    expect(errorMessage(new Error("boom"), "fb")).toBe("fb");
  });
});
