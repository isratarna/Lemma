# Build status

Last updated: 20 November 2026. Branch: `core-app-slice`.

This file tracks what has been built against [PLAN.md](PLAN.md) and what is left. Everything runs locally and offline. With no API key, a built-in fake AI model stands in, so AI output (notes, topics, OCR) is placeholder text until a real key is added.

## Summary

| Area | State |
|---|---|
| Week 0: research and spec | Done |
| Weeks 1–3: core app (upload, reader, margin pads, autosave) | Done. Real login is written but not switched on |
| Weeks 3–5: ingestion, notes with citations, coverage checker | Done (backend). Frontend partly done |
| Weeks 5–7: past-paper intelligence and verifier | Verifier done. Past-paper pipeline half built, no API yet |
| Weeks 7–9: learner model and study plan | Algorithms done. Not connected to the database, API or UI |
| Weeks 9–10: AI note checker | Not started |
| Weeks 10–12: evaluation, polish, write-up | Not started |
| Stretch: MCP server | Not started |
| Deployment and CI | Not started |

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

### Tests
- **Backend:** 408 tests pass on the last complete commit. The half-built round 2 work adds code, and 1 test now fails; see below.
- **Frontend:** 101 unit tests pass.

## In progress (half built, committed as work in progress)

The work below was stopped partway on 20 November. It is committed so nothing is lost, but it is not finished or wired in.

| Part | What exists | What's missing |
|---|---|---|
| **Past papers** (`api/app/papers`, migration 0004) | Splitting papers into questions, mapping questions to topics, reference answers checked by the answer checker, slide errata, trends, and the evaluation for topic mapping | API routes, wiring into `main.py`, tests |
| **Quizzes and study plan API** | Nothing yet (`app/quiz`, `app/study` don't exist) | Quizzes, grading, review cards, exam settings, plan and triage endpoints |
| **Login** (`api/app/auth`) | Supabase token checking, creating the user on first login, read-only demo courses | Router not added to `main.py`, tests, end-to-end check |
| **PowerPoint uploads** (`api/app/convert`, `ingest/pptx.py`) | Conversion with LibreOffice in the background job | One old test still expects PPTX to be rejected and needs updating. LibreOffice isn't installed locally |
| **Supabase file storage** (`api/app/storage_supabase.py`) | Written | Untested |
| **Frontend workspace** (`web/components/course`) | Course workspace, documents with processing status, job progress, slide chips, AI usage panel, demo banner, login helpers | Topics, study notes, coverage and search screens; login page; 1 type error in `lib/auth.test.ts`; end-to-end test |

Known breakages in this work-in-progress state:
- **Backend:** `tests/test_courses_documents.py::test_upload_rejects_non_pdf_types` fails because PPTX is now accepted. There are 9 lint errors in the new files.
- **Frontend:** `npx tsc --noEmit` reports one error in `web/lib/auth.test.ts`. Lint and unit tests pass.

## Left to do

### Finish round 2
1. **Past papers:** API routes, tests, and adding them to `main.py`.
2. **Quizzes:** build quizzes from real and generated questions, grade answers (numbers through the answer checker, free text through the AI with partial credit), and update topic knowledge and mistake cards.
3. **Spaced repetition API:** due cards and review grading.
4. **Exam settings and study plan API:** plan, triage, and a mastery overview.
5. **Login:** add the auth router, test it, and check that demo courses can be read but not edited.
6. **Repairs:** fix the failing PPTX test, the lint errors and the frontend type error.
7. **Frontend:** topics, study notes with clickable citations, the coverage report, search, the login page, and the end-to-end test against the real backend.

### Round 3
1. **AI note checker:** reads margin notes (typed, and ink through handwriting OCR), checks them against the cited slides, flags mistakes, and never edits the notes. Needs migration 0005.
2. **Frontend for past papers, quizzes, review cards, the study plan and triage.**
3. **MCP server:** tools such as `upload_course`, `get_slide`, `check_coverage`, `verify_answer`, `past_paper_trends`, `map_question_to_topics` and `check_my_notes`.
4. **Evaluation harness (PLAN.md section 5):**
   - Coverage, topic-mapping F1, answer correctness with the answer checker on and off, citation precision, OCR error rate, and cost and latency.
   - The plain ChatGPT/Claude baseline.
5. **Demo seed:** load the public MIT course for the live demo.

### Deployment and CI (not started)
- **Container and hosting config:**
  - `api/Dockerfile` with LibreOffice;
  - `docker-compose.yml` with Postgres and pgvector;
  - Fly.io or Render config with web and worker processes;
  - Vercel setup for `web/`.
- **GitHub Actions:** backend tests on SQLite and on Postgres (the only place the Postgres-specific code gets tested), plus frontend lint, typecheck, test and build.
- **`docs/DEPLOY.md`:** every setting, the accounts needed, cost, and a launch checklist.

### Needs you (can't be done in code)
- **An Anthropic API key** (`ANTHROPIC_API_KEY`). Without it, all AI output is placeholder text. A Voyage key would improve search.
- **A Supabase project** for login, the Postgres database and file storage.
- **Hosting accounts:** Vercel, plus Fly.io or Render. The answer checker's sandbox needs Docker in production.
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

See [api/README.md](api/README.md) and [web/README.md](web/README.md) for settings and details.
