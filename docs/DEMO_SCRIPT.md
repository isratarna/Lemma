# Lemma 3-Minute Demo Script & Hackathon Spec

**Baseline commit:** `pre-hackathon` (`56d18f1`)
**Demo course:** MIT OCW 6.041 Fall 2010 (Probabilistic Systems Analysis and Applied Probability)
**Feature freeze:** End of Phase 2

---

## 0. Hackathon Rules & Provider Checklist

- [ ] Verify hackathon rules on pre-existing code disclosure (`git tag pre-hackathon` + `CHANGELOG.md`).
- [ ] Verify submission format (video length, slide deck count, live URL requirement, repo visibility).
- [ ] Verify sponsor API requirements / free-credit rules vs. rubric weights.
- **AI provider choice (current local `api/.env`):** `AI_BACKENDS=gemini,ollama` with `GEMINI_API_KEY` (`smart` overridden to `gemini-3.5-flash-lite`; `LocalEmbedder` for embeddings). Upgrade or switch to Claude (`ANTHROPIC_API_KEY`) if budget/rules allow.

---

## 1. The 3-Minute Demo Script (Four Beats)

**Setup before recording / live stage:** Signed-out browser (or incognito) on the landing page with `DEMO_COURSE_IDS` pointing to the seeded MIT 6.041 course, and exact demo inputs already warmed in `llm_cache`.

### Opening (0:00 – 0:20) — Landing Page
- **Click:** Land on `/` -> click **"Try the demo"** (opens 6.041 directly without sign-in).
- **On screen:** One-line pitch (*"Study from your own slides. Miss nothing. Trust every answer."*), CC BY-NC-SA 4.0 MIT OCW attribution banner, and the 6.041 course workspace.

### Beat 1: Triage ("Exam in __ hours") (0:20 – 0:55)
- **Clicks:** From 6.041 course page -> click **Triage / Short on time** (`<= 2` clicks) -> enter `6` in **"Exam in __ hours"** -> submit / auto-rank.
- **On screen:**
  - Ranked topics ordered by expected marks gained per hour, backed by 6.041's 9 past exams.
  - Plain-language tooltip explaining how priority is computed (no BKT/FSRS jargon).
  - Prominent dashed **Cut-off line** separating what fits in 6 hours from what to consciously skip.
- **Click:** Click the #1 ranked topic row.
- **Transition:** Navigates directly to that topic's cited study notes.

### Beat 2: Cited Notes + Coverage Proof (0:55 – 1:40)
- **On screen (Study Notes):** Concise topic revision bullets with inline slide citation chips (`[1·4]`, etc.).
- **Click:** Click a citation chip on a bullet.
- **On screen (PDF Reader):** Reader opens directly to that exact slide page (loaded via Range/streamed PDF), scrolls the multi-slide region into view, and highlights/flashes the slide box.
- **Clicks:** Return to **Study notes** -> click **Check every slide** (Coverage).
- **On screen (Coverage):**
  - Segmented 4-bucket coverage bar (`cited`, `skipped`, `no_text`, `missing`) showing **0 `missing`** silent gaps.
  - Clickable `skipped` entries showing explicit reasons (e.g., title/admin slides) that jump to the slide.

### Beat 3: Code-Verified Answers + Slide Errata (1:40 – 2:25)
- **Clicks:** Open **Past papers** -> open Quiz 1 Spring 2009 `1(e)` in the **"Check my answer"** card (`"Quiz 1 '09 1(e) · Catch error"`) -> inspect candidate answer -> expand collapsible **Verification code & output**.
- **On screen (Verifier):**
  - Side-by-side baseline contrast from the Phase 3 benchmark (`n = 19`, `gemini-3.1-flash-lite`, `2026-12-04`, see [PROOF.md](file:///e:/Projects/PrepHelp/docs/PROOF.md)): **1 of 2** real plain-chat failures (`sp09-1e`: plain chat returned unevaluated `C(48, 22) / C(52, 26)` while unverified drafts risk arithmetic slips like `299/20825` or `23/4998`, vs. true `46/833`), alongside verifier self-correction (`fa10-1.8`: `81/286` → `27/101`, raising accuracy `+5.2 pts` to `94.7%`).
  - ✅/❌ verdict badge, computed reference value, and collapsible Python script + sandbox output showing the code-writing model **never saw** the candidate answer.
- **Clicks:** Open **Slide mistakes** (Errata).
- **On screen (Errata):**
  - At least one confirmed (or clearly labelled) slide error showing the **slide image**, **the slide says** vs. **re-computed** value, and **Confirmed / Dismissed** status.

### Beat 4: Read-Only AI Note Checker (2:25 – 3:00)
- **Clicks:** Open a 6.041 deck in the reader -> type (or draw, if ink passes Phase 2 quality check) a margin note containing one deliberate conceptual/formula mistake beside a slide -> click **Check my notes: page N** (on an owned/sandboxed demo copy or enabled demo flow).
- **On screen:**
  - Student's left/right margin pad remains **untouched** (never rewritten).
  - Separate dashed **Checker** panel underneath flags the mistake, quotes the exact student phrase, links the contradicting slide chip, and creates a spaced-repetition mistake card.

---

## 2. Prioritized Task List (P0 / P1 / P2)

Drop order if time runs short: **ink note checker -> user test -> benchmark down to 10 questions -> Plan A to Plan B -> errata view down to 1 curated example**. Never drop: real-model run, verifier beat, README, or 2-minute video.

| Priority | Phase | Task |
|---|---|---|
| **P0** | 0 | Demo script, `pre-hackathon` git tag, changelog, provider/rules lock |
| **P0** | 1 | `make_storage(settings)` in `api/app/main.py` + hard spend guard on `llm_calls` |
| **P0** | 1 | Real-model 6.041 slice bring-up (5 decks, 3 exams), stage checks, `smoke_real.py` |
| **P0** | 2 | Beat 1 UI polish: prominent `"Exam in __ hours"`, `<= 2` clicks, row->notes links, plain tooltip |
| **P0** | 2 | Beat 2 UI polish: 4-bucket coverage bar, Supabase PDF streaming/Range verification |
| **P0** | 2 | Beat 3 UI polish: `"Check my answer"` card + collapsible verifier script/output; errata view |
| **P0** | 2 | Beat 4 typed note checker verified end-to-end + landing page `"Try the demo"` + cached demo inputs |
| **P0** | 3 | Gold numeric set (20–30 Qs from 2 exams; P1 down to 10 if short) + `--only answers,baseline,coverage,cost` + chart/table |
| **P0** | 4 | Deploy (Plan A: Supabase + Fly + Vercel + sandbox VM; **P1 fallback** to Plan B single VM `docker-compose.yml`), rate limit + daily spend cap, no `LocalSubprocessSandbox` on public URL |
| **P0** | 5 | Rewrite `README.md` (GIF, Proof numbers, architecture), fix stale docs, 2-min video (x2), 5-slide deck, submission form & prior-work disclosure |
| **P1** | 2 | Errata view with slide image crop + `confirmed` status (can shrink to 1 curated example if short) |
| **P1** | 5 | Architecture slide (job queue, grounding, sandbox, BKT/FSRS) + 3 rehearsals |
| **P2** | 2 | Mixed Bangla+English ink note checker evaluation (10 handwritten samples; ship only if most usable) |
| **P2** | 5 | 3–5 classmate cold user tests (1 quote + 1 metric) |

---

## 3. Phase 1 Gate Notes & Phase 2 Handoff Caveats

- **6.041 Slice Verified (`d5b23389-c39c-44a2-9354-dd3f7e77d661`):** `smoke_real.py --require-checked --check-verifier` exited `0` (all 11 checks `[PASS]`).
- **Gemini 429 fallback latency:** With `AI_BACKENDS=gemini,ollama`, `FallbackLLM` sets `gemini.rate_limit_wait = 0.0`, so any Gemini 429 routes straight to slow local CPU Ollama (`qwen2.5:7b` took `223.7s` on 1 notes call). Prefer `AI_BACKENDS=gemini` (or remove slow CPU fallbacks) before live/batch runs so 429s wait briefly instead of stalling.
- **Signed-out Beat 3 (`POST /verify-answer`):** `deps.get_current_user` blocks anonymous `POST` requests even on `DEMO_COURSE_IDS` (unlike GET demo reads), so Phase 2 must either explicitly allow anonymous safe `verify-answer` on demo courses (with rate/spend caps) or serve cached/precomputed checks cleanly.
- **Segmentation edge cases:** Quiz 1 `2010 Fall` Q `1.2` and `2009 Fall` Q `B.1` missed scenario stems during segmentation; the verifier safely stayed `none`/`unverifiable` (never `disagrees`). Curate verified numerical examples like `2009 Spring` Q `1(e)` / `B.2` for Beat 3.
- **Errata on L1–L5:** L1–L5 yielded 0 disputes because worked examples on slides leave blanks for lecture; Beat 3 will either scan additional 6.041 lectures (L6–L25) for a real slide typo or use a clearly labelled planted example if needed.
