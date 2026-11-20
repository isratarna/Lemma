# `app.learning`: learner model and planning

Pure Python: dataclasses in, dataclasses out. No database, no HTTP, no LLM calls, no clock
reads (every function takes `today` / `now`), and no randomness, so the same inputs always
give the same outputs. Everything public is re-exported from `app.learning`.

| Module | Does | Main entry points |
|---|---|---|
| `bkt.py` | Bayesian Knowledge Tracing: per-topic mastery, and fitting its parameters | `update`, `mastery`, `trace`, `TopicKnowledge`, `fit_bkt` |
| `srs.py` | FSRS spaced repetition (wraps `fsrs`), and the mistake bank | `FSRSScheduler`, `CardState`, `Grade`, `due_counts_by_day`, `mistake_to_card` |
| `trends.py` | Past-paper topic analytics, next-exam prediction, and its backtest | `analyse_trends`, `backtest_topic_prediction` |
| `gain.py` | The study-gain model shared by the planner and triage | `time_constant`, `mastery_after`, `marks_per_hour` |
| `planner.py` | Day-by-day study plan up to the exam | `build_plan` |
| `triage.py` | "N days, H hours left": ranked list with a cut-off line | `triage`, `slide_items` |

How they connect:

```
past papers --> trends.analyse_trends --> TrendReport.exam_weights() --+
quiz attempts --> bkt (TopicKnowledge.p_known) -------------------------+--> planner.build_plan
SRS cards --> srs.due_counts_by_day ----------------------------------- +     triage.triage
note checker / quiz mistakes --> srs.mistake_to_card --> new SRS cards
```

## 1. Knowledge tracing (`bkt.py`)

**Why BKT first.** It has four parameters per topic, each with a plain meaning, so the app can
say "about 72% likely you know this" and explain why. Updates are closed-form and work from the
first answer. It copes with the few attempts per topic a student makes in exam week, where Deep
Knowledge Tracing, PFA or IRT need much more data. It is also the standard baseline (Corbett &
Anderson, 1995) for the write-up. Anything that outputs a per-topic mastery probability can
replace it later without touching the planner or triage.

**Model.** Hidden state per topic: known / not known.

- `P(L1) = p_init`, `P(correct | known) = 1 - p_slip`, `P(correct | not known) = p_guess`.
- After an attempt: Bayes on the evidence, then learning,
  `P(L next) = post + (1 - post) * p_learn`.
- **Partial credit** `c` in [0, 1] is *virtual evidence*: likelihood
  `c * P(correct | state) + (1 - c) * P(wrong | state)`. It matches the binary rule at 0 and 1,
  and mastery is monotone in `c`.
- `BKTParams` validates `p_slip + p_guess < 1`. Otherwise knowing a topic would make a correct
  answer less likely.

**Fitting** (`fit_bkt(sequences)`): one sequence of outcomes per student for one topic, oldest
first. It runs MAP expectation-maximisation (Baum-Welch on a 2-state HMM, with scaled
forward-backward) from 5 fixed starting points and keeps the run with the best log posterior.

- Priors (Beta): init with mode 0.2, learn 0.1, slip 0.1, guess 0.2. They are weak, worth about
  5 to 10 attempts. With no data the fit returns `DEFAULT_PARAMS`, which equals the prior modes.
- Clamps: init [0.01, 0.95], learn [0.01, 0.6], slip [0.01, 0.3], guess [0.01, 0.4]. These
  block the well-known degenerate solutions.
- On 500 synthetic students × 10 attempts, the tests recover each parameter within ±0.05.

## 2. Spaced repetition (`srs.py`)

We use the maintained **py-fsrs** package (`fsrs==6.3.3`, FSRS-6, 21 default weights). It
installs on Python 3.14 with no heavy dependencies. Only `srs.py` imports it. Everything else
uses our own `Grade`, `CardState`, `ReviewOutcome` and the `Scheduler` protocol, so the engine
can be swapped out.

FSRS in brief. Each card has a stability `S` (the number of days until recall drops to 90%) and
a difficulty `D` in [1, 10]. Recall probability after `t` days is
`R = (1 + F·t/S)^(-w20)`, with `F = 0.9^(-1/w20) - 1`. The next interval is the `t` at which
`R` equals the desired retention (0.9, so the interval equals `S`). A successful review
multiplies `S` by `1 + e^w8 · (11 - D) · S^-w9 · (e^(w10(1-R)) - 1)`, adjusted for Hard or
Easy. Again lowers `S` and sends the card through short relearning steps. The tests check the
first two reviews against these formulas computed independently: Good gives 2 days, then 11.

- Defaults: learning steps of 1 min and 10 min, a relearning step of 10 min, desired retention
  0.9, and **fuzzing off** (deterministic).
- `review(state, grade, now, not_after=exam)` caps the due date at the exam, since a review
  scheduled after it is useless.
- `preview(state, now)` returns what each button would do, for the "Good · 3d" labels.
- `due_counts_by_day(states, start, end, tz)` produces the planner's `reviews_due` input.
  Overdue cards count on `start`. Pass the student's timezone.
- All datetimes must be timezone-aware. They are stored in UTC.

**Mistake bank.** `mistake_to_card(CaughtMistake)` returns a `MistakeCard` with front, back,
source, topic and slide links, and a new `CardState` due when the mistake was caught. The front
shows the prompt plus "You wrote: …". The back shows the correction, the explanation and
"Source: slide N". `card_id` is a stable hash of topic, document, page and the normalised
prompt and correction, so catching the same mistake twice gives the same ID. Upsert on it.

## 3. Past-paper analytics (`trends.py`)

Input: `PaperQuestion(paper_id, year, topic_ids, marks, term=0)`. `term` orders sittings within
a year. A question with several topics splits its marks equally between them. Questions with
no topics count towards paper totals and are reported as `unmapped_marks_share`.

Per topic (`TopicTrend`):

| Field | Meaning |
|---|---|
| `papers_with_topic`, `frequency` | Papers containing it, and that count as a share of all papers |
| `total_marks`, `marks_share` | Its marks, and its share of all marks (pooled) |
| `trend_score` | Recency-weighted mean of its per-paper share of marks. A paper's weight is `0.5^(age / half_life)`, with age counted in sittings before the latest (half-life 3). This is the expected share of the next paper. |
| `trend_slope`, `direction` | Least-squares slope of the per-paper share per sitting (needs 3+ sittings). Rising or falling beyond ±1 point per sitting. |
| `last_seen`, `sittings_since_seen` | When it was last examined |
| `predict_score` | Recency-weighted probability of appearing in the next paper, `(Σ w·present + 0.5) / (Σ w + 1)`. Topics are ranked by this. |

`TrendReport.exam_weights()` gives the `trend_score` values normalised to sum to 1. These are
the `exam_weight` inputs for the planner and triage.

**Backtest** (`backtest_topic_prediction(questions, k, mode)`): for the write-up. Each paper is
held out in turn, the top-`k` predicted topics are compared with the topics actually on it, and
the result reports mean precision@k and recall@k. Two baselines sit alongside: "most frequent
topics", and the expected precision of a random guess.

- `mode="leave_one_out"` trains on all other papers, weighting each by its distance in sittings
  from the held-out paper.
- `mode="rolling"` trains only on earlier sittings. This is the honest "predict the next exam"
  number, and the one to quote.

## 4. Gain model (`gain.py`)

Mastery approaches 1 with diminishing returns:

```
m(t) = 1 - (1 - m0) · e^(-t/τ),    τ = hours_to_learn / ln 10
```

So `hours_to_learn` means the hours to go from 0 to 90% mastery. The marginal value of an hour
is `exam_weight × (1 − mastery) × learnability`, with `learnability = 1/τ`. Because the gain is
concave, handing out small blocks greedily to the highest marginal value is optimal for
independent topics (water-filling).

The model treats BKT's `p_known` as the mastery level. That is a modelling shortcut, not a
claim that BKT's state is continuous.

## 5. Planner (`planner.py`)

```python
build_plan(*, today, exam_date, hours_per_day, topics: Sequence[PlanTopic],
           reviews_due: Mapping[date, int] | None = None,
           day_overrides: Mapping[date, float] | None = None,
           config: PlannerConfig | None = None) -> StudyPlan
```

It plans the days in `[today, exam_date)`. Each day runs in this order:

1. SRS reviews, sized at `seconds_per_review` (30 s) per card and rounded up to 5 minutes. They
   are capped at `max(review_slot_minutes=20, 40% of the day)`, and any backlog carries over.
2. Spaced recaps: 15 minutes on a topic 1, 3 and 7 days after it was first studied, capped at
   30% of the day.
3. Greedy 45-minute learning blocks, each going to the best marks-per-hour topic:
   - **Prerequisites.** A topic is studied only once each prerequisite reaches 60% projected
     mastery. A blocked topic lends its value to the prerequisites it is waiting on, giving the
     reason "Prerequisite for X". Unknown prerequisite IDs are ignored, and cycles raise
     `ValueError`.
   - **Interleaving.** The same topic never runs twice in a row while an alternative exists,
     and gets at most 2 blocks per day unless nothing else is left. Forced repeats are merged
     into one longer block.
   - **Stopping.** A topic stops getting time once it reaches 95% projected mastery. Spare time
     is reported (`unused_minutes` plus a note), not filled with busywork.

The last day, when there are 2+ days, is a **light day**: 50% of the hours, with reviews,
recaps and short reviews of the top 3 topics by weight, and no new material.

Edge cases:

- **Exam tomorrow:** one full day, not a light day.
- **Exam today:** no days, plus a note pointing to triage.
- **Exam in the past:** `ValueError`.
- **Zero hours:** empty days, plus a note.

`StudyPlan` contains:

- the `days` (`DayPlan`: `date`, `capacity_minutes`, `is_light_day`, and `blocks`, each a
  `PlanBlock` with `date`, `kind`, `topic_id`, `minutes`, `reason`, `mastery_before`/`after`,
  `expected_gain`, `unlocks` and `review_cards`);
- `projected_mastery`;
- `expected_score_before`/`after`, both `Σ weight × mastery`;
- `unused_minutes`, `unscheduled_reviews`, `topics_not_covered` and `notes`.

`to_dict()` returns JSON-ready output with ISO dates. `PlanBlock.topic` is `"review"` for SRS
blocks.

## 6. Triage (`triage.py`)

```python
triage(items: Sequence[TriageItem], *, hours_total, days=None, target_mastery=0.8,
       min_minutes=10, granularity_minutes=5) -> TriageResult
```

Each item is costed as the minutes needed to reach `target_mastery`, rounded up to 5. It is
valued at `weight × (mastery_after − mastery)` and ranked by marks per hour. The budget is
filled from the top. The item that straddles the line gets the remaining minutes (if at least
10), and everything after it is below the line.

`TriageResult` contains:

- `entries` (each with `minutes_needed`, `minutes_allocated`, `above_cutoff`, `partial` and a
  `reason`);
- `cutoff_rank`, the rank after which to draw the line;
- `expected_gain` and `gain_below_cutoff`;
- `already_strong`.

`slide_items(topics, slides_by_topic, slide_weights=..., slide_labels=...)` splits each topic
into per-slide items. Weight and time are shared across the slides, equally or by relative
weight, so the list can point at actual slides.

## Persisting state (next phase)

Store inputs and raw logs, and recompute derived values. Everything here is cheap.

| What | Suggested storage |
|---|---|
| Attempt log | Table `attempts(user_id, topic_id, question_id, credit float 0..1, answered_at)`. This is the source of truth. |
| Mastery | `topic_knowledge(user_id, topic_id, p_known, attempts, credit_total, updated_at)` from `TopicKnowledge.to_dict()`. Update it incrementally with `observe()` on each attempt, and rebuild it from the log whenever parameters change. |
| BKT params | `bkt_params(course_id, topic_id, p_init, p_learn, p_slip, p_guess, n_obs, fitted_at)` from `BKTParams.to_dict()`, fitted across all students of a course in a background job. Until a topic has data (say 50+ attempts), use `DEFAULT_PARAMS`. |
| SRS cards | `cards(id, user_id, topic_id, front, back, source, document_id, page, origin_id, state JSONB)`, with `state` from `CardState.to_dict()` (it carries `"v": 1`). Index `due` as a real column, copied from `state["due"]`, for "what's due" queries. For mistake cards, use `MistakeCard.card_id` as a unique key per user. |
| Review log | `card_reviews(card_id, grade, reviewed_at, retrievability_before, interval_seconds, due)` from `ReviewOutcome.log_dict()`. Keep it, so personal FSRS weights can be fitted later with `fsrs.Optimizer`, which needs torch and is not installed. |
| FSRS config | Per user, or global, from `FSRSConfig.to_dict()`. |
| Trends | Recompute from `PaperQuestion` rows when a paper's topic mapping changes, and cache the `TrendReport`. It is cheap. |
| Plans | Do not store the maths. Recompute on demand, or nightly, from the current inputs, then cache `StudyPlan.to_dict()` keyed by its inputs. Store user overrides (`day_overrides`, exam date, `hours_per_day`) as settings. |

All dataclasses are frozen. Pydantic v2 can validate or serialise them directly (for example,
`TypeAdapter(PlanTopic)`) if the API wants response models.

## Tests

`api/tests/learning/` covers:

- BKT hand-computed cases, monotonicity, parameter recovery, priors and clamps;
- FSRS reference formulas, growing and resetting intervals, JSON round trips, timezones and the
  mistake bank;
- trend ranking on a synthetic dataset, and the backtest on a hand-computed toy case;
- planner caps, ordering, prerequisites, reviews, light day and edge cases;
- triage cut-off, partial items and slides;
- hypothesis property tests for BKT bounds and monotonicity, planner invariants (daily cap,
  prerequisites, review accounting) and triage invariants.
