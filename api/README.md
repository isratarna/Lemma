# Marginalia API

FastAPI backend for Marginalia. It covers the core app (create courses, upload PDFs, serve them
back, per-page left/right margin notes with autosave) and the ingestion pipeline + AI core:
per-page layout extraction, slide splitting for multi-slide pages, OCR for image-only
slides, hybrid search, course topic extraction, a DB-backed job queue and an AI usage ledger.

Stack: FastAPI, SQLAlchemy 2 (typed ORM), Alembic, Pydantic v2 + pydantic-settings, pypdf,
PyMuPDF (layout + rendering), the Anthropic SDK (Claude), an OpenAI-compatible client for free
and local models (Gemini, Groq, OpenRouter, GitHub Models, Ollama), Voyage AI embeddings
(optional).
SQLite for local dev; the schema is Postgres-compatible (UUID keys, timezone-aware timestamps,
JSON that becomes JSONB on Postgres) for production on Supabase.

## Setup

Requires Python 3.12+ (developed on 3.14.7). From `api/`:

```bash
python -m venv .venv
# Git Bash:     source .venv/Scripts/activate
# PowerShell:   .venv\Scripts\Activate.ps1
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements-dev.txt      # or requirements.txt for runtime only
alembic upgrade head                     # creates api/dev.db
uvicorn app.main:app --reload            # http://localhost:8000, docs at /docs
```

Without `ANTHROPIC_API_KEY` or `AI_BACKENDS` the app runs fully offline on `FakeLLM`
(deterministic placeholder topics, no OCR) and logs a loud warning at startup. With
`INLINE_JOBS=true` (the default) ingestion runs in the API process right after each upload, so no
worker is needed in dev.

### Free and local models (no Anthropic key)

`app/ai/openai_compat.py` talks to any OpenAI-compatible `/chat/completions` endpoint.

- **Dev on your laptop, free:** install [Ollama](https://ollama.com), run `ollama pull qwen2.5:7b`
  and `ollama pull qwen2.5:3b`, then set `AI_BACKENDS=ollama`.
- **Free launch tier:** set e.g. `AI_BACKENDS=gemini,groq,openrouter` with each backend's API key.
  The backends are tried in that order. When one is rate limited or down, the next one takes over.
  Only the last backend waits out a 429. Image prompts skip backends without vision.

Free-tier model names and limits change often. Check them before launch and override the preset
with `AI_BACKEND_MODELS`. These calls are recorded in the ledger with cost 0. Free tiers may use
prompts to improve their models, so tell users before their slides are sent to one.

### Worker (production, or `INLINE_JOBS=false`)

```bash
INLINE_JOBS=false uvicorn app.main:app     # the API only enqueues jobs
python -m app.worker                       # run one or more; Ctrl+C stops after the current job
python -m app.worker --once                # drain the queue and exit (handy for scripts)
```

The queue is the `jobs` table (no Redis/Celery; RQ doesn't run on Windows). Workers claim jobs
with `SELECT ... FOR UPDATE SKIP LOCKED` on Postgres and a conditional `UPDATE` on SQLite, so
several workers are safe. A claim takes a lease (`JOB_LEASE_SECONDS`); a crashed worker's job
is picked up again once its lease expires. Failures retry with exponential backoff
(`JOB_RETRY_BASE_SECONDS` x 2^(attempt-1)) up to `JOB_MAX_ATTEMPTS`, then the job is `failed`;
`POST /jobs/{id}/retry` re-queues it.

Configuration comes from environment variables or `api/.env` (see `.env.example`):

| Variable | Default |
|---|---|
| `DATABASE_URL` | `sqlite:///<api>/dev.db` |
| `STORAGE_DIR` | `<api>/storage` |
| `CORS_ORIGINS` | `["http://localhost:3000"]` |
| `MAX_UPLOAD_BYTES` | 50 MB |
| `MAX_JSON_BODY_BYTES` | 2 MB (every non-upload request body, incl. note autosave) |
| `ANTHROPIC_API_KEY` | unset. Enables Claude |
| `AI_PROVIDER` | unset: `claude` if `ANTHROPIC_API_KEY` is set, else `openai_compat` if `AI_BACKENDS` is set, else `fake` (with a warning). Values `claude`, `openai_compat`, `fake` |
| `AI_BACKENDS` | empty. Free/local backends in fallback order: `gemini`, `groq`, `openrouter`, `github`, `ollama` |
| `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY` / `GITHUB_TOKEN` | unset. A backend with no key is skipped (Ollama needs none) |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` |
| `AI_BACKEND_MODELS` | `{}`. JSON overrides per backend: `fast`, `smart`, `vision`, `base_url` |
| `AI_MODEL_SMART` / `AI_MODEL_FAST` | `claude-sonnet-5-5` / `claude-haiku-5-5` (tiers "smart" / "fast") |
| `AI_MAX_RETRIES` / `AI_TIMEOUT_SECONDS` | 4 / 120 (SDK retries with backoff on 429, 5xx, network errors) |
| `AI_SERVER_FALLBACKS` | `false`. `true` re-runs a declined Sonnet request on another model (off so eval numbers come from one model) |
| `VOYAGE_API_KEY` | unset. Enables Voyage AI embeddings |
| `EMBEDDER` | unset: `voyage` if `VOYAGE_API_KEY` is set, else `local` (hashed vectors, offline) |
| `VOYAGE_MODEL` | `voyage-3.5` (1024 dims) |
| `INLINE_JOBS` | `true`: run jobs in-process after the request. `false`: leave them to `python -m app.worker` |
| `JOB_MAX_ATTEMPTS` / `JOB_RETRY_BASE_SECONDS` / `JOB_LEASE_SECONDS` | 3 / 5 / 600 |
| `OCR_MIN_CHARS` / `OCR_DPI` | 12 / 150 (regions with less text that contain graphics are OCR'd) |

## Checks

```bash
pytest           # temp SQLite DB + storage per test; schema built via the migrations;
                 # always offline (FakeLLM, LocalEmbedder, INLINE_JOBS) even if keys are set
ruff check .
ruff format --check .
```

## API

All JSON. Errors use FastAPI's `{"detail": ...}` shape.

| Method | Path | Result |
|---|---|---|
| GET | `/health` | `{"status": "ok"}` |
| POST | `/courses` body `{"title"}` | `201` Course |
| GET | `/courses` | Course[] |
| GET | `/courses/{course_id}` | Course |
| POST | `/courses/{course_id}/documents` multipart `file`, `kind` (`slides`/`past_paper`) | `201` Document |
| GET | `/courses/{course_id}/documents` | Document[] |
| GET | `/documents/{document_id}` | Document |
| GET | `/documents/{document_id}/file` | PDF bytes (`application/pdf`, supports `Range`) |
| GET | `/documents/{document_id}/notes` | MarginNote[] (ordered by page, side) |
| PUT | `/documents/{document_id}/pages/{page}/notes/{side}` body `{"text", "strokes"}` | MarginNote (upsert) |
| POST | `/documents/{document_id}/ingest` | `202` Job (re-runs ingestion; returns the active job if one is queued or running) |
| GET | `/documents/{document_id}/slides` | Slide[] (ordered by `number`) |
| GET | `/jobs/{job_id}` | Job |
| POST | `/jobs/{job_id}/retry` | `202` Job (`409` unless the job is `failed`) |
| GET | `/courses/{course_id}/topics` | Topic[] (ordered by `order`) |
| POST | `/courses/{course_id}/topics/rebuild` | `202` Job |
| GET | `/courses/{course_id}/search?q=&k=10&kind=slides` | SearchHit[] (`kind`: `slides`, `past_paper` or `all`; `k` 1..50) |
| GET | `/courses/{course_id}/usage` | CourseUsage |

Shapes:

- Course `{id, title, created_at}`
- Document `{id, course_id, kind, filename, page_count, status, progress, error, slide_count,
  created_at}`. `status`: `uploaded` -> `processing` -> `ready` | `failed`; `progress` 0..1;
  `error` is the last ingestion error (kept while a retry is pending). The upload response is
  still `uploaded`; poll `GET /documents/{id}` until `ready` or `failed`.
- Job `{id, kind, status, progress, error, attempts, max_attempts, course_id, document_id,
  created_at, started_at, finished_at}`. `kind`: `ingest_document` | `rebuild_topics`;
  `status`: `queued` | `running` | `done` | `failed`.
- Slide `{id, document_id, page, index_on_page, bbox: [x0, y0, x1, y1], number, title, text,
  ocr_used}`. `bbox` is normalised 0..1 to the page (origin top-left); `[0, 0, 1, 1]` for a
  one-slide page. `number` is 1-based and sequential across the deck.
- Topic `{id, course_id, name, description, order, slide_ids}`
- SearchHit `{slide: Slide, score, snippet}`; score in 0..1 (hybrid BM25 + vector).
- CourseUsage `{course_id, total, by_purpose: [{purpose, ...}], by_model: [{model, ...}],
  processing: {<job kind>: {jobs, seconds}}}`, where `total` and each row have `{calls,
  cache_hits, input_tokens, output_tokens, cache_creation_input_tokens,
  cache_read_input_tokens, cost_usd, latency_ms}`. Purposes: `ocr`, `topics`, `embed`,
  `embed_query`, plus whatever other features record.
- Stroke `{points: [x, y, pressure][], color, size}`, with x/y normalised 0..1 to the pad
- MarginNote `{document_id, page, side, text, strokes, updated_at}`

Status codes:

- `404`: unknown ids, and other users' resources (they are never revealed).
- `415`: a non-PDF upload. Only `application/pdf` is accepted, or `application/octet-stream`
  with a `.pdf` name; the bytes must start with `%PDF-`. PPTX conversion comes later.
- `413`: an upload over 50 MB, or any other body over 2 MB.
- `422`: validation errors: a corrupt, encrypted or empty PDF, a bad `kind` or `side`, a page
  below 1 or above `page_count`, or a malformed stroke.

Stroke validation: points must be `[x, y, pressure]`. `[x, y]` is also accepted and stored
with pressure 0.5. Every value must be a finite number, and x, y and pressure are clamped to
0..1. Colour must be a CSS-like string of at most 64 characters, and size must be in (0, 200].
Caps per note: 5,000 strokes, 10,000 points per stroke and 100,000 characters of text.

## Layout

```
api/
  app/
    main.py          create_app(): CORS, lifespan (creates the dev user), routers
    config.py        Settings (pydantic-settings)
    db.py            engine/session factory, get_db dependency
    models.py        all ORM models (+ UTCDateTime type)
    schemas.py       Pydantic request/response models (the API contract)
    deps.py          get_current_user (dev user), storage, services, owner-scoped lookups
    storage.py       Storage protocol + LocalStorage
    services.py      Services container (settings, sessions, storage, LLM, embedder, vectors)
    worker.py        python -m app.worker
    ai/              base.py (LLM / Embedder protocols, Usage), factory.py (provider choice),
                     claude.py, openai_compat.py (free/local backends + fallback chain),
                     fake.py,
                     embeddings.py (Voyage, Local), tracking.py (ledger + result cache),
                     vectors.py (JSON / pgvector), search.py (BM25 + cosine), pricing.py
    ingest/          layout.py (blocks, slide regions), pipeline.py, ocr.py, chunking.py,
                     topics.py, jobs.py (job handlers)
    jobs/            queue.py (enqueue, dispatch, claim, execute), handlers.py
    routers/         courses.py, documents.py, notes.py, ingest.py
  alembic/           env.py, versions/
  tests/             pytest suite (pdfgen.py builds test PDFs with PyMuPDF)
```

## Data model (ingestion + AI)

| Table | What |
|---|---|
| `documents` | + `progress`, `error`, `slide_count` |
| `document_pages` | one row per PDF page: size, text, layout `blocks` (normalised bboxes + font size), `image_count`, `region_count`, `layout` (`page` / `frames` / `whitespace`), `ocr_used`. Past-paper question segmentation will work from these |
| `slides` | one per slide region (see Slide above) + `course_id`, `content_hash`. Upserted by `(document_id, number)`, so ids survive re-ingestion when the layout is unchanged |
| `chunks` | search units per slide (usually one): `text`, `embedding` (JSON floats), `embedding_model`. On Postgres with pgvector, 0002 also adds `embedding_vec vector` (not in the ORM) and search uses it |
| `topics`, `topic_slides` | course topics and their slides (`source`: `model` or `backfill`). A rebuild keeps the id of a topic whose name survives |
| `jobs` | the queue: `kind`, `payload`, `status`, `attempts`/`max_attempts`, `progress`, `error`, `run_after` (backoff), `locked_by`/`locked_until` (lease), owner + course/document ids |
| `llm_calls` | usage ledger: one row per model call (LLM or embeddings) with course/document/job, `purpose`, `model`, tokens incl. cache tokens, `cost_usd`, `latency_ms`, `cache_hit` |
| `llm_cache` | result cache keyed by sha256(model, system, prompt, schema) |

How ingestion works: upload -> `ingest_document` job -> per page, PyMuPDF text blocks, images
and drawings -> slide regions (drawn frames, else a regular whitespace grid, else the whole
page; past papers are never split) -> regions with under `OCR_MIN_CHARS` of text that contain
graphics are rendered to PNG and transcribed by the fast model (skipped when the LLM has no
vision, e.g. FakeLLM) -> chunks + embeddings -> document `ready` -> for slide decks, a
`rebuild_topics` job (one structured-output call on the smart model).

AI calls from other features should go through `app.ai.TrackedLLM(services.llm,
services.sessionmaker, purpose=..., course_id=...)`: the same `LLM` interface, plus a ledger
row per call and the content-hash cache. ClaudeLLM puts long `system` prompts (about 512
tokens or more) behind a prompt-cache breakpoint, so put the shared course context there and
the varying question in `prompt`.

## Notes for later phases

- **Auth.** `deps.get_current_user` returns a single dev user (`dev@marginalia.local`), which
  is created on startup. Swap in Supabase JWT verification there. All queries are already
  scoped through `courses.user_id`.
- **Slide splitting.** Grids are read row-major. Before relying on it for MIT 6.041, check
  slide order and count per page across all decks (`document_pages.layout` and
  `region_count` show what was detected).
- **Storage.** Implement the `Storage` protocol for S3 or Supabase Storage. When
  `local_path()` returns `None`, the file route streams from `open()`; it could redirect to a
  signed URL instead.
- **Postgres.** Add a driver such as `psycopg[binary]` and set
  `DATABASE_URL=postgresql+psycopg://...`. The migrations use `sa.Uuid`, timestamptz and JSONB
  there, and enable pgvector when the server offers it. The Postgres-only paths (SKIP LOCKED
  claims, pgvector search) are not covered by the SQLite test suite yet.
- **Autosave ordering.** The upsert is last-write-wins. If debounced saves can arrive out of
  order, add a client revision or timestamp and reject stale writes.
