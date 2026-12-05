# Hackathon Changelog

Pre-hackathon baseline tagged at `pre-hackathon` (`56d18f1`).
All work below was added after `pre-hackathon`.

## Unreleased (Hackathon Work)

### Phase 0 — Spec & Guardrails
- Tagged pre-existing repository state with `git tag pre-hackathon` (`56d18f1`).
- Added `docs/DEMO_SCRIPT.md` with the 3-minute, 4-beat demo walkthrough, P0/P1/P2 priorities, and rules/provider checklist.
- Started this `CHANGELOG.md` for prior-work disclosure.

### Phase 1 — Storage Wiring, Spend Guard & 6.041 Real-Model Bring-up
- **`api/app/main.py` & `api/app/storage_supabase.py`:** Switched FastAPI app startup from hardcoded `LocalStorage(settings.storage_dir)` to `make_storage(settings)` and registered an exception handler returning HTTP `429` on `SpendCapExceeded`.
- **Hard Spend & Call Guard (`api/app/ai/`, `api/app/config.py`, `api/app/jobs/queue.py`, `api/app/ingest/jobs.py`, `api/.env.example`):**
  - Added `AI_SPEND_CAP_USD` (`ai_spend_cap_usd`) and `AI_CALL_CAP` (`ai_call_cap`) enforced in `TrackedLLM.generate` / `generate_json` after cache lookup and before uncached provider calls.
  - Updated the job worker and ingest pipeline so `SpendCapExceeded` fails jobs cleanly without retry loops.
- **Multi-slide PDF Ingestion Fixes (`api/app/ingest/layout.py`, `api/tests/test_ingest.py`):**
  - Unpacked batched multi-rectangle vector paths (`_drawing_rects`) so pages using grouped frame paths (e.g., MIT 6.041 Lecture 1) split accurately instead of collapsing into one region.
  - Switched cross-column block filtering and whitespace-gutter heuristics to inspect individual text lines (`_line_center`) and extract per-region text via `extract_blocks(page, clip=reg.rect)`, plus tightened `pick_title`, preventing merged-column text scrambling and empty slides.
- **Test & Verification Tooling (`api/tests/test_ai.py`, `api/tests/test_jobs.py`, `api/tests/test_storage_supabase.py`, `api/scripts/smoke_real.py`, `api/scripts/tests/test_smoke_real.py`, `api/scripts/ruff.toml`):**
  - Fixed `test_provider_selection` to isolate `Settings(_env_file=None)` from local `api/.env`, and added unit tests for spend/call caps, job non-retry on cap exhaustion, and `make_storage(settings)`.
  - Added `api/scripts/smoke_real.py` and offline tests (`api/scripts/tests/test_smoke_real.py`) checking `/health`, course/document readiness, slide bounding boxes & PDF Range requests, topics, notes/coverage (`0` missing/unresolved), paper segmentation & mapping, stored & live verifier checks, errata, triage ordering/cut-off, and real-model usage.
- **MIT 6.041 Slice Bring-up (5 decks, 3 exams; course `d5b23389-c39c-44a2-9354-dd3f7e77d661`):**
  - **Ingestion:** 5 decks -> 49 slides (`13 + 9 + 9 + 9 + 9`), 0 OCR needed, visually verified multi-slide splits; `ingest_document` `3.95s` across `13` jobs (`0.79s/deck` on `smoke_real`).
  - **Notes + coverage:** 47 bullets (`54.1s` job / `55.9s` wall), `30/49` slides cited (`61.2%`), `19` skipped with reasons, `0` missing, `0` unresolved citations.
  - **Past papers + mapping:** 3/3 Quiz 1 exams used `segmenter=llm` (`0` heuristic fallbacks), `45/45` leaf questions mapped across 6 topics.
  - **Verifier:** 10 stored Quiz 1 answers (`178.8s` job / `179.4s` wall): `agrees` x5, `disagrees` x1 (caught draft `299/20825` vs `0.05522208884` on `1(e)`), `unverifiable` x2, `none` x2, with traceback retry confirmed (`attempts=2` on 3 questions), plus 3 live `/verify-answer` checks (`agrees`, `disagrees`, `unverifiable`).
  - **Errata:** 39 slides checked across L1–L5 (`121.1s` job / `150.9s` wall), 1 claim checked, 0 disputes (0 false positives).
  - **Triage & typed note checker:** 6 topics strictly ordered by `marks_per_hour` (`cutoff_rank=5` at 2h); 10 typed margin notes tested (`5/5` accurate -> `ok`, `4/5` wrong -> `issue`/`error`, `1/5` wrong unmentioned topic -> 0 findings), `margin_notes` untouched (`59.9s`).
  - **Recorded cost (`gemini-3.5-flash-lite` + local Ollama fallback):** `$0.0000` across `352` calls / `102` hits (free tier).

### Phase 2 — Four Beats UI, Safe Anonymous Demo Flows & Supabase Range Requests
- **Landing Page (`web/components/courses/CoursesView.tsx`):**
  - Added prominent **"Try the demo"** CTA linking straight into the first demo course without sign-up, runtime anonymous detection via `GET /me`, and explicit loading/retryable error/empty states.
- **Beat 1: Exam Triage (`web/app/courses/[id]/triage/page.tsx`, `web/components/course/CourseWorkspace.tsx`, `web/components/course/PlanSection.tsx`, `web/lib/plan.ts`, `web/app/globals.css`):**
  - Added dedicated 1-click **"Exam triage"** route (`/courses/[id]/triage`) and prominent **"Exam in __ hours"** control with quick presets (`2h`, `6h`, `12h`, `24h`).
  - Added accessible plain-language `popover="hint"` toggletip (`?`) explaining ranking with zero stats jargon, and direct topic-row links (`buildTopicNotesLinks`) straight to each topic's cited notes chapter anchor.
- **Beat 2: Cited Notes, 4-Bucket Coverage & Supabase Range Streaming (`web/components/course/CoverageSection.tsx`, `web/components/course/StudyNotesSection.tsx`, `web/lib/coverage.ts`, `api/app/storage_supabase.py`, `api/app/routers/documents.py`):**
  - Upgraded `Headline` to a 4-bucket segmented coverage bar (`cited`, `skipped`, `no_text`, `missing`) with clickable bucket links and full-row clickable `skipped` reason links into flashed slides.
  - Made cited bullets directly clickable to open the flashed slide in `Reader`.
  - Added HTTP `Range` (`206 Partial Content` / `416` / `Accept-Ranges: bytes`) support to `SupabaseStorage` (`size`, `open_range`) and `GET /documents/{id}/file`, verified against mocked Supabase Storage REST responses.
- **Beat 3: Verifier `"Check my answer"` & Slide Errata (`web/components/course/PapersSection.tsx`, `web/components/course/ErrataSection.tsx`, `web/components/course/CodeOutputDetails.tsx`, `web/lib/errata.ts`, `api/app/routers/ingest.py`, `api/app/routers/papers.py`, `api/app/models.py`, `api/alembic/versions/0008_errata_status_code.py`):**
  - Added interactive **"Check my answer"** card (with 3 curated cached MIT 6.041 quick-pick examples + custom inputs) showing ✅/❌ verdicts, reference values, and collapsible Python scripts & sandbox output (`<CodeOutputDetails />`), plus code/output panels inside stored reference answers.
  - Added `GET /slides/{slide_id}/image` (PNG bounding-box crops), `status` (`open` | `confirmed` | `dismissed`) and verifier `program`/`output` columns on `slide_issues`, and updated `ErrataSection` to display slide images, stated vs. re-computed comparisons, collapsible verification code, and Confirmed/Dismissed controls.
  - Seeded 1 clearly labelled confirmed planted erratum on `6041_lecture_03.pdf` Slide 3 (since real L1–L5 scan checked 39 slides with 0 errors) and warmed `llm_cache` for all curated verifier checks.
- **Beat 4: Signed-Out Demo Note Checker (`api/app/deps.py`, `api/app/routers/notecheck.py`, `web/components/reader/Reader.tsx`, `web/components/reader/NoteCheckerBar.tsx`, `web/components/reader/notes.ts`):**
  - Added stateless `POST /documents/{id}/note-check/preview` (`write=False`, explicitly allowlisted alongside `POST /courses/{id}/verify-answer` in `deps.py` for anonymous demo visitors; persistent writes still return `403 demo_read_only()`).
  - Enabled a local-only demo scratchpad in `Reader` (`"Try sample mistake note"` + `"Check my notes: page N"`) that surfaces dashed Checker feedback without mutating margin pads or server DB state; rehearsed and cached `6041_lecture_03.pdf` page 1 (`0.11s` cached).
- **Real-Browser Verification:** Verified signed-out desktop (`1360x900`) and phone (`390x844`) Playwright walkthroughs across `/` and all 4 beats (`348ms` triage, `10/10` cited bullets flashed, `400ms–983ms` Beat 3 verifier cards with code, `514ms` confirmed erratum with image + code, `0` horizontal overflow, `0` uncaught console errors).

### Phase 3 — Numbers (`n = 19`, MIT OCW 6.041)
- **Evaluation CLI & Verifier Parser Fixes (`eval/run.py`, `eval/tests/test_harness.py`, `api/app/ai/factory.py`, `api/tests/test_openai_compat.py`, `api/app/verifier/answers.py`, `api/tests/verifier/test_answers.py`):**
  - Added `--stages` CLI alias alongside `--only` in `eval/run.py` with regression coverage in `test_cli_stages_alias_selects_sections`.
  - Fixed `make_openai_compat` in `api/app/ai/factory.py` to propagate `max_retries=settings.ai_max_retries` and `rate_limit_wait=95.0`.
  - Made `_EvalError` inherit from `AnswerParseError` and added function arity guards in `api/app/verifier/answers.py` so malformed combinatorics (`binomial(48)`, `48 choose 22`, `1/0`) raise `AnswerParseError` instead of crashing `evaluate()` with `IndexError`.
- **Gold Set & Phase 3 Proof Artifacts (`eval/gold_6041_quiz1.json`, `docs/PROOF.md`, `docs/proof_6041_chart.svg`, `docs/proof_6041_chart.png`):**
  - Built deterministic rule-based gold set across all finite-numerical leaf questions in `6041_quiz1_spring_2009.pdf` (13) and `6041_quiz1_fall_2010.pdf` (6) -> `n = 19` with official OCW solution values.
  - Ran `eval.run --stages answers,baseline,coverage,cost` (`gemini-3.1-flash-lite` on Q&A/baseline, `gemini-3.5-flash-lite` on course ingest/notes, `2026-12-04`): Lemma (RAG + Verifier On) **94.7% (`18/19`)** vs Lemma (Verifier Off) **89.5% (`17/19`)** (`+5.2 pts` lift, `fa10-1.8` corrected `81/286` -> `27/101`) vs Plain Chat **89.5% (`17/19`)** (`k = 2` failures: `sp09-1e` returned unevaluated `C(48, 22) / C(52, 26)` and `sp09-3f` hit an OCW solution key arithmetic typo `11/12` vs true `11/3`) vs No-RAG **84.2% (`16/19`)** (`+10.5 pts` RAG+verifier lift). Slide coverage: **61.22% (`30/49`) cited**, `19` (`38.78%`) explicitly skipped, **`0` missing** (`59.2%` / `20` silently omitted in Plain Chat); course cost `$0.00` free tier (`1,185,698` in / `114,077` out tokens, `1,448.15 s` wall time).

### Phase 4 & Phase 5 — Deployment Hardening & Submission Package
- **Production Security & Abuse Guardrails (`api/app/rate_limit.py`, `api/app/config.py`, `api/app/ai/factory.py`, `api/app/ai/tracking.py`, `api/app/papers/verifying.py`, `api/app/main.py`, `api/app/worker.py`, `api/app/auth/access.py`, `api/app/deps.py`, `api/app/routers/*.py`):**
  - Added `AI_DAILY_SPEND_CAP_USD` and `AI_DAILY_CALL_CAP` UTC daily limits in `check_spend_cap` (`TrackedLLM`).
  - Added thread-safe sliding-window `IPRateLimiter` (`AI_RATE_LIMIT_PER_MINUTE=30`, `AI_RATE_LIMIT_PER_HOUR=200`) returning HTTP `429` + `Retry-After` across all 15 AI/embedding HTTP routes (`papers`, `notecheck`, `study_notes`, `explanations`, `ingest`, `quiz`).
  - Added startup and runtime guards (`assert_safe_verifier_sandbox`, `sandbox_for`) refusing `LocalSubprocessSandbox` when `ENVIRONMENT=production` and `VERIFIER_ENABLED=true`.
  - Added `DEMO_ONLY` mode (`demo_only` in `Settings` / `Access` / `deps.py` / `courses.py` / `quiz.py`) blocking course creation, document uploads, and persistent writes while leaving reads and stateless Beat 3–4 checks active (`docker-compose.yml`, `api/.env.production.example`, `docs/DEPLOY.md`).
- **Submission Assets & Stale-Doc Cleanups (`README.md`, `STATUS.md`, `mcp/README.md`, `web/README.md`, `docs/architecture_slide.svg`, `docs/architecture_slide.png`, `docs/demo.gif`, `docs/PITCH_DECK.md`):**
  - Recorded 8-frame signed-out walkthrough GIF (`docs/demo.gif`) and rendered 16:9 architecture diagram (`docs/architecture_slide.png`).
  - Rewrote `README.md` with demo GIF, 3-line pitch, real-vs-mocked table, Phase 3 Proof chart/table, Mermaid architecture, and run steps; removed stale placeholders across `STATUS.md`, `mcp/README.md`, and `web/README.md`; added 5-slide pitch guide (`docs/PITCH_DECK.md`).
