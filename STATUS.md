# Build status

Last updated: 4 December 2026 (`core-app-slice`, post-Phase 5 submission docs & Phase 4 code hardening).

Pre-hackathon baseline is tagged at `pre-hackathon` (`56d18f1`); hackathon work across Phases 0–5 is logged in [CHANGELOG.md](CHANGELOG.md).

---

## Summary

| Area | State | Evidence / Notes |
|---|---|---|
| Core app (courses, PDF/PPTX upload, PDF.js Range reader, left/right typed + ink pads, autosave) | **Done** | Works locally & with Supabase Auth + Storage (`206 Partial Content` / `416`) |
| Ingestion, multi-slide splitting, OCR, hybrid search & topic tree | **Done & verified on real Gemini** | 6.041 slice (5 decks → 49 slides, `0` OCR needed, visual split verified) |
| Cited study notes & 4-bucket coverage checker | **Done & verified** | `30/49` cited (`61.22%`), `19` skipped w/ explicit reason, **`0` missing (`100%` accounted)** |
| Past papers, topic mapping, trends & exam triage (`/courses/[id]/triage`) | **Done & verified** | 3 Quiz 1s (`45/45` leaves mapped); 1-click `"Exam in N hours"` ranked topics + cut-off |
| Candidate-blind code verifier & slide errata (`/papers`, `/errata`) | **Done & verified** | Phase 3 caught `fa10-1.8` (`81/286` → `27/101`); L1–L5 scan checked `39` slides (`0` false positives) + 1 labelled confirmed planted erratum |
| AI note checker (`check_notes` + stateless demo `preview`) | **Done & verified** | Typed notes tested end-to-end (5 right, 5 wrong; `margin_notes` untouched); signed-out scratchpad live on demo |
| Production safety hardening (Phase 4 code) | **Done** | Daily UTC spend/call caps (`AI_DAILY_*`), per-IP rate limiter (`HTTP 429`), `DEMO_ONLY` upload/write lock, startup refusal of `LocalSubprocessSandbox` in `ENVIRONMENT=production` |
| Phase 3 Proof benchmark (`eval/`) | **Done** | [docs/PROOF.md](docs/PROOF.md), [proof_6041_chart.png](docs/proof_6041_chart.png) (`n = 19`, `gemini-3.1-flash-lite`, **94.7% vs 89.5% plain chat**) |
| MCP server (`mcp/`, 26 tools, stdio + HTTP) | **Done** | `POST /courses/{course_id}/verify-answer` live; 64 MCP tests pass |
| Phase 5 submission assets (`README.md`, `demo.gif`, `architecture_slide.png`, `PITCH_DECK.md`) | **Done locally** | Needs human recording of 2-min video, cloud deploy with accounts, cold classmate user tests, and form submit |

---

## Latest Verification Counts

| Suite | Result |
|---|---|
| `api/` pytest (`pytest -rs`) | **560 passed, 8 skipped** (4 Postgres `TEST_DATABASE_URL`, 1 LibreOffice, 1 Docker, 2 Windows rlimits) |
| `api/` Ruff (`ruff check .` & `ruff format --check .`) | **Clean** (`169` files) |
| `api/scripts/tests` (`smoke_real.py` unit suite) | **37 passed** + live `smoke_real.py --require-checked --check-verifier` (**11/11 `[PASS]`** on 6.041) |
| `eval/` pytest & Ruff (`eval/tests`) | **62 passed**, **clean** (`23` files) |
| `mcp/` pytest & Ruff | **64 passed**, **clean** (`12` files) |
| `web/` lint, typecheck, Vitest, prod build, signed-out Chrome E2E | **Lint & typecheck clean, 217 passed (21 files), Next build clean**, desktop (`1360x900`) & phone (`390x844`) Playwright walkthrough passed (`0` errors, `0` overflow) |

---

## Left for Live Launch & Submission (Requires Cloud Accounts / Human Action)

1. **Cloud Deployment (Phase 4 Plan A or Plan B):**
   - **Plan A:** Provision Supabase (Postgres + `vector` + private `documents` bucket + Auth), Fly.io (`lemma-api` web + worker, `alembic upgrade head`), Vercel (`web/`), and optional separate TLS Docker/gVisor sandbox VM (or `VERIFIER_ENABLED=false`). Push to GitHub PR to run CI (`api-postgres` included), seed MIT 6.041, set `DEMO_COURSE_IDS`, and re-run `api/scripts/smoke_real.py` against the public URL.
   - **Plan B fallback:** Single Linux VM running `docker-compose.yml` with `DEMO_ONLY=true`, `DEMO_COURSE_IDS=<uuid>`, `AI_DAILY_SPEND_CAP_USD=5`, and `VERIFIER_ENABLED=false` (or remote sandbox host).
   - **Local machine blockers observed:** `docker`, `flyctl`, `vercel`, and `supabase` CLIs are not installed locally.
2. **Human Submission Tasks (Phase 5):**
   - Record the 2-minute demo video twice (see [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) and [docs/PITCH_DECK.md](docs/PITCH_DECK.md)) and run three timed rehearsals.
   - Run 3–5 cold classmate tests (capture 1 quote + 1 time-to-first-useful-answer metric).
   - Submit form with `pre-hackathon` prior-work disclosure (`CHANGELOG.md`) and verify all public links in an incognito browser.
