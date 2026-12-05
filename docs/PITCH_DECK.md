# Lemma 5-Slide Pitch Deck & 2-Minute Rehearsal Guide

See also: [docs/DEMO_SCRIPT.md](DEMO_SCRIPT.md), [docs/PROOF.md](PROOF.md), [docs/architecture_slide.png](architecture_slide.png), [README.md](../README.md).

---

## Slide 1 — Problem & One-Liner (0:00–0:20)
- **Headline:** **Study from your own slides. Miss nothing. Trust every answer.**
- **The pain:** Exam week means 300 slides and stacks of past papers. Plain LLM chats silently skip slides without warning and state wrong probability answers with high confidence.
- **On screen:** Landing page → click **"Try the demo"** (no login wall) → opens MIT OCW **6.041 Probabilistic Systems Analysis** (`CC BY-NC-SA 4.0`).

## Slide 2 — The Four-Beat Solution (0:20–1:15)
1. **Beat 1 (Triage):** *"Exam in 6 hours"* ranks topics by expected marks/hour, draws the budget cut-off, and links every row straight to its topic notes.
2. **Beat 2 (Cited Notes + Coverage Proof):** Every bullet clicks open the exact PDF slide box via HTTP `Range`; the 4-bucket coverage bar proves **0 silently missing slides (`100%` accounted for)** (`61.22%` cited + `38.78%` skipped with explicit reasons).
3. **Beat 3 (Candidate-Blind Code Verifier + Slide Errata):** Re-computes numeric answers in Python *without seeing the candidate answer*, shows collapsible code/output, and surfaces slide errata with cropped PNGs.
4. **Beat 4 (Read-Only AI Note Checker):** Checks student margin notes against slides in a separate dashed panel — never editing student writing.

## Slide 3 — Technical Depth & Architecture (1:15–1:40)
- **Visual:** Embed [architecture_slide.png](architecture_slide.png)
- **4 Core Engineering Pillars:**
  1. **DB-Backed Job Queue:** Postgres `SELECT ... FOR UPDATE SKIP LOCKED` (SQLite CAS in dev) with lease expiry, retries, content-hash `llm_cache`, daily UTC spend/call caps, and per-IP rate limiting.
  2. **Deterministic Grounding:** Multi-slide vector + gutter layout splitting, hybrid BM25 + vector search, and server-side uncited-bullet filtering + coverage audit.
  3. **Candidate-Blind Verifier Sandbox:** Startup refuses `LocalSubprocessSandbox` in production; isolated Docker + `gVisor runsc` (`--network none --read-only`, 512 MB, 1 CPU, 64 PIDs, 10 s cap).
  4. **Exam Intelligence:** 4-param BKT + FSRS spaced review + recency-weighted exam triage.

## Slide 4 — Measured Proof (`n = 19`, MIT OCW 6.041, 2026-12-04) (1:40–1:55)
- **Visual:** Embed [proof_6041_chart.png](proof_6041_chart.png)
- **Key numbers (`gemini-3.1-flash-lite` QA arms, `gemini-3.5-flash-lite` course slice):**
  - **Accuracy:** **94.7% (18/19)** Lemma (RAG + Verifier) vs **89.5% (17/19)** Plain Chat & Verifier-Off (**+5.2 pts** lift; fixed `fa10-1.8` `81/286` → `27/101`) vs **84.2% (16/19)** No-RAG (**+10.5 pts** lift).
  - **Plain-chat failure (`1 of 2`):** `sp09-1e` returned unevaluated `C(48, 22) / C(52, 26)` (and `No-RAG` miscalculated `23/4998`), whereas Lemma solved **`46/833`**. *(And all arms + verifier caught an actual typo `11/12` vs `11/3` in OCW's Spring 2009 Quiz 1 `3(f)` PDF.)*
  - **Coverage:** **0 missing slides** (`100%` accounted) vs **`20/49` (`40.8%`) silently omitted** by Plain Chat.
  - **Cost:** **`$0.00`** free tier (`1,185,698` in / `114,077` out tokens across 49 slides & 3 exams).

## Slide 5 — Safety, Honesty & Next (1:55–2:00)
- **What's real vs mocked:** Real Gemini runs across ingestion, notes, eval & Beat 1–4 cache; clearly labelled planted erratum on `6041_lecture_03.pdf` Slide 3 (since L1–L5 real check had 0 errors); typed Beat 4 notes active while Bangla+English ink OCR awaits field samples.
- **Cold User Test Slots (fill before submitting):**
  - `Testers (3–5 classmates):` _[fill names/roles]_
  - `Median time to first useful answer:` _[fill seconds]_
  - `Selected quote:` _"[fill quote]"_
- **Prior-work disclosure:** Pre-hackathon repo tagged `pre-hackathon` (`56d18f1`); hackathon additions listed in [CHANGELOG.md](../CHANGELOG.md).

