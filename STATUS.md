# Build status

Last updated: 21 November 2026. Branch: `core-app-slice`.

This file tracks what has been built against [PLAN.md](PLAN.md) and what is left. Everything runs locally and offline. With no API key, a built-in fake AI model stands in, so AI output (notes, topics, OCR, grading) is placeholder text until a real key is added.

## Summary

| Area | State |
|---|---|
| Week 0: research and spec | Done |
| Weeks 1–3: core app (upload, reader, margin pads, autosave) | Done. Supabase login built, needs an end-to-end check with a real project |
| Weeks 3–5: ingestion, notes with citations, coverage checker | Done, backend and frontend |
| Weeks 5–7: past-paper intelligence and verifier | Done in the backend. No frontend yet |
| Weeks 7–9: learner model, quizzes and study plan | Done in the backend. No frontend yet |
| Weeks 9–10: AI note checker | Not started |
| Weeks 10–12: evaluation, polish, write-up | Not started |
| Stretch: MCP server | Not started |
| Deployment and CI | Files written. Not run or reviewed |

## Where we stopped (21 November)

Round 2 was stopped by request just before its agents finished. **Their work is on disk but not committed yet**: about 40 modified and 50 new files in `api/`, `web/`, `.github/`, `docs/DEPLOY.md` and `docker-compose.yml`. The agents never wrote their final reports, so this work has not been reviewed.

Measured at the stopping point:

| Check | Result |
|---|---|
| Backend tests | **503 passed, 8 skipped, 0 failed** (the skips need Docker, Linux, LibreOffice or Postgres) |
| Database migrations | One head (`0004`) |
| Backend lint | 62 errors, all in new test files (`tests/test_papers.py`, `test_study.py`, `test_quiz.py`, `papers_helpers.py`). App code is clean |
| Frontend unit tests | 126 passed |
| Frontend type check and lint | Clean |
| Frontend production build | Not run yet |
| Frontend end-to-end test (`web/e2e/`) | The agent was still fixing it when stopped |
| CI workflow (`.github/workflows/ci.yml`) | Written, never run on GitHub |

### How to resume
1. **Review the uncommitted round 2 work:**
   - read the new routers (`api/app/routers/papers.py`, `quiz.py`, `study.py`), `api/app/auth/`, `api/Dockerfile`, `api/fly.toml`, `docker-compose.yml`, `.github/workflows/ci.yml` and `docs/DEPLOY.md`;
   - fix the 62 lint errors in the new test files;
   - run the frontend build and the end-to-end test against the real backend.
2. **Commit round 2** by staging explicit paths only (never `git add .`), with no Claude attribution line in the commit message.
3. **Start round 3** (see below).

## Done

### Research (`docs/research/`)
- **Competitor table:** NotebookLM (now Gemini Notebook), Knowt, MarginNote, RemNote, Quizlet, Goodnotes and others. No tool links past papers back to slides, proves coverage, or checks a student's notes without editing them.
- **Public demo course:** MIT 6.041 Probabilistic Systems Analysis. It has 9 typed past exams with solutions and is licensed CC BY-NC-SA. Build ingestion on MIT 18.05 first, which has one slide per page.

### Core app
- **Backend (`api/`):** FastAPI with SQLAlchemy and Alembic migrations, on SQLite locally and Postgres in production. It covers courses, PDF upload, PDF serving with partial (Range) loading, and margin-note storage for typed text and ink strokes. Each user only sees their own data.
- **Frontend (`web/`):** Next.js reader that renders PDF pages lazily, with left and right margin pads beside each page.
  - Pads take typed notes or pen ink, with eraser, colours, undo and zoom.
  - Autosave is debounced, retries on failure and works offline. Phone widths and dark mode are supported.

### Ingestion and AI layer (`api/app/ai`, `api/app/ingest`, `api/app/jobs`)
- **AI providers:** Claude (Sonnet for harder work, Haiku for quick tasks), free or local OpenAI-compatible models (Gemini, Groq, OpenRouter, Ollama) tried in order, and an offline fake model.
- **Cost tracking:** every AI call is logged with its tokens, cost and time, and repeat calls come from a cache instead of being paid for again.
- **Uploads are processed in the background:**
  - text is extracted per page;
  - pages that hold several slides in a grid are split into single slides;
  - image-only slides get OCR through the AI's vision.
- **Topics and search:** a topic list is built for each course, and slides can be searched with keyword and meaning-based search combined.
- **Job queue:** jobs are stored in the database and run either inside the API or in a separate worker process.

### Study notes and coverage checker (`api/app/notes`)
- Notes are generated per topic, and every point cites the slide it came from.
- A coverage report proves no slide was skipped: each slide shows as cited, skipped with a reason, or attached to the previous slide's topic.

### Answer checker (`api/app/verifier`)
- **Re-computes numerical answers:** the AI writes a Python program, it runs in a sandbox, and the result is compared with the answer.
- **Understands many answer formats:** fractions, percentages, scientific notation, LaTeX, units, and multi-part answers.
- **Flags slide errors:** numerical mistakes in worked examples on slides.
- **Sandbox limits:** the local sandbox is best-effort and has no memory limit on Windows. Production must use the Docker sandbox, which has not been run yet because Docker isn't installed on the dev machine.

### Learner model (`api/app/learning`)
- **Knowledge tracking (BKT):** estimates how well a student knows each topic from their answers.
- **Spaced repetition (FSRS):** schedules review cards, and turns caught mistakes into cards (the "mistake bank").
- **Past-paper trends:** how often each topic appears and how many marks it gets, weighted towards recent papers. It also backtests "predict the next exam".
- **Study plan:** a day-by-day plan to the exam date, high-mark weak topics first, with a reason on every block.
- **Triage mode:** "exam in 3 days, 10 hours", ranked by marks per hour.

### Round 2 (built, uncommitted, unreviewed; see "Where we stopped")
- **Past papers API** (`api/app/papers`, `routers/papers.py`, migration 0004):
  - splitting papers into questions, mapping questions to topics, and manual corrections;
  - label import/export and an accuracy/F1 evaluation;
  - reference answers checked by the answer checker, which can be switched on and off for the comparison;
  - trends and the backtest, and the slide errata list (also as Markdown).
- **Quizzes** (`api/app/quiz`, `routers/quiz.py`): built from real and generated questions. Numbers are graded by the answer checker and free text by the AI with partial credit. Grading updates topic knowledge and creates mistake cards.
- **Study** (`api/app/study`, `routers/study.py`): review cards with FSRS, exam settings, the study plan, triage, and a mastery overview.
- **Login** (`api/app/auth`): Supabase tokens, the user created on first login, and demo courses that anyone can read but nobody can edit. Tested with generated keys.
- **PowerPoint uploads and Supabase file storage:** with tests; real conversion needs LibreOffice.
- **Deployment:** `api/Dockerfile`, `api/fly.toml` (Fly.io, web and worker processes), `docker-compose.yml` (full local stack with Postgres and pgvector), `api/.env.production.example`, and `docs/DEPLOY.md`.
- **CI** (`.github/workflows/ci.yml`): backend on SQLite, backend on Postgres, and the frontend.
- **Frontend:**
  - the course workspace with Documents, Topics, Study notes, Coverage and Search pages, plus an AI usage panel;
  - citation chips that jump to the slide, and slide outlines and `?slide=N` links in the reader;
  - a login page, account menu and demo-course banner;
  - an end-to-end test in `web/e2e/`.

## Left to do

### Finish round 2
1. Review the uncommitted work, fix the 62 lint errors in the new backend tests, and get the frontend build and end-to-end test passing.
2. Commit.

### Round 3
1. **AI note checker:** reads margin notes (typed, and ink through handwriting OCR), checks them against the cited slides, flags mistakes, and never edits the notes. Needs migration 0005.
2. **Frontend for past papers** (questions, topic mapping, trend charts, errata), **quizzes, review cards, the study plan and triage.**
3. **MCP server:** tools such as `upload_course`, `get_slide`, `check_coverage`, `verify_answer`, `past_paper_trends`, `map_question_to_topics` and `check_my_notes`.
4. **Evaluation harness (PLAN.md section 5):**
   - Coverage, topic-mapping F1, answer correctness with the answer checker on and off, citation precision, OCR error rate, and cost and latency.
   - The plain ChatGPT/Claude baseline.
5. **Demo seed:** load the public MIT course for the live demo.
6. **Final end-to-end check** of the whole app, then update this file.

### Needs you (can't be done in code)
- **An Anthropic API key** (`ANTHROPIC_API_KEY`). Without it, all AI output is placeholder text. A Voyage key would improve search.
- **A Supabase project** for login, the Postgres database and file storage.
- **Hosting accounts:** Vercel, plus Fly.io (the deployment config targets Fly). The answer checker's sandbox needs Docker in production.
- **About 150 hand-labelled past-paper questions** (which topic each belongs to) for the topic-mapping accuracy numbers.
- **A name check:** verify domain, app-store and MCP directory availability before public launch.
- **Real-material checks:** slide splitting on the actual MIT 6.041 decks, and OCR on real scanned papers, once there's an API key.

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

See [api/README.md](api/README.md) and [web/README.md](web/README.md) for settings, and [docs/DEPLOY.md](docs/DEPLOY.md) for deployment.
