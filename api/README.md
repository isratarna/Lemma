# Marginalia API

FastAPI backend for Marginalia. This slice covers the core app: create courses, upload PDFs,
serve them back, and store per-page left/right margin notes (typed text + ink strokes) with
autosave.

Stack: FastAPI, SQLAlchemy 2 (typed ORM), Alembic, Pydantic v2 + pydantic-settings, pypdf.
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

Configuration comes from environment variables or `api/.env` (see `.env.example`):

| Variable | Default |
|---|---|
| `DATABASE_URL` | `sqlite:///<api>/dev.db` |
| `STORAGE_DIR` | `<api>/storage` |
| `CORS_ORIGINS` | `["http://localhost:3000"]` |
| `MAX_UPLOAD_BYTES` | 50 MB |
| `MAX_JSON_BODY_BYTES` | 2 MB (every non-upload request body, incl. note autosave) |

## Checks

```bash
pytest           # temp SQLite DB + temp storage dir per test; schema built via the migrations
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

Shapes:

- Course `{id, title, created_at}`
- Document `{id, course_id, kind, filename, page_count, status: "uploaded", created_at}`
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
    models.py        User, Course, Document, MarginNote (+ UTCDateTime type)
    schemas.py       Pydantic request/response models (the API contract)
    deps.py          get_current_user (dev user), storage, owner-scoped lookups
    storage.py       Storage protocol + LocalStorage
    routers/         courses.py, documents.py, notes.py
  alembic/           env.py, versions/0001_initial_schema.py
  tests/             pytest suite
```

## Notes for later phases

- **Auth.** `deps.get_current_user` returns a single dev user (`dev@marginalia.local`), which
  is created on startup. Swap in Supabase JWT verification there. All queries are already
  scoped through `courses.user_id`.
- **Ingestion.** `documents.status` is a free string column, `"uploaded"` for now. Jobs can
  move it to e.g. `processing` / `ready` / `failed` without a migration. Widen the
  `DocumentStatus` literal in `schemas.py` when they do.
- **Storage.** Implement the `Storage` protocol for S3 or Supabase Storage. When
  `local_path()` returns `None`, the file route streams from `open()`; it could redirect to a
  signed URL instead.
- **Postgres.** Add a driver such as `psycopg[binary]` and set
  `DATABASE_URL=postgresql+psycopg://...`. The migration uses `sa.Uuid`, timestamptz and JSONB
  there.
- **Autosave ordering.** The upsert is last-write-wins. If debounced saves can arrive out of
  order, add a client revision or timestamp and reject stale writes.
