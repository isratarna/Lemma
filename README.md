# Marginalia

An exam copilot that turns a course's slides and past papers into verified, complete study notes, with the student's own margin notes checked by AI, never edited.

> **Status:** planning. No code yet. See [PLAN.md](PLAN.md) for the full roadmap and [IDEAS.md](IDEAS.md) for ideas under review.

## Why it's different

Generic AI study apps summarise PDFs. Marginalia aims to prove its output is complete and correct:

- **Complete:** a coverage checker proves no slide was skipped.
- **Verified:** numerical answers are re-computed with code, and errors in the slides get flagged.
- **Exam-aware:** past papers are parsed, mapped to topics, and trend-ranked.

## Planned features

- Slide-anchored margin pads for typed notes and ink
- Notes generated with slide-level citations
- Past-paper OCR, question segmentation and topic mapping, with frequency and trend charts
- Answers checked by a sandboxed code-execution verifier
- Past-paper-style quizzes, knowledge tracing and FSRS spaced repetition
- A study plan fitted to the exam date, the marks distribution and weak topics
- An AI note checker that flags mistakes in margin notes against the cited slides, without ever writing into them

## Use it with your own AI assistant (stretch goal)

Marginalia's core will be a backend API, so it can also run as an **MCP server**. Students who already pay for Claude, ChatGPT or Codex could connect their own assistant to it:

- Their assistant writes the notes and explanations, and their subscription pays for that part.
- Marginalia supplies the course data and the checks: coverage, answer verification, past-paper mapping and note checking.

This keeps Marginalia cheap to offer for free. Drawing on the margins still needs the web app.

## Planned stack

| Layer | Choice |
|---|---|
| Frontend | Next.js, TypeScript, PDF.js, perfect-freehand |
| Backend | FastAPI, Celery or RQ for ingestion jobs |
| Data | Postgres + pgvector (Supabase), object storage |
| AI | LLM with structured outputs, embeddings, OCR/vision model, sandboxed Python runner |
| Deploy | Vercel (frontend), Fly.io or Render (backend) |

## Evaluation

The project will report measured results rather than a feature list:

| Metric | Method |
|---|---|
| Coverage | % of slides cited in generated notes (target 100%) |
| Question → topic mapping | Accuracy/F1 on about 150 hand-labelled past-paper questions |
| Answer correctness | % correct, with vs without the verifier |
| Citation precision | % of cited slides that support the claim, judged by hand on a sample |
| OCR quality | Character error rate on scanned papers |
| Cost and latency | $ and seconds per course processed |

Ablations: RAG vs no RAG, and verifier on vs off.

## Data and copyright

University course material stays private. The public demo will use only openly licensed material, such as an MIT OpenCourseWare course with past exams.
