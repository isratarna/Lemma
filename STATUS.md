# Build status

Last updated: 24 November 2026. Branch: `core-app-slice`.

This file tracks what has been built against [PLAN.md](PLAN.md) and what is left. **All planned features are built.** What remains needs accounts, keys or hand-labelled data that only you can provide (see "Needs you").

Everything runs locally and offline. With no API key, a built-in fake AI model stands in, so AI output (notes, topics, OCR, grading, note checks) is placeholder text until a real key is added. **Nothing has been run against a real AI model yet.**

## Summary

| Area | State |
|---|---|
| Week 0: research and spec | Done |
| Weeks 1–3: core app (upload, reader, margin pads, autosave, login) | Done |
| Weeks 3–5: ingestion, notes with citations, coverage checker | Done |
| Explain slides: easier-language explanation decks (PDF, HTML, PowerPoint), checked against the slides, shown side by side with note pads | Done (tested with the fake AI only) |
| Weeks 5–7: past-paper intelligence and answer checker | Done |
| Weeks 7–9: learner model, quizzes, review cards, study plan, triage | Done |
| Weeks 9–10: AI note checker | Done |
| Weeks 10–12: evaluation harness | Built. Real numbers need an API key and labelled data |
| Weeks 10–12: write-up, demo video, blog post | Not started (needs real numbers first) |
| Stretch: MCP server | Done (local, stdio and HTTP). Remote connector with OAuth is future work |
| Deployment and CI | Config written. Never deployed; CI runs only on PRs and `main`, so it hasn't run yet |

## Checks at the last commit

| Check | Result |
|---|---|
| Backend tests (`api/`) | 531 passed, 8 skipped (the skips need Docker, Linux, LibreOffice or Postgres) |
| Backend lint and format | Clean |
| Database migrations | Single head (`0006`) |
| Demo seed tests (`api/scripts/`) | 25 passed |
| Evaluation harness tests (`eval/`) | 61 passed |
| MCP server tests (`mcp/`) | 64 passed, lint clean |
| Frontend unit tests (`web/`) | 201 passed; lint and type check clean |
| Frontend production build | Passes |
| End-to-end browser test (`web/e2e/`) | 25 of 25 steps passed against the real backend on 24 November. That run came before the last three small backend additions (course description, single-slide route, verify-answer route), which have their own tests |

## What's built

### Research (`docs/research/`)
- **Competitor table:** NotebookLM (now Gemini Notebook), Knowt, MarginNote, RemNote, Quizlet, Goodnotes and others. No tool links past papers back to slides, proves coverage, or checks a student's notes without editing them.
- **Public demo course:** MIT 6.041 Probabilistic Systems Analysis, licensed CC BY-NC-SA.

### Backend (`api/`)
FastAPI, SQLAlchemy and Alembic, on SQLite locally and Postgres in production.

- **Courses and documents:**
  - PDF and PowerPoint upload; PowerPoint is converted with LibreOffice in the background.
  - PDF serving with partial loading.
  - A course description, used for the demo course's licence credit.
- **Margin notes:** typed text and ink strokes, with autosave.
- **Ingestion** (`app/ingest`):
  - text per page, with pages holding several slides split into single slides;
  - image-only slides go through OCR with the AI's vision;
  - a topic list per course, and combined keyword and meaning-based search;
  - jobs run from a database queue, either inside the API or in a separate worker process.
- **AI layer** (`app/ai`):
  - Claude (Sonnet and Haiku), free or local OpenAI-compatible models tried in order, and an offline fake model.
  - Every call is logged with its tokens, cost and time, and repeat calls come from a cache.
- **Study notes and coverage** (`app/notes`): every point cites its slide, and a report proves no slide was skipped.
- **Slide explanations** (`app/explain`):
  - the AI re-explains one slide file in easier language, grouped by topic, in the style the student picks (simple, detailed, exam-focused, beginner, or their own instructions);
  - every explanation slide cites the slides it explains; coverage uses the study-notes checker, with a gap pass;
  - accuracy: quoted formulas must appear on the cited slides (checked in code), and an AI review flags anything the slides don't support;
  - output as PDF (always), HTML and PowerPoint; the PDF is stored as a document of kind `explanation`, so margin pads and the note checker work on it.
- **Answer checker** (`app/verifier`):
  - re-computes numerical answers with code in a sandbox, and handles many answer formats;
  - flags numerical errors on slides;
  - `POST /courses/{id}/verify-answer` checks any question and answer pair.
- **Past papers** (`app/papers`):
  - splitting papers into questions, mapping them to topics, and manual corrections;
  - reference answers checked by the answer checker, which can be switched on and off for the comparison;
  - trends, the next-exam backtest, and the slide errata list.
- **Quizzes** (`app/quiz`): built from real and generated questions. Numbers are graded by the answer checker and free text by the AI with partial credit. Grading updates topic knowledge and creates mistake cards.
- **Study** (`app/study`, `app/learning`): knowledge tracking (BKT), FSRS review cards, exam settings, a day-by-day study plan with reasons, triage mode and a mastery overview.
- **AI note checker** (`app/notecheck`):
  - checks typed notes and handwriting (vision OCR, mixed Bangla and English) against the slides;
  - every finding quotes the student and cites a slide;
  - findings go stale when the note changes, can be dismissed, and errors become review cards;
  - a test confirms the notes themselves are never modified.
- **Login** (`app/auth`): Supabase tokens, or a single dev user locally. Demo courses can be read by anyone and edited by no one.

### Frontend (`web/`)
- **Reader:** lazy PDF pages with left and right margin pads (typed or ink, eraser, undo, zoom, autosave with offline retry), slide outlines, and `?slide=N` links.
- **Note checker in the reader:** shown in a separate panel under each pad, never inside it.
- **Course workspace** (plain-language labels, each with a one-line hint in the sidebar):
  - **Your course:** Files (your files listed first, grouped into lecture slides and past papers, each group with its own Add button; "What you can do next" shortcuts; a small upload box at the bottom, or a large one in an empty course).
  - **Learn:** Explain slides (pick a file, a style and formats; downloads; a side-by-side view of each original slide and its explanation, each with its own typed or handwritten note pad), Topics and Study notes, both opened chapter by chapter (one folder per slide deck); "Check every slide" (coverage) is reached from Study notes; Slide mistakes (errata).
  - **Exams:** Past papers (questions, topics, answers marked Verified / Disagrees / Unverifiable), Exam trends (charts, likely-next-exam ranking, backtest).
  - **Practise:** Quiz (topics grouped by chapter; topic pages link straight to a quiz), Review mistakes (keyboard grading), Study plan (day by day, "Short on time", "My progress").
  - **Search:** a pop-up from the icon next to the course title (or press `/`), not a separate page.
  - AI usage is collapsed at the bottom of the sidebar.
- **Accounts:** Supabase login page, account menu, and a demo-course banner with the MIT licence credit.
- **Layout:** light and dark mode, and phone widths.

### MCP server (`mcp/`)
- Lets Claude Code, Claude Desktop, Codex or Gemini CLI use Lemma. It's a thin client over the API.
- 26 tools: courses, documents, slides, search, topics, study notes, coverage, verify answer, past papers, trends, quizzes, plan, triage and note checks.
- Resources and progress messages for long jobs.
- Setup snippets for each client are in `mcp/README.md`. Check the CLI flags against each tool's current docs.

### Evaluation harness (`eval/`)
- `python -m eval.run --course <id> ...` writes a Markdown and JSON report covering every metric in PLAN.md section 5:
  - coverage and topic-mapping accuracy and F1;
  - answer correctness with the answer checker on and off, with and without retrieval;
  - citation precision (a blind CSV you judge, then re-score);
  - OCR error rate, cost and time per course, and the next-exam backtest;
  - **the plain ChatGPT/Claude baseline**, scored the same way.
- `--fixture` runs it end to end on a synthetic course. Those numbers only prove the harness works.

### Demo seed (`api/scripts/seed_demo.py`)
- Downloads the MIT 6.041 (or 18.05) slides and exams from OCW at run time, uploads them through the API, and stores the licence credit on the course.
- Prints the id to put in `DEMO_COURSE_IDS`.
- `--dry-run` lists the URLs. All 68 resolved on 24 November. No real seed has been run yet.

### Deployment (`api/Dockerfile`, `api/fly.toml`, `docker-compose.yml`, `docs/DEPLOY.md`, `.github/workflows/ci.yml`)
- **Containers and hosting:**
  - one image for the web and worker processes, with LibreOffice and Bengali fonts, run as a non-root user;
  - Fly.io config with web and worker processes;
  - docker-compose for a full local stack with Postgres and pgvector;
  - the frontend on Vercel.
- **`docs/DEPLOY.md`:** step-by-step setup, every setting, the accounts needed, cost, and a launch checklist.
- **CI:** backend tests on SQLite and on Postgres, plus frontend lint, type check, tests and build. It runs on pull requests and on pushes to `main`.

## Left to do

### Needs you (can't be done in code)
1. **An Anthropic API key** (`ANTHROPIC_API_KEY`). Until then, every AI feature runs on the fake model. A Voyage key would improve search.
2. **A Supabase project** for login, the Postgres database and file storage.
3. **Hosting:**
   - Vercel for `web/`, and Fly.io for `api/` (follow `docs/DEPLOY.md`).
   - The answer checker's sandbox needs a separate Docker host or gVisor in production. Never give the API host the Docker socket.
4. **Evaluation data:**
   - about 150 hand-labelled past-paper questions (topic per question), plus gold answers;
   - judgements on the citation CSV;
   - OCR ground truth for a few scanned pages.
   Formats are in `eval/README.md`.
5. **A name check:** domain, app-store and MCP directory availability for "Lemma".

### Once keys and accounts exist
1. Run the demo seed (`python api/scripts/seed_demo.py`), then set `DEMO_COURSE_IDS`.
2. Check slide splitting on the real MIT 6.041 decks, OCR on real scanned papers, handwriting transcription, and the quality of the note checker and grading with real models.
3. Open a pull request so CI runs (including the Postgres job), and fix whatever it finds.
4. Deploy, then work through the launch checklist in `docs/DEPLOY.md`.
5. Run the evaluation harness for real numbers, then write the README results table, the demo video and the blog post (PLAN.md section 6).

### Known gaps and caveats
- **Local sandbox:** the answer checker's local sandbox is best-effort and has no memory limit on Windows. Production must use the Docker sandbox, which has not been run because Docker isn't installed on the dev machine.
- **Postgres:** the Postgres-only code paths (job claiming, pgvector search) are covered only by the CI Postgres job, which hasn't run yet.
- **Untested Supabase:** login and storage have been tested with generated tokens and mocked HTTP, not against a real Supabase project.
- **Not exercised in the browser:** demo-course read-only mode, errata with real findings, and the Verified / Disagrees badges with real verdicts.
- **Small frontend gaps:**
  - the exam form has no UI for per-day hour overrides;
  - React components have no unit tests; the end-to-end test covers them instead;
  - the Trends charts weren't reviewed against the chart design guide.
- **Remote MCP:** remote MCP connectors (hosted, with OAuth) are future work.
- **A stray test course:** your local `api/dev.db` contains a course called "E2E probability 2026-11-21 06:17:48", created on 21 November by an earlier agent's test run against your dev server. Delete it from the app if you don't want it.

## Running it locally

```bash
# Backend
cd api
python -m venv .venv && source .venv/Scripts/activate   # Windows Git Bash
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload          # http://localhost:8000/docs

# Frontend
cd web
npm install
npm run dev                            # http://localhost:3000
```

See [api/README.md](api/README.md), [web/README.md](web/README.md), [mcp/README.md](mcp/README.md), [eval/README.md](eval/README.md) and [docs/DEPLOY.md](docs/DEPLOY.md).
