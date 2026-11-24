# Lemma MCP server

Lets a student use their own Claude, Codex or Gemini CLI with Lemma. The assistant does the
writing and explaining; Lemma supplies the slides, the exam data and the deterministic checks
(coverage, answer verification, trends, the note checker). This is the "access model" in
[PLAN.md](../PLAN.md) section 8: the student's own subscription pays for the AI.

The server is a thin client over Lemma's HTTP API. It holds no data of its own, so every
tool is one or a few API calls.

- Built on the official MCP Python SDK, **`mcp==2.3.0`**. Version 2 renamed `FastMCP` to
  `MCPServer` (`from mcp.server.mcpserver import MCPServer`). Do not mix it with v1 code.
- Transports: **stdio** (the default, for hosts that launch it) and **streamable HTTP**.
- Python 3.12 or newer.

## Install

```bash
cd mcp
python -m venv .venv
.venv/Scripts/python -m pip install -e .        # Git Bash on Windows
# .venv/bin/python -m pip install -e .          # macOS / Linux
```

This installs the `lemma-mcp` command and `python -m lemma_mcp`. The snippets below use the
venv's Python by absolute path, so the host does not need your venv activated. Replace
`/abs/path/to/Lemma/mcp` with the real path (on Windows,
`E:\\path\\to\\Lemma\\mcp\\.venv\\Scripts\\python.exe`).

## Configure

| Variable | Default | Meaning |
|---|---|---|
| `LEMMA_API_URL` | `http://localhost:8000` | The Lemma API |
| `LEMMA_TOKEN` | none | A Supabase **access token**. Not needed while the API runs with `AUTH_MODE=dev` |
| `LEMMA_WEB_URL` | `http://localhost:3000` | The Lemma web app, used for slide deep links |
| `LEMMA_TIMEOUT` | 60 | Seconds for one HTTP request |
| `LEMMA_JOB_TIMEOUT` | 600 | How long a tool waits for a background job |
| `LEMMA_POLL_INTERVAL` | 2 | Seconds between job polls |

Supabase access tokens are short-lived (an hour by default), so a pasted `LEMMA_TOKEN` stops
working after that and tools answer with a 401 message that says so. Long-lived or automatic
sign-in is future work (see below).

Quick check without any host: `python -m lemma_mcp --version`, or run it and use the
[MCP Inspector](https://github.com/modelcontextprotocol/inspector).

## Add it to your assistant

Check each CLI's own docs if a flag has changed; these are the shapes that were current when
this was written.

### Claude Code

```bash
claude mcp add --transport stdio --scope user \
  --env LEMMA_API_URL=http://localhost:8000 \
  lemma -- /abs/path/to/Lemma/mcp/.venv/Scripts/python.exe -m lemma_mcp
# with a token:  --env LEMMA_TOKEN=eyJ...
claude mcp list
```

Over HTTP instead (start the server first, see below):

```bash
claude mcp add --transport http lemma http://127.0.0.1:8765/mcp
```

### Claude Desktop

Edit `claude_desktop_config.json` (Windows: `%APPDATA%\Claude\`, macOS:
`~/Library/Application Support/Claude/`), then restart Claude Desktop:

```json
{
  "mcpServers": {
    "lemma": {
      "command": "/abs/path/to/Lemma/mcp/.venv/Scripts/python.exe",
      "args": ["-m", "lemma_mcp"],
      "env": {
        "LEMMA_API_URL": "http://localhost:8000",
        "LEMMA_WEB_URL": "http://localhost:3000"
      }
    }
  }
}
```

### Codex CLI

In `~/.codex/config.toml`:

```toml
[mcp_servers.lemma]
command = "/abs/path/to/Lemma/mcp/.venv/Scripts/python.exe"
args = ["-m", "lemma_mcp"]
env = { LEMMA_API_URL = "http://localhost:8000" }
```

or `codex mcp add lemma --env LEMMA_API_URL=http://localhost:8000 -- /abs/path/.../python.exe -m lemma_mcp`.

### Gemini CLI

In `~/.gemini/settings.json` (or the project's `.gemini/settings.json`):

```json
{
  "mcpServers": {
    "lemma": {
      "command": "/abs/path/to/Lemma/mcp/.venv/Scripts/python.exe",
      "args": ["-m", "lemma_mcp"],
      "env": { "LEMMA_API_URL": "http://localhost:8000" }
    }
  }
}
```

### Streamable HTTP

```bash
python -m lemma_mcp --transport streamable-http --host 127.0.0.1 --port 8765
# MCP endpoint: http://127.0.0.1:8765/mcp
```

The HTTP server uses the one `LEMMA_TOKEN` it was started with, for every client that
connects. Run it for yourself, on localhost. Do not expose it to other people.

### Remote custom connectors (claude.ai, ChatGPT apps): future work

The chat apps' custom connectors can only reach an MCP server that is hosted on a public
HTTPS URL, and they sign in with **OAuth**. That needs two things this package does not have
yet: a hosted HTTP deployment, and an OAuth layer that turns the student's Lemma (Supabase)
login into a per-user token for each connection (the SDK has the building blocks:
`MCPServer(auth=..., token_verifier=...)`). Until then, use stdio or localhost HTTP with a CLI
host. Whether the Gemini app can use MCP servers at all is unverified: do not promise it.

## Tools

Slides are cited as `deck.pdf#12`, and every slide result carries a deep link
(`LEMMA_WEB_URL/documents/{id}?slide=12`) that opens the slide in the reader.

| Tool | What it does |
|---|---|
| `list_courses`, `create_course` | Courses |
| `list_documents`, `upload_document`, `get_document_status` | Upload a local `.pdf` or `.pptx` as `slides` or `past_paper`; waits for processing with progress messages |
| `get_job_status` | Follow a job a tool started and did not wait for |
| `list_slides`, `get_slide`, `search_course` | Read slides (full text and deep link) and search the course |
| `list_topics`, `generate_study_notes`, `get_study_notes`, `check_coverage` | Topics, cited study notes, and the proof of which slides they miss |
| `verify_answer` | Re-compute a numerical answer with code (**needs a backend endpoint, see below**) |
| `list_past_papers`, `get_questions`, `map_question_to_topics`, `past_paper_trends` | Exam data, topic mapping, trends and the prediction backtest |
| `build_quiz`, `get_quiz`, `submit_answer` | Past-paper-style quizzes, graded and fed into mastery |
| `set_exam_settings`, `get_study_plan`, `triage` | Day-by-day plan and "N hours left" ranking |
| `check_my_notes`, `get_note_feedback` | The note checker. Read-only: it never edits the student's notes |

Behaviours worth knowing:

- **Jobs.** `upload_document`, `generate_study_notes`, `build_quiz` and `check_my_notes` wait
  for their job by default and send MCP progress notifications. At `LEMMA_JOB_TIMEOUT` they
  return the job as still running (not an error) with its id; pass `wait=false` to skip waiting.
  A failed job is an error that carries the job's own message.
- **Errors.** Every failure reaches the assistant as plain text that says what to do: a bad id
  names the tool that lists valid ones, a 401 mentions `LEMMA_TOKEN`, an unreachable API names
  `LEMMA_API_URL`, and the demo course's read-only 403 is passed through.
- **Typed output.** Each tool declares an output schema, so hosts get structured results.
- `map_question_to_topics` with `text` ranks topics from a slide search and says it is
  approximate. With `question_id` it returns the stored mapping (manual labels win).
- `upload_document` reads a path on the machine that runs the server, accepts only `.pdf` and
  `.pptx`, and refuses files over 50 MB (the API's limit).

## Resources

| URI | Content |
|---|---|
| `lemma://courses` | The student's courses |
| `lemma://courses/{course_id}/topics` | Topic list with the slides behind each topic (Markdown) |
| `lemma://courses/{course_id}/study-notes` | The study notes with linked citations and the coverage gaps (Markdown) |

## Backend endpoint needed: `verify_answer`

The API has no endpoint that checks an arbitrary answer: the verifier only runs on reference
answers (`POST /courses/{id}/answers`) and quiz attempts. `verify_answer` calls this proposed
route, and until it exists the tool replies that the API does not support it yet:

```
POST /courses/{course_id}/verify-answer
{ "question": str (1..4000), "answer": str (1..2000), "context": str | null,
  "independent_check": bool = false }
-> 200 { "verdict": "agrees" | "disagrees" | "unverifiable",
         "reason": str | null, "computed": str | null, "corrected_answer": str | null,
         "solutions_agree": bool | null, "duration_ms": int | null }
```

It stores nothing, so it should be allowed on demo courses (`get_owned_course(..., write=False)`).
A reference implementation on top of the existing helpers (not applied; it belongs in
`api/app/routers/papers.py` plus a schema):

```python
@router.post("/courses/{course_id}/verify-answer")
def verify_answer_endpoint(
    course_id: uuid.UUID,
    body: schemas.VerifyRequest,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
) -> schemas.VerifyResult:
    course = get_owned_course(db, user, course_id, write=False)
    context = body.context
    if context is None:  # ground it in the course, like reference answers are
        context = answers.context_text(
            answers.retrieve(services, course.id, body.question[:1500], 6)
        )
    out = verify_final(
        services,
        course_id=course.id,
        question=body.question,
        final_answer=body.answer,
        context=context,
        independent_check=body.independent_check,
    )
    detail = out.detail or {}
    return schemas.VerifyResult(
        verdict=out.verdict or "unverifiable",  # None: verifier off, or prose answer
        reason=out.reason,
        computed=out.computed,
        corrected_answer=out.corrected,
        solutions_agree=detail.get("solutions_agree"),
        duration_ms=detail.get("duration_ms"),
    )
```

## Development

```bash
cd mcp
python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"
.venv/Scripts/python -m pytest        # in-process MCP client against a mocked API; no network
.venv/Scripts/python -m ruff check . && .venv/Scripts/python -m ruff format --check .
```

The tests connect an in-process `mcp.Client` to the server, with the HTTP API replaced by
`httpx2.MockTransport` (`tests/fakeapi.py`, which uses the real response shapes from
`api/app/schemas.py`). Two tests start `python -m lemma_mcp` as a subprocess to check the
stdio and streamable HTTP transports; they only list tools, so they need no API.
