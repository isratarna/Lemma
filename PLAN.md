# Exam Copilot: Project Plan

Built around one goal: a project that reviewers remember because it **proves** its claims with numbers, not just because it has features.

## 1. Positioning: one sentence

> **An exam copilot that turns a course's slides and past papers into verified, complete study notes, with the student's own margin notes checked by AI, never edited.**

Three selling points that generic AI study apps lack:

1. **Complete:** a coverage checker proves no slide was skipped.
2. **Verified:** numerical answers are re-computed with code, and errors in the slides get flagged.
3. **Exam-aware:** past papers are parsed, mapped to topics, and trend-ranked.

A working name helps the demo stick, e.g. *Margin*, *ExamPilot* or *Syllabus.ai*.

## 2. Scope: what to build and what to skip

| Build (differentiators) | Skip (already commodity) |
|---|---|
| Slide-anchored margin pads (ink + text) | Generic chatbot over PDFs |
| Past-paper OCR → question → topic mapping | Flashcard marketplace, social features |
| Coverage checker + verified answers | Mobile app (responsive web is enough) |
| AI note checker (read-only feedback) | Video or audio lecture processing |
| Study plan fitted to exam date and marks distribution | Gamification |

## 3. Roadmap (about 12 weeks part-time, after the exam)

| Weeks | Phase | Output |
|---|---|---|
| 0 | **Research + spec** | Competitor table (NotebookLM, Knowt, MarginNote, RemNote…), a one-page spec, and a dataset: the 13 past papers + slides for private use, plus a **public** course (e.g. MIT OpenCourseWare with past exams) for the demo |
| 1–3 | **Core app** | Upload PDF/PPTX → render pages → left/right margin pads (text + ink) → autosave, login. Usable by itself |
| 3–5 | **Ingestion + grounded notes** | Text extraction, OCR for image-only slides, chunking per slide, embeddings, notes generated with **slide-level citations**, and the **coverage checker** |
| 5–7 | **Past-paper intelligence** | Segment questions from scanned papers, map each to topics, show frequency/trend charts, generate answers with a **code-execution verifier** for the maths |
| 7–9 | **Learner model + plan** | Quizzes in past-paper style, knowledge tracing (start with BKT), FSRS spaced repetition, a study-plan optimiser (time budget × topic weight × weakness) |
| 9–10 | **AI note checker** | Reads margin notes, flags mistakes against the cited slides, and never writes into them |
| 10–12 | **Evaluation + polish + write-up** | See sections 5 and 6. Leave this time intact; it's what makes the project shine |

**Stretch goals:**

- **Bangla + English handwriting OCR** for the margin ink (strong thesis material).
- **MCP server, so students can use their own Claude or Codex.** A thin layer over the core API that exposes tools such as `upload_course`, `get_slide`, `check_coverage`, `verify_answer`, `past_paper_trends`, `map_question_to_topics` and `check_my_notes`. The student's own assistant does the writing and their subscription pays for it, while Marginalia supplies the data and the deterministic checks, so the LLM cost for these users is close to zero. Ink on the margins still needs the web app. About a week of work once the core API exists. Keep the core as a backend API from the start so this stays cheap to add.

## 4. Tech stack

- **Frontend:** Next.js + TypeScript, PDF.js for rendering, perfect-freehand on a canvas for ink (strokes stored as point arrays).
- **Backend:** FastAPI (Python, so the ML code lives alongside it), with a job queue (Celery or RQ) for slow ingestion.
- **Data:** Postgres + pgvector (via Supabase), and object storage for files.
- **ML/AI:** an LLM API with structured outputs, an embedding model, an off-the-shelf OCR or vision model first (fine-tune later), and a sandboxed Python runner for verification.
- **Deploy:** Vercel (frontend) + Fly.io or Render (backend).

## 5. Evaluation: the part that makes it shine

Most student projects show features. This one should show **measured results**:

| What | How to measure it |
|---|---|
| Coverage | % of slides cited in the generated notes (target 100%), checked automatically |
| Question → topic mapping | Hand-label about 150 questions from the 13 papers, then report accuracy/F1 |
| Answer correctness | % of numerical answers correct, **with vs without the verifier** (an ablation) |
| Citation precision | % of cited slides that actually support the claim (a sample, judged by hand) |
| OCR quality | Character error rate on scanned papers (and on handwriting, for the stretch goal) |
| Cost and latency | $ and seconds per course processed |
| **Baseline: plain chat** | Give plain ChatGPT/Claude the same slides and past papers, then score it on coverage, answer correctness and citation precision alongside Marginalia |

Report the ablations: RAG vs no RAG, verifier on vs off, and Marginalia vs plain chat. The plain-chat baseline answers "why not just use ChatGPT?" with numbers (see the Proof section in [README.md](README.md)). A single chart where "the verifier cut maths errors from X% to Y%" is worth more than ten features.

## 6. Portfolio deliverables

1. **A 2-minute demo video:** upload a course → notes with citations → past-paper trends → write a margin note → the AI flags a mistake.
2. **A live demo** on the public course, so reviewers can try it without logging in.
3. **A GitHub README** with an architecture diagram, the evaluation table, setup steps, and screenshots.
4. **A technical blog post:** "Building a verified exam copilot: what worked and what didn't," with the numbers.
5. **Optional:** a short paper-style write-up of the question-mapping or verifier results, which makes good thesis or workshop material.

## 7. Risks and how to handle them

- **Scope creep:** finish weeks 1–5 completely before starting anything else. A polished narrow tool beats a broken wide one.
- **Copyright:** keep the university's slides private. The public demo uses only open course material.
- **LLM cost:** cache per-slide results, and use smaller models for mapping or classification.
- **OCR on bad scans:** start with typed papers. Treat handwriting as the stretch goal, not the critical path.

## 8. Access model and running costs

Students who already pay for Claude, ChatGPT, Codex or Gemini can use Marginalia mostly for free through the MCP server (see the stretch goals in section 3).

**What their subscription covers:** all the AI writing and reasoning (notes, explanations, quiz questions, feedback). This is normally the biggest cost.

**What Marginalia still pays for:**

- Hosting for the server and API
- Storage for uploaded slides and past papers
- OCR on scanned papers, if done on the server
- Embeddings for searching slides (cheap, created once per course)
- The sandbox where the verifier runs code

At small scale this mostly fits in free tiers (Supabase, Render or Fly.io) or costs a few dollars a month.

**Assistant support for MCP** (check current plan terms before promising anything publicly):

| Assistant | MCP support |
|---|---|
| Claude | Custom connectors; the free plan has limits, paid plans get more |
| ChatGPT | Apps and connectors built on MCP, mainly on paid plans |
| Codex, Gemini CLI | Support MCP servers |
| Gemini app | Unclear; verify before claiming support |

**Students with no AI subscription or API key:** the free tier runs on open and free models, so it costs nothing to run.

- **Development:** a local model through Ollama (for example Qwen 2.5 7B). It is free but only serves the developer's own machine.
- **Demo and launch:** free API tiers (Gemini, Groq, OpenRouter, GitHub Models) chained in order. When one hits its rate limit, the next one takes over.
- **Limits:** a strict usage cap per student, such as a few courses a month, so the free quotas last. Per-slide caching means a course processed once serves every student in it.
- **Quality:** these models are weaker than Claude Sonnet, so the verifier matters even more here. Use them first for mapping and classification.
- **Privacy:** free tiers may use prompts for training, so tell students before their slides go to one.
- **No model training.** Training a model from scratch is out of reach. A LoRA fine-tune of an open model is possible later, once real usage data exists.

Free-tier limits and model names change often, so check them before launch.

**Pricing model:**

- **Free:** the MCP server with a usage limit, such as a few courses per student. Students with no AI of their own get the free-model tier above, with its own limit.
- **Paid, optional later:** the hosted web app with margin ink, running on Claude, for students who don't bring their own AI.

Students with an AI subscription don't pay twice, and the free tier stays cheap because the server only runs the checks and free models, not paid AI generation.

---

**Note:** the exam comes first. Park this until after it, then start with week 0.
