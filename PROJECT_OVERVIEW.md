# Lemma (PrepHelp) — Project Overview & Roadmap

**Lemma** is an AI-assisted, verification-first exam revision platform for university students (especially in quantitative, slide-heavy courses such as mathematics, engineering, science, and economics). Students upload lecture slide decks and past exam papers; Lemma turns them into slide-cited study notes with deterministic coverage proofs, plain-language explanation decks, past-paper topic trend analytics, code-verified numerical answers, adaptive quizzes, spaced-repetition mistake cards, day-by-day study plans, and read-only AI feedback on the student's own typed or handwritten margin notes.

> **Reality check from the codebase:** While [README.md](README.md) still describes several features as backend-only or planned, the actual codebase—including the FastAPI backend (`api/`), Next.js frontend (`web/`), MCP server (`mcp/`), evaluation harness (`eval/`), and deployment config—has implemented almost all planned product features through migration `0007` (`explanations`). However, AI features have only been exercised offline against the built-in `FakeLLM` and `LocalEmbedder`; real-model evaluation, cloud deployment, and several candidate features in [IDEAS.md](IDEAS.md) remain ahead.

---

## 1. Core Value Proposition & Differentiators

Generic AI study tools summarise selectively, hallucinate math, and overwrite user notes. Lemma is built around five strict guarantees enforced in code rather than by prompting alone:

1. **Guaranteed slide coverage (`app/notes/coverage.py`):** Every slide with text is tracked using set arithmetic. Every note point or explanation slide without a valid in-batch slide reference is dropped, unmentioned slides get a gap pass, and every slide ends up classified as `cited`, `skipped` (with an explicit reason), `no_text`, or `missing`.
2. **Slide-level grounding:** Every generated note bullet, explanation slide, past-paper topic mapping, reference answer, and note-checker finding links back to exact slide UUIDs (and deep-links directly to `/documents/{id}?slide=N`).
3. **Code-verified numerical answers (`app/verifier/`):** Numerical and symbolic answers are re-computed by LLM-generated Python scripts executed in an isolated sandbox (`numpy`, `scipy`, `sympy`, `mpmath`), where the code-writing model **never sees the candidate answer**. Disagreements flag slide errata and override reference answers used for quiz grading.
4. **Read-only AI note checker (`app/notecheck/`):** Typed and handwritten (ink) margin notes are checked against the slide content and course search neighbours. Feedback is stored separately in `note_feedback`; the checker **never** edits `margin_notes`.
5. **Exam-aware learning loop (`app/papers/`, `app/learning/`, `app/study/`):** Past papers are segmented into hierarchical questions, mapped to course topics, analysed for recency-weighted frequency/trend/prediction, and combined with Bayesian Knowledge Tracing (BKT) and FSRS-6 spaced repetition to drive adaptive quizzes, mistake banks, triage ("N hours left"), and day-by-day exam plans.

---

## 2. System Architecture & Tech Stack

| Layer | Technology & Key Modules |
|---|---|
| **Frontend** (`web/`) | Next.js 16 (`16.4.6`), React 19 (`19.3.0`), TypeScript, Tailwind CSS 4, `pdfjs-dist` (lazy virtualised rendering + range requests), `perfect-freehand` (pressure-aware ink), KaTeX (`katex`), `@supabase/supabase-js`. |
| **Backend API** (`api/`) | FastAPI, Pydantic v2 + `pydantic-settings`, SQLAlchemy 2 (portable ORM), Alembic (migrations `0001`–`0007`), PyMuPDF (`pymupdf`), `pypdf`, `python-pptx`, `fsrs`, `sympy`/`numpy`/`scipy`. |
| **Job Queue** (`api/app/jobs/`) | Database-backed `jobs` table (no Redis/Celery). Supports `INLINE_JOBS=true` in dev or standalone workers (`python -m app.worker`) using `SELECT ... FOR UPDATE SKIP LOCKED` on Postgres and conditional updates on SQLite, with leases and exponential backoff retries. |
| **Database & Search** | SQLite (`api/dev.db`) in local dev; PostgreSQL 17 + `pgvector` (via Supabase) in production. Hybrid search (`app/ai/search.py`) combining BM25 keyword scoring and cosine vector similarity (`app/ai/vectors.py`). |
| **AI & Embeddings** (`api/app/ai/`) | Provider factory choosing **Claude** (`anthropic`, Sonnet + Haiku with prompt caching), **OpenAI-compatible fallback chain** (`gemini`, `groq`, `openrouter`, `github`, `ollama`), or offline **`FakeLLM`**. Embeddings use **Voyage AI** (`voyage-3.5`) or offline **`LocalEmbedder`**. All calls pass through `TrackedLLM`, logging tokens, latency, and USD cost to `llm_calls` and caching results by SHA-256 content hash in `llm_cache`. |
| **Code Verifier Sandbox** (`api/app/verifier/sandbox/`) | `LocalSubprocessSandbox` (stdlib audit hooks + POSIX rlimits) for dev; `DockerSandbox` (`api/sandbox/Dockerfile` with `python:3.14.7-slim` + pinned `numpy`/`scipy`/`sympy`/`mpmath`, `--network none --read-only --cap-drop ALL --user nobody`, optional gVisor `runsc`) for production. |
| **MCP Server** (`mcp/`) | Python MCP SDK (`mcp==2.3.0`, `MCPServer`), thin HTTP client over the Lemma API supporting `stdio` and `streamable-http`, exposing **26 tools** and **3 Markdown resources**. |
| **Evaluation Harness** (`eval/`) | In-process Python evaluation runner (`python -m eval.run`) measuring 9 stages (including ablations and a plain-chat baseline) and emitting `report.md`, `report.json`, and blind `citations.csv`. |
| **Deployment & CI** | Vercel (`web/`), Fly.io (`api/fly.toml` with `web` + `worker` process groups and `alembic upgrade head` release command), Supabase (Auth JWKS, Postgres+pgvector, private Storage bucket), `docker-compose.yml` for local full stack, and `.github/workflows/ci.yml` (`api`, `api-postgres` with LibreOffice, `web`). |

---

## 3. What the Project Currently Does (Implemented Behaviour)

### 3.1 Courses, Auth, Public Demo & File Ingestion
- **Auth & Access Control (`api/app/auth/`, `api/app/deps.py`, `web/lib/auth.ts`):**
  - `AUTH_MODE=dev` uses a single local dev user (`dev@lemma.local`); `AUTH_MODE=supabase` verifies Supabase JWTs via JWKS (RS256/ES256/EdDSA) or legacy HS256 secret and upserts users by `sub`.
  - `ENVIRONMENT=production` refuses to start with `AUTH_MODE=dev` or SQLite.
  - `DEMO_COURSE_IDS` exposes read-only public demo courses (even to anonymous visitors via `GET /me`), returning `403` on any course mutation while still allowing signed-in visitors personal quiz attempts, review cards, and exam settings.
- **Document Upload & Conversion (`api/app/routers/documents.py`, `api/app/ingest/pptx.py`):**
  - Accepts PDFs and `.pptx` presentations (up to 50 MB). `.pptx` files are converted to PDF asynchronously via headless LibreOffice (`soffice`).
- **Layout-Aware Slide Ingestion (`api/app/ingest/`):**
  - `layout.py` analyses each PDF page: detects drawn multi-slide frames (`frames`), whitespace XY-projection grids (`whitespace`), or falls back to single-slide pages (`page`). Past papers are never split.
  - Slide regions with fewer than `OCR_MIN_CHARS` (12) characters and overlapping graphics are rendered to PNG and transcribed via the fast vision model (`ocr.py`).
  - Slides are chunked (`chunking.py`), embedded, indexed, and grouped into course-wide **Topics** in teaching order (`topics.py`, preserving topic IDs across rebuilds and backfilling any omitted slides).

### 3.2 Interactive PDF Reader & Margin Notes
- **Reader (`web/components/reader/`):**
  - Virtualised page list using `pdfjs-dist` with HTTP Range support (`FileResponse` locally), zoom anchoring, page jump, and `?slide=N` deep-link scrolling/flashing for multi-slide grids.
  - Responsive left and right **Margin Pads** (`MarginPad.tsx`, `InkCanvas.tsx`) supporting both typed text and pressure-sensitive freehand ink (`perfect-freehand`, stored as normalised `[x, y, pressure]` point arrays).
  - Debounced `AutosaveQueue` (`web/lib/autosave.ts`) with exponential retry/backoff, online recovery, `fetch` keepalive flushing on navigation/unload, and read-only protection if initial note loading fails.

### 3.3 Grounded Study Notes & Plain-Language Explanation Decks
- **Study Notes (`api/app/notes/`, `web/components/course/StudyNotesSection.tsx`, `CoverageSection.tsx`):**
  - Generates per-topic revision bullets citing exact slides, followed by a single gap pass for any uncited slides.
  - `GET /courses/{id}/coverage` computes live coverage buckets (`cited`, `skipped`, `no_text`, `missing`) and drops invalid citations.
- **Slide Explanations (`api/app/explain/`, `web/components/course/ExplainSection.tsx`, `web/components/explain/ExplanationViewer.tsx`):**
  - Re-explains a slide deck grouped by topic in one of 5 styles (`simple`, `detailed`, `exam`, `beginner`, `custom` with prompt-injection-safe `<student_request>` framing).
  - Runs two accuracy checks per batch: deterministic formula matching against cited slides (`formula_issues`) and a second AI review pass (`explain_review`) flagging contradictions or unsupported claims.
  - Renders outputs to **PDF** (always, stored as a `Document` of kind `explanation` so margin pads and note checking work on it directly), **HTML**, and **PPTX**.
  - `ExplanationViewer.tsx` displays original slides and explanation slides side by side, each with its own autosaved typed/ink margin pad.

### 3.4 AI Note Checker
- **Backend (`api/app/notecheck/`) & Reader UI (`web/components/reader/NoteCheckerBar.tsx`, `FeedbackPanel.tsx`):**
  - `POST /documents/{id}/note-check` checks non-empty pads against the page's slides plus hybrid-search course neighbours (`NOTECHECK_NEIGHBOURS=6`).
  - Ink strokes are rendered via PyMuPDF and transcribed by the fast vision model (`ink.py`) with a prompt explicitly supporting **mixed Bangla (Bengali script) and English** without translating or romanising, cached by stroke hash.
  - Findings (`ok` / `issue` / `uncertain`, severity `error` / `warning` / `info`) are grounded in code (must cite a prompt slide and quote the typed note or `[ink]`), marked `stale: true` when the pad hash changes, dismissible via `PATCH /note-feedback/{id}`, and every new `error` creates a deduplicated spaced-repetition card in the mistake bank.

### 3.5 Past-Paper Intelligence, Verifier & Slide Errata
- **Segmentation & Metadata (`api/app/papers/segment.py`, `meta.py`):**
  - Smart LLM segments papers into hierarchical questions/sub-questions (`3(b)(ii)`), marks, page numbers, and figure flags, checked against a word-bigram grounding threshold (`GROUNDING_MIN=0.5`); falls back to a regex segmenter (`heuristic_segment`) if grounding fails or `FakeLLM` is active.
  - Extracts/guesses year, term, and exam type; manual edits (`edited=True`) are preserved across re-segmentation.
- **Topic Mapping & Evaluation (`api/app/papers/mapping.py`, `labels.py`, `eval.py`):**
  - Hybrid slide search votes on candidate topics, then the fast model picks up to 3 topics with confidence and supporting slides. Manual labels (`source="manual"`) override auto labels while preserving auto rows for evaluation.
  - Supports JSON label export/import and `GET /courses/{id}/mapping-eval` (accuracy, Jaccard, micro/macro precision/recall/F1).
- **Reference Answers & Answer Verifier (`api/app/papers/answers.py`, `verifying.py`, `api/app/verifier/`):**
  - Retrieves top slides, drafts worked reference answers + short `final_answer`, and optionally verifies numeric/symbolic answers in the Python sandbox (with retry on traceback and optional independent second-method check).
  - `POST /courses/{id}/verify-answer` exposes ad-hoc answer checking (usable on demo courses as well).
- **Slide Errata (`api/app/papers/errata.py`, `api/app/verifier/slides.py`):**
  - `POST /documents/{id}/check-slides` extracts worked numerical claims from slides, runs each with `independent_check=True`, stores disputes in `slide_issues`, and exports open errata as JSON or Markdown (`GET /courses/{id}/errata?format=markdown`).
- **Trends & Backtest (`api/app/papers/trends.py`, `api/app/learning/trends.py`):**
  - Computes per-topic frequency, marks share, recency-weighted `trend_score` (exponential decay, half-life 3 sittings), linear slope (`rising`/`falling`/`steady`), `predict_score`, and a rolling / leave-one-out next-exam prediction backtest against most-frequent and random baselines.

### 3.6 Adaptive Quizzes, Learner Model & Study Planning
- **Quizzes (`api/app/quiz/`):**
  - Builds quizzes up to 30 items in `past_paper`, `generated`, or `mixed` mode, prioritising unattempted/weakest/highest-weight topics.
  - Numeric items are graded via `compare_answers` (handling fractions, percentages, scientific notation, LaTeX, units, symbolic expressions, lists, multi-part answers, and rounding tolerance), falling back to LLM rubric grading (`grade.py`) with partial credit `0..1`.
  - Grading appends to `attempts`, updates BKT topic mastery (`topic_knowledge`), and creates a mistake-bank card if `credit < 0.5`.
- **Learner Engine & Planning (`api/app/learning/`, `api/app/study/`):**
  - **BKT (`bkt.py`):** 4-parameter Bayesian Knowledge Tracing with virtual-evidence partial credit and MAP EM fitting (`fit_bkt`).
  - **FSRS-6 (`srs.py`):** Deterministic spaced repetition via `py-fsrs` (`Again`/`Hard`/`Good`/`Easy`), capping due dates at the start of exam day.
  - **Study Planner (`planner.py`, `gain.py`):** Concave diminishing-returns gain model allocating daily SRS reviews (capped at 40% / min 20 min), 1/3/7-day spaced recaps, and interleaved 45-min learning blocks respecting topic prerequisites, stopping at 95% mastery, and scheduling a 50%-capacity light review day before the exam.
  - **Triage (`triage.py`):** Ranks topics or individual slides by expected marks per hour for tight deadlines ("N days, H hours left") with an explicit cut-off line.

### 3.7 MCP Server, Demo Seeder & Evaluation Harness
- **MCP Server (`mcp/lemma_mcp/`):** Exposes 26 tools (courses, documents, jobs, slides, search, topics, notes, coverage, `verify_answer`, papers, questions, topic mapping, trends, quizzes, exam settings, study plan, triage, note checker) and 3 resources (`lemma://courses`, `lemma://courses/{id}/topics`, `lemma://courses/{id}/study-notes`). Note: `mcp/README.md` still contains an outdated note saying `verify_answer` needs a backend endpoint, even though `POST /courses/{course_id}/verify-answer` is now implemented in `api/app/routers/papers.py`.
- **Demo Seeder (`api/scripts/seed_demo.py`):** Downloads MIT OCW 6.041 Fall 2010 (25 decks + 9 exams) or 18.05 Spring 2022 (27 decks + 3 exams) at runtime, uploads them via the API, and records CC BY-NC-SA 4.0 attribution in `course.description`.
- **Evaluation Harness (`eval/`):** Runs 9 stages (`overview`, `coverage`, `mapping`, `backtest`, `ocr`, `baseline`, `answers`, `citations`, `cost`), including a 2x2 RAG × Verifier ablation and a full-context `plain_chat` baseline, plus `--fixture` offline mode and `--score-citations` for blind human citation judging.

---

## 4. Known Gaps & Wiring Caveats in the Current Codebase

Based on direct inspection of the code alongside [STATUS.md](STATUS.md) and [docs/DEPLOY.md](docs/DEPLOY.md):

1. **Storage wiring in `api/app/main.py`:** `api/app/main.py` line 62 still sets `app.state.storage = LocalStorage(settings.storage_dir)` directly instead of calling `make_storage(settings)` from `app.storage_supabase` (unlike `app.services.build_services`). Before deploying with `STORAGE_BACKEND=supabase`, `main.py` must be updated so the API and worker share Supabase Storage.
2. **Untested against real LLMs & production infra:** All tests and the 25-step browser E2E run (`web/e2e/run.mjs`) have only used `FakeLLM`, `LocalEmbedder`, SQLite, and local storage. Postgres+pgvector paths (`SKIP LOCKED`, `embedding_vec`), Supabase Auth/Storage, LibreOffice `.pptx` conversion in CI, Docker verifier sandboxing, and real-model output quality (MIT 6.041 multi-slide splitting, OCR, Bangla+English ink transcription, note checking, grading) have not yet been run live.
3. **Minor UI / doc omissions:**
   - The frontend study-plan form (`web/components/course/PlanSection.tsx`) has no UI controls yet for per-day study hour overrides (`day_overrides`, supported by the backend).
   - No React component unit tests exist (covered via `lib/*.test.ts` Vitest tests and Playwright `web/e2e/run.mjs`).
   - `LocalSubprocessSandbox` on Windows has no memory or CPU limits (production must use the isolated Docker/gVisor sandbox host).
   - Stale documentation notes: `README.md` status table lags behind `STATUS.md`; `STATUS.md` lists head migration `0006` while `0007_explanations.py` is already present; `mcp/README.md` and `api/scripts/README.md` still mention missing endpoints/fields that have since been added.

---

## 5. What the Project Plans to Do

### 5.1 Immediate Pre-Launch & Evaluation Plan ([STATUS.md](STATUS.md), [PLAN.md](PLAN.md), [docs/DEPLOY.md](docs/DEPLOY.md))
1. **Fix pre-deploy storage wiring & run CI:** Update `api/app/main.py` to use `make_storage(settings)` and run GitHub Actions CI (including the `api-postgres` pgvector + LibreOffice job).
2. **Provision accounts & infrastructure:** Configure Anthropic (`ANTHROPIC_API_KEY`) and optional Voyage AI (`VOYAGE_API_KEY`) keys, Supabase (Auth, Postgres+pgvector, private `documents` bucket), Vercel (`web/`), Fly.io (`api/` web + worker), and an isolated remote Docker/gVisor VM for the verifier sandbox.
3. **Seed the public demo course:** Run `api/scripts/seed_demo.py` for MIT 6.041 (and/or 18.05), validate multi-slide splitting, OCR, and errata/verifier badges in the browser, and lock it via `DEMO_COURSE_IDS`.
4. **Collect hand-labelled evaluation data & measure real numbers:**
   - Hand-label ~150 past-paper questions (`--labels`), numerical gold answers (`--gold`), OCR ground truth (`--ocr-gt`), and blind citation judgements (`citations.csv`).
   - Run `eval/run.py` against real models to produce measured results for Lemma vs. plain ChatGPT/Claude and verifier-on vs. verifier-off ablations.
5. **Portfolio & launch deliverables:** Complete the launch checklist in `docs/DEPLOY.md`, check "Lemma" name/domain availability, fill in the `Proof` table in `README.md`, record a 2-minute demo video, and publish a technical blog post / optional workshop paper on the verifier ablation and topic-prediction backtest.

### 5.2 Longer-Term Roadmap & Stretch Goals ([PLAN.md](PLAN.md), [mcp/README.md](mcp/README.md))
- **Remote Hosted MCP Connectors:** Add public HTTPS deployment and an OAuth layer wrapping Supabase Auth (`MCPServer(auth=..., token_verifier=...)`) so students can connect `claude.ai` or ChatGPT web/mobile directly rather than only local stdio/HTTP CLI hosts.
- **Bangla + English Handwriting OCR Evaluation & Tuning:** Benchmark and improve mixed Bengali/English handwriting transcription CER on margin ink.
- **Access & Pricing Tiers:** Launch a Free tier (capped courses on free API chains `gemini,groq,openrouter` or BYO AI via MCP) and an optional Paid hosted tier using Claude without setup.

### 5.3 Candidate Features Under Review ([IDEAS.md](IDEAS.md))
The following ideas are documented in `IDEAS.md` for post-core evaluation (not yet committed to `PLAN.md`):
- **Study & Exam Features:** Marking-scheme formatted answers (method/answer/units); handwritten practice-answer grading from photos; verified one-page formula sheet; "Not sure" tags on margin notes to prioritise note-checker attention; prerequisite topic knowledge graph; printable PDF revision pack; searchable OCR'd handwriting.
- **Multimodal Margin Notes:**
  - *Image attachments:* Upload/drag/paste/camera-capture whiteboard or textbook photos into margin pads, annotate with ink, compress to WebP, and OCR in the background.
  - *Voice notes:* Slide-anchored Opus/WebM recordings with playable chips, topic revision playlists, and background Whisper transcription for search and note checking.
  - *Code-switched Voice Dictation (Bangla + English):* Browser Web Speech API v1, followed by a thesis-grade v2 streaming Whisper model fine-tuned on Bangla–English code-mixed speech with course vocabulary biasing (measured by WER).
- **Platform, Scale & Safety:** One-click "Delete my data" button; Bring-Your-Own-Key (BYOK) in the web app; shared course processing keyed by slide-deck content hash to cut multi-student LLM costs; ready-made Open Course Packs (MIT OCW); Lecturer/TA edition showing anonymised class-wide struggle topics; local-only privacy mode; automated CI eval suite and small classmate user study.
