# Lemma Phase 3 Evaluation Proof (MIT OCW 6.041)

**Benchmark metadata:**
- **Date:** 2026-12-04 (`22:44:11 UTC`)
- **Course slice:** MIT OCW 6.041 (`d5b23389-c39c-44a2-9354-dd3f7e77d661`) — 5 lecture decks (`6041_lecture_01.pdf`–`05.pdf`, 49 slides) + 3 Quiz 1 past papers (`spring_2009`, `fall_2009`, `fall_2010`)
- **Models:** `gemini-3.1-flash-lite` across all 5 Q&A evaluation arms + plain-chat baseline (`n = 19`, 139 calls); `gemini-3.5-flash-lite` for course ingestion & study notes (`cost` stage); `local-hash-512` embedder; `LocalSubprocessSandbox`
- **Gold set & rule (`n = 19`):** [gold_6041_quiz1.json](file:///e:/Projects/PrepHelp/eval/gold_6041_quiz1.json) — every leaf question with a finite numerical answer across `6041_quiz1_spring_2009.pdf` (13) and `6041_quiz1_fall_2010.pdf` (6), using official MIT OCW solution values (`fall_2009` is excluded as a third paper because 9/10 of its leaves are symbolic expressions). Excludes conceptual MCQs, symbolic-parameter formulas (`1(b)`), proofs/counterexamples (`2.1–2.3`), yes/no items (`2(b), 3(c)`), and whole-PMF distributions (`1.1, 1.5, 3(a), 3(b), 3(g), 3(h)`).

---

## Proof Chart

![Lemma Phase 3 Benchmark Chart](file:///e:/Projects/PrepHelp/docs/proof_6041_chart.png)

---

## Proof Summary Table

| Metric / Arm | Result | 95% CI / Detail | Notes |
|---|---|---|---|
| **Lemma (RAG + Verifier On)** | **94.7% (18/19)** | `[75.4%, 99.1%]` | Verifier fixed `fa10-1.8` (`81/286` → `0.2673267327`), overturned 0 right answers; `17` agreed, `1` disagreed (fixed), `1` unverifiable (`sp09-1e`) |
| **Lemma (RAG + Verifier Off)** | **89.5% (17/19)** | `[68.6%, 97.1%]` | `+5.2 pts` verifier lift with RAG (`+10.5 pts` vs No-RAG + Verifier) |
| **Plain Chat (Whole Course, No Verifier)** | **89.5% (17/19)** | `[68.6%, 97.1%]` | Received 100% of course text (`44,609` chars, untruncated); `k = 2` failures (`sp09-1e`, `sp09-3f`) |
| **No RAG + Verifier On** | **84.2% (16/19)** | `[62.4%, 94.5%]` | `+0.0 pts` verifier lift without RAG; failed `sp09-1e` (`23/4998`), `fa10-1.3` (`126/361`), `sp09-3f` (`11/3`) |
| **No RAG + Verifier Off** | **84.2% (16/19)** | `[62.4%, 94.5%]` | Baseline bare prompting without course retrieval |
| **Slide Coverage — Lemma Notes** | **61.22% cited (`30/49`)** | **`0` missing (`100%` accounted for)** | `19` (`38.78%`) skipped with explicit reasons (admin/outline/unfinished lecture examples); `0` invalid citations dropped |
| **Slide Coverage — Plain-Chat Notes** | **59.2% cited (`29/49`)** | `20` silently omitted | `22` note points generated; `20` of `49` slides never cited |
| **Cost per Course Slice (49 slides, 3 exams)** | **`$0.00`** *(Free Tier)* | `899` calls, `1,185,698` in / `114,077` out tokens | `1,448.15 s` job wall time (`42` pipeline jobs, `3,345.89 s` model time) |
| **Phase 3 Eval Benchmark Cost (`n = 19`)** | **`$0.00`** *(Free Tier)* | `139` calls, `465,638` in / `57,918` out tokens | `616.61 s` eval latency (`671.39 s` across `answers` arm timing) |

---

## Side-by-Side Demo Failure & Self-Correction Examples

### 1. Real Plain-Chat Failure (`1 of 2` failures on this set): `sp09-1e` (Spring 2009 Quiz 1, Q1e)

- **Question:** *"A well-shuffled deck of 52 cards is dealt evenly to two players (26 cards each). What is the probability that player 1 gets all the aces?"*
- **Official OCW Gold Answer:** `46/833` ($\approx 0.055222$)

| Arm | Final Answer | Status | Observed Behaviour |
|---|---|---|---|
| **Plain Chat (Baseline)** | `C(48, 22) / C(52, 26)` | **WRONG** (`1 of 2` failures) | Returned an unevaluated symbolic formula (`C(48, 22) / C(52, 26)`) rather than computing the reduced fraction or decimal value. |
| **No RAG (Baseline)** | `23/4998` | **WRONG** | Arithmetic simplification error in denominator (`10x` too small). |
| **Lemma (RAG)** | `46/833` | **OK** | Grounded in Lecture 1 Slide 3 (`Discrete Uniform Law`), canceled factorials step-by-step `(26*25*24*23)/(52*51*50*49)`, and emitted the exact reduced fraction `46/833`. |

*(Note: When `rag_verify` checked `sp09-1e`, the generated Python script printed `"unit": null` without `json.dumps` and exhausted 3 sandbox attempts, so Lemma marked it `unverifiable` rather than overturning the correct `46/833` answer.)*

### 2. Verifier Catch-and-Fix (`+5.2 pts` Lift): `fa10-1.8` (Fall 2010 Quiz 1, Problem 1.8)

- **Question:** *"Given that Stephen's commute took at most as long as Jon's, what is the conditional probability that Jon waited 3 minutes for his train?"* (MIT OCW Gold: `27/101`, $\approx 0.2673$)
- **Lemma (RAG, Verifier Off):** Drafted `81/286` (**WRONG** — accidentally summed `P(S <= 20) = 192/243` twice instead of `192/243 + 232/243 + 242/243 + 243/243` when computing `P(S <= J)`).
- **Lemma (RAG, Verifier On):** Without seeing `81/286`, generated a clean `fractions.Fraction` Python script computing `P(X = 3 and S <= J) / P(S <= J) = 0.2673267327` (`27/101`), detected `disagrees` (`0.2832 != 0.2673`), and replaced the draft answer with the verified **`0.2673267327`** (**OK**).

### 3. Honest Audit of the Second Plain-Chat / All-Arm Failure (`sp09-3f`)

- **Question (`sp09-3f`):** Coin with `P(H) = 3/4` tossed independently until `11` heads appear; find `E[R]` for tails `R`.
- **Measured Result vs OCW Solution File:** **Every arm** (`plain_chat`, `lemma_verifier_off`, `lemma_verifier_on`, `no_rag_*`) **plus the Python verifier** computed **`11/3`** (`3.6667`), whereas MIT OCW's official Spring 2009 Quiz 1 Solutions PDF (`p. 10`) prints `11 x 1/(3/4) - 11 = 11/12 = .9167` — an arithmetic typo in OCW's published solution (`44/3 - 11 = 11/3`, not `11/12`).
- We preserve `"gold": "11/12"` verbatim in `eval/gold_6041_quiz1.json` (and report **18/19 = 94.7%** vs **17/19 = 89.5%** strictly against the official OCW key) rather than modifying the gold file post-hoc.
