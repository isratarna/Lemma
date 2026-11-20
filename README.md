# Marginalia

**Study from your own slides. Miss nothing. Trust every answer.**

Marginalia is a web app for exam revision. You upload a course's lecture slides and past exam papers. It turns them into complete study notes where every point links to its slide, proves that no slide was skipped, shows which topics keep coming up in exams, and checks your own notes for mistakes without ever rewriting them.

> **Status: early development.** The reader, margin notes, slide processing and cited study notes work today. Most of the rest is built on the backend but not yet in the app. See [Where things stand](#where-things-stand) for the details, [PLAN.md](PLAN.md) for the roadmap and [IDEAS.md](IDEAS.md) for ideas under review.

---

## The problem

It's exam week. You have 300 slides, a stack of past papers, and not enough time.

- You don't know which topics actually matter.
- AI summaries skip slides without telling you.
- AI answers to maths questions sound confident and are often wrong.
- Your own notes are scattered across paper, PDFs and screenshots.

## What you get

- **Notes that cover everything.** Every slide is covered, and Marginalia shows you the proof. No silent gaps.
- **Every point has a source.** Each line in your notes links to the exact slide it came from.
- **Your notes, next to the slides.** Type or draw in the margins beside each slide, like a real notebook.
- **Answers you can trust.** Numerical answers are re-calculated with code, and mistakes in the slides themselves get flagged.
- **Know what's coming.** Past papers are sorted by topic, so you see which topics come up most and which are rising.
- **A second pair of eyes.** Marginalia checks your notes against the slides and points out mistakes. It never edits your work.
- **A plan up to exam day.** Past-paper-style quizzes, review reminders at the right time, and a study plan built around your weak topics and your exam date.

## How it works

1. **Upload** your slides and past papers.
2. **Get** complete notes, verified answers and the exam topic trends.
3. **Study** with your own margin notes, quizzes and a day-by-day plan.

Behind the scenes, Marginalia reads each slide (and runs OCR on slides that are only images), splits pages that hold several slides, and groups the course into topics. Notes are written only from those slides, and any point without a slide citation is thrown away. Coverage is then checked in code, not by asking the AI, and every slide ends up as cited, skipped with a reason, empty, or missing. The goal is zero missing.

## Why not just use ChatGPT?

ChatGPT writes well. It doesn't check its own work.

| | ChatGPT or Claude alone | Marginalia |
|---|---|---|
| Covers every slide | No, and it won't tell you what it skipped | Yes, with proof |
| Maths answers | Often wrong | Re-calculated and checked |
| Uses your past papers | Not across years | Topic trends from every paper |
| Shows sources | Vague or made up | Exact slide for every point |
| Remembers your progress | Forgets between chats | Tracks weak topics until exam day |

Already pay for Claude or ChatGPT? The plan is to let you connect it to Marginalia and use it for the writing, so you don't pay twice.

## Who it's for

University students with slide-heavy courses and past papers to practise from, especially in maths, engineering, science and economics.

## Where things stand

| Feature | Backend | In the app |
|---|---|---|
| Courses, PDF upload, slide reader | Done | Done |
| Margin notes beside each page: typing and freehand ink, saved automatically | Done | Done |
| Slide processing: text and layout, several slides per page, OCR for image-only slides | Done | Not yet |
| Course topics and search across slides | Done | Not yet |
| Study notes with a slide citation on every point, plus the coverage check | Done | Not yet |
| Maths answer verifier (runs code in a sandbox to recheck answers) | Built as a library | Not yet |
| Learner model: knowledge tracing, spaced repetition, topic trends, study plan | Built as a library | Not yet |
| Past-paper question splitting and topic mapping | Planned | Planned |
| Quizzes and the AI note checker | Planned | Planned |
| Login, PowerPoint upload, delete-all, bring-your-own-AI (MCP) | Planned | Planned |

## Pricing (planned)

| Plan | For | Price |
|---|---|---|
| **Free** | Trying it out | Free, for a limited number of courses |
| **Bring your own AI** | Students who already pay for Claude, ChatGPT or Codex | Free, and your subscription does the writing |
| **Pro** | Unlimited courses, no setup | Paid, later |

## Questions students ask

**Is this cheating?**
No. Marginalia is for revision. It's not for live exams or graded assignments.

**Are my slides private?**
Yes. Your uploads are private to you. A one-click "delete everything" button is planned before launch.

**What if the AI gets something wrong?**
That's why Marginalia exists. Every claim links to a slide, maths is rechecked, and coverage is proven, so mistakes are easy to spot.

**Do I need a ChatGPT or Claude subscription?**
No. Marginalia can run on free AI models. If you already have a subscription, you'll be able to connect it.

**Will it work with my university's slides?**
PDF slides and past papers work today, including scanned pages. PowerPoint upload is coming.

## Proof

*Fill in after the evaluation, and never before:*

> Tested on a real course: plain ChatGPT skipped **[X]%** of slides and got **[Y]%** of maths answers wrong. Marginalia covered **100%** of slides and got **[Z]%** wrong.

---

**Upload one course and see what you've been missing.**

---

## For developers

### Stack

| Layer | Choice |
|---|---|
| Frontend ([web/](web/)) | Next.js 16, React 19, TypeScript, Tailwind, PDF.js, perfect-freehand |
| Backend ([api/](api/)) | FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, PyMuPDF |
| Jobs | A database-backed queue (the `jobs` table) with retries and leases. No Redis needed. Runs inside the API in dev, or as `python -m app.worker` |
| Data | SQLite in dev. Postgres + pgvector (Supabase) in production, with the same schema |
| AI | Claude (Anthropic SDK), or free and local models through an OpenAI-compatible layer (Gemini, Groq, OpenRouter, GitHub Models, Ollama) with fallback between them. Voyage or local embeddings. Every call is logged with its tokens and cost, and results are cached |
| Verifier | Sandboxed Python runner (local subprocess in dev, Docker in production) |
| Deploy (planned) | Vercel for the frontend, Fly.io or Render for the backend |

With no API keys set, everything runs offline on a fake model, so you can develop and run the tests without paying for anything.

### Quick start

You need Python 3.12+ and Node 24+.

```bash
# Backend: http://localhost:8000 (interactive docs at /docs)
cd api
python -m venv .venv
source .venv/Scripts/activate      # Windows Git Bash; use .venv/bin/activate on macOS/Linux
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload

# Frontend: http://localhost:3000, in a second terminal
cd web
npm install
npm run dev
```

To use real models, copy `api/.env.example` to `api/.env` and set `ANTHROPIC_API_KEY`, or `AI_BACKENDS` with a free provider's key (or `AI_BACKENDS=ollama` for local models).

### Tests

```bash
cd api && pytest && ruff check .
cd web && npm test && npm run lint && npm run typecheck
```

### Repository layout

```
api/                 FastAPI backend: API reference, config and data model in api/README.md
  app/ai/            LLM providers, embeddings, search, usage ledger and cache
  app/ingest/        PDF layout, slide splitting, OCR, chunking, topic extraction
  app/jobs/          job queue and handlers
  app/notes/         cited study notes and the coverage checker
  app/verifier/      answer verifier and code sandbox (library)
  app/learning/      knowledge tracing, spaced repetition, trends, planner (library)
  app/routers/       HTTP routes
  sandbox/           Dockerfile for the production verifier sandbox
web/                 Next.js app: courses, upload, reader with margin pads (see web/README.md)
docs/research/       week 0 research: competitors and the public demo dataset
PLAN.md              roadmap, evaluation plan, access model and costs
IDEAS.md             ideas under review
```

### Bring your own AI

The core is a backend API, so it can also run as an **MCP server** (planned). That's how "Bring your own AI" will work: the student's assistant does the writing, and Marginalia supplies the course data and the checks.

### Evaluation

The metrics and ablations, including the plain-ChatGPT baseline behind the proof numbers above, are in [PLAN.md](PLAN.md) section 5.

### Data and copyright

University course material stays private. The public demo uses only openly licensed material, such as an MIT OpenCourseWare course with past exams (see [docs/research/public-dataset.md](docs/research/public-dataset.md)).
