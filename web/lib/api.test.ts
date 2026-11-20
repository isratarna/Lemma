import { describe, expect, it, vi } from "vitest";
import { ApiError, createApiClient, messageFromBody } from "./api";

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
