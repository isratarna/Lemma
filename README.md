# Lemma

**Study from your own slides. Miss nothing. Trust every answer.**

![Lemma 4-beat demo walkthrough](docs/demo.gif)

It is exam week: you have 300 slides, a stack of past papers, and an AI chat that silently skips slides and guesses numbers confidently. Lemma ingests your decks and past exams into cited study notes with a deterministic coverage audit (**0 missing**), ranks exam topics by marks per hour under a time cut-off, checks numerical answers in a candidate-blind Python sandbox, and reviews your margin notes in a separate panel without ever editing them.

---

## Proof (`n = 19`, MIT OCW 6.041 Quiz 1, 2026-12-04)

Evaluated on **MIT OCW 6.041** (5 lecture decks, 49 slides; 3 Quiz 1 papers) using [gold_6041_quiz1.json](eval/gold_6041_quiz1.json) — all `n = 19` finite-numerical questions from Spring 2009 (13) and Fall 2010 (6) taken verbatim from official OCW solutions (`gemini-3.1-flash-lite` across all 5 QA/baseline arms; `gemini-3.5-flash-lite` for course ingestion & notes; `2026-12-04`):

![Lemma Phase 3 Proof Benchmark](docs/proof_6041_chart.png)

| Metric | Lemma | Plain Chat (Whole Course) | Notes |
|---|---|---|---|
| **Answer correctness (RAG + Verifier On)** | **94.7% (18/19)** *(CI `75.4–99.1%`)* | **89.5% (17/19)** *(CI `68.6–97.1%`)* | **+5.2 pts** vs plain chat (`+5.2 pts` verifier lift over RAG-off; `+10.5 pts` over No-RAG `84.2%`). Verifier fixed `fa10-1.8` (`81/286` → `0.2673267327` = `27/101`) with `0` right answers overturned. |
| **Slide coverage (49 slides with text)** | **61.22% cited (`30/49`)**, **`0` missing (`100%` accounted)** | **59.2% cited (`29/49`)**, **`20` silently omitted** | Lemma accounts for all `49` slides (`30` cited + `19` explicitly skipped with reasons such as outlines/admin/unfinished examples; `0` invalid citations). |
| **Cost per course slice (49 slides, 3 exams)** | **`$0.00`** *(Free Tier)* | `$0.00` *(Free Tier)* | `1,185,698` input / `114,077` output tokens across `899` calls (`1,448.15 s` job wall time). Phase 3 eval (`n = 19`): `$0.00`, `139` calls (`465,638` in / `57,918` out). |

**Real baseline failure (`1 of 2` plain-chat failures on `n = 19`):** On `sp09-1e` (*52-card deck dealt 26/26, probability player 1 gets all four aces*; OCW gold `46/833` $\approx 0.055222$), **plain chat** returned an unevaluated symbolic string `C(48, 22) / C(52, 26)` (and the bare `no_rag` baseline miscalculated `23/4998`), whereas **Lemma** retrieved Lecture 1 Slide 3 (`Discrete Uniform Law`) and simplified cleanly to **`46/833`**. *(The remaining scored item `sp09-3f` had an arithmetic typo in OCW's official Spring 2009 solution PDF: `11/12` printed vs true `11/3` computed by all models and the Python verifier; see [docs/PROOF.md](docs/PROOF.md) for the full report.)*

---

## What Is Real vs. Mocked / Substituted

| Area | Status in This Repo & 6.041 Demo |
|---|---|
| **MIT OCW 6.041 slice (5 decks, 49 slides, 3 Quiz 1s)** | **Real model runs** on Gemini (`gemini-3.5-flash-lite` ingestion, notes, mapping, answer generation, note check; `gemini-3.1-flash-lite` Phase 3 evaluation). All demo Beat 1–4 inputs are warmed in `llm_cache`. |
| **Blind code verifier & bug catches** | **Real** — caught & corrected `fa10-1.8` (`81/286` → `27/101`) in Phase 3, `sp09-1e` (`299/20825` → `0.055222`) in Phase 1, and flagged OCW's own `sp09-3f` typo (`11/12` vs `11/3`). |
| **Slide errata example** | Real scan across Lectures 1–5 (`39` slides) found `0` errors (`0` false positives), so **1 clearly labelled confirmed planted erratum** (`6041_lecture_03.pdf` Slide 3) is seeded for the UI Beat 3 demo. |
| **Verifier sandbox** | `LocalSubprocessSandbox` runs locally on dev; **refused at startup in `ENVIRONMENT=production`** when `VERIFIER_ENABLED=true`. Production uses remote TLS `DockerSandbox` (`gVisor runsc`), or `VERIFIER_ENABLED=false` if no sandbox VM is attached. |
| **Embeddings & fallback LLM** | `LocalEmbedder` (`local-hash-512`) is used when `VOYAGE_API_KEY` is unset. With no API keys set, `FakeLLM` stands in deterministically for offline CI/dev. |
| **Ink note checker (Bangla+English OCR)** | Vision OCR backend (`app/notecheck/ink.py`) is implemented and unit-tested, while the Beat 4 UI walkthrough demonstrates typed margin notes (per Phase 2 drop-priority scoping). |

---

## Architecture

![Lemma Technical Architecture Slide](docs/architecture_slide.png)

```mermaid
flowchart LR
  Web["Browser (Next.js 16 + PDF.js Range)"] -->|"HTTPS + Bearer JWT / Anonymous Demo"| API["FastAPI (Per-IP RateLimit + Daily SpendCap)"]
  API -->|"Documents & PDFs"| Storage["Supabase Storage / Local Disk"]
  API -->|"Enqueue Jobs"| DB["Postgres + pgvector (SQLite locally)"]
  Worker["Worker (python -m app.worker)"] -->|"SKIP LOCKED / CAS"| DB
  Worker -->|"Read Slides & Papers"| Storage
  Worker -->|"Candidate-Blind Code"| Sandbox["Isolated Docker + gVisor Sandbox"]
  API -->|"Stateless /verify-answer & /note-check/preview"| Sandbox
  MCP["MCP Server (mcp/, 26 tools)"] -->|"stdio / HTTP"| API
```

- **Four beats implemented end-to-end:**
  1. **Landing + Exam Triage (`/courses/[id]/triage`):** Signed-out `"Try the demo"` opens MIT 6.041; `"Exam in __ hours"` ranks topics by marks/hour, draws a time cut-off line, explains weights in plain language, and links rows to topic notes.
  2. **Cited Notes + 4-Bucket Coverage (`/notes`, `/coverage`, `/documents/[id]`):** Clickable note citations flash the exact multi-slide PDF region via HTTP `Range` requests (verified against local & Supabase Storage paths); Coverage breaks down `cited`, `skipped` (clickable reasons), `no_text`, and **`0 missing`**.
  3. **Blind Code Verifier + Slide Errata (`/papers`, `/errata`):** `"Check my answer"` runs LLM-generated Python without seeing the candidate answer and renders collapsible code/output; Errata displays cropped slide images alongside claimed vs. recomputed values and `open | confirmed | dismissed` state.
  4. **Read-Only AI Note Checker (`/documents/[id]`):** Signed-out visitors run `POST /documents/{id}/note-check/preview` on a scratchpad beside `6041_lecture_03.pdf`; findings appear in a separate dashed panel with slide citations while student margin notes stay untouched.

---

## Running Locally

Requires **Python 3.12+** and **Node 24+**.

```bash
# 1. Backend API (runs offline with FakeLLM + SQLite if no keys are set)
cd api
python -m venv .venv
source .venv/Scripts/activate          # Windows Git Bash (or .\.venv\Scripts\Activate.ps1; .venv/bin/activate on Linux/macOS)
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload          # http://localhost:8000/docs

# 2. Frontend Web (second terminal)
cd web
npm install
npm run dev                            # http://localhost:3000
```

- **Real models:** Copy `api/.env.example` to `api/.env` and set `ANTHROPIC_API_KEY`, or set `AI_BACKENDS=gemini` + `GEMINI_API_KEY` (or `ollama`), plus safety caps `AI_SPEND_CAP_USD`, `AI_DAILY_SPEND_CAP_USD`, and `AI_CALL_CAP`.
- **Plan B single-VM demo stack:** `docker compose up --build` (set `DEMO_ONLY=true`, `DEMO_COURSE_IDS=<uuid>`, `VERIFIER_ENABLED=false` or TLS `DOCKER_HOST`). See [docs/DEPLOY.md](docs/DEPLOY.md) for full Plan A (Supabase + Fly.io + Vercel + remote Docker sandbox) and Plan B instructions.
- **MCP server (26 tools):** See [mcp/README.md](mcp/README.md) to attach Claude Code, Claude Desktop, Codex CLI, or Gemini CLI.
- **Tests & lint:**
  - `api/`: `pytest -rs && ruff check . && ruff format --check .`
  - `web/`: `npm run lint && npm run typecheck && npm test && npm run build`
  - `eval/`: `PYTHONPATH=. api/.venv/Scripts/python -m pytest eval/tests`
  - `mcp/`: `pytest && ruff check .`

---

## Attribution & Disclosure

- **Course material:** Demo uses MIT OpenCourseWare **6.041 / 6.431 Probabilistic Systems Analysis and Applied Probability** (Fall 2010, Prof. John Tsitsiklis), licensed **CC BY-NC-SA 4.0** (non-commercial, attributed in `course.description` and the web workspace banner; see [docs/research/public-dataset.md](docs/research/public-dataset.md)).
- **Prior work disclosure:** Pre-hackathon codebase is tagged at `pre-hackathon` (`56d18f1`); all hackathon additions (Phase 0–5) are documented in [CHANGELOG.md](CHANGELOG.md).
