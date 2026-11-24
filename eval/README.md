# Lemma evaluation harness

Measures Lemma on a course, covering every metric in [PLAN.md](../PLAN.md) section 5, and
writes `report.md` and `report.json`.

> **Real numbers need two things this repo cannot supply:** a real API key
> (`ANTHROPIC_API_KEY`, or `AI_BACKENDS` with free-tier keys) and **your own hand-labelled
> data** (topic labels, gold answers, judged citations, ground-truth OCR text). Without a key
> the app uses a fake model, and every AI-dependent number is a placeholder: the report says so
> in a warning at the top. The synthetic course in `--fixture` mode exists to test the harness,
> and its numbers say nothing about Lemma.

## Run it

From the repository root, with the api virtualenv:

```bash
api/.venv/Scripts/python -m eval.run --course <course-uuid> \
    --labels my_labels.json --gold my_gold.json --ocr-gt my_ocr_gt/
```

The course is read from the database that `DATABASE_URL` / `api/.env` points at (the same one
the API uses), and the model is the one the API would use (`ANTHROPIC_API_KEY` and so on).
Get the id from the app's URL or `GET /courses`.

| Option | Meaning |
|---|---|
| `--labels FILE` | Gold topic labels: question to topic mapping accuracy/F1, and the backtest on gold labels |
| `--gold FILE` | Gold answers: answer correctness, the verifier and RAG ablations, the plain-chat answers |
| `--ocr-gt DIR` | Ground-truth page texts: OCR character error rate |
| `--generate-notes` | Regenerate the study notes first (costs LLM money). Otherwise the notes the course already has are measured |
| `--no-baseline` | Skip the plain-chat baseline (it sends the whole course in each prompt) |
| `--citation-sample N` | (claim, slide) pairs per system to export for hand-judging (default 30) |
| `--k N` | Backtest: topics predicted per paper (default 3) |
| `--independent-check` | The verifier also solves each question a second way |
| `--no-cache` | The evaluation's own LLM calls skip the result cache, so their cost and latency are real |
| `--only a,b` / `--skip a,b` | Sections: `overview, coverage, mapping, backtest, ocr, baseline, answers, citations, cost` |
| `--offline` | Use the fake model and local embedder even if keys are set (a smoke test) |
| `--out DIR` | Output folder (default `eval/results/<UTC timestamp>/`, git-ignored) |
| `--fixture` | Build and evaluate the synthetic offline course instead of `--course` |
| `--score-citations RUN_DIR` | Score a judged `citations.csv` and update that run's report |

Missing inputs are never an error: that section is reported as "not run" with the reason, and
the rest runs. A section that crashes is recorded under "Errors" and the others still run (the
exit code is then 1).

Output of a run: `report.md` (headline table first, then one section per metric), `report.json`
(everything, machine-readable), `citations.csv` and `citations_key.json`.

### Smoke test (no key, no data)

```bash
api/.venv/Scripts/python -m eval.run --fixture
api/.venv/Scripts/python -m pytest eval/tests        # the harness's own tests, also offline
api/.venv/Scripts/python -m eval.fixture --out /tmp/fixture_inputs   # just the example inputs
```

## Why it runs in-process, against the database

The harness imports the backend and uses the same code the product uses for each measurement:
`course_coverage`, `app.papers.labels` and `app.papers.eval` (mapping accuracy and F1),
`app.papers.trends` (the rolling backtest), `app.papers.answers` (retrieval and answer
drafting), `app.papers.verifying` (the verifier) and the usage ledger.

It could have used the HTTP API, but several measurements are impossible there without extra
endpoints or a server restart per setting: toggling the verifier on and off inside one run;
applying gold labels in a transaction that is rolled back (manual labels override the mapper
everywhere in the app, so they must not stay in a real course); running the plain-chat
baseline through the same provider; reading the ledger by purpose; injecting a scripted model
for the offline test. The `--fixture` mode builds its course through the real HTTP routes
(upload, ingest, topics, segmentation, mapping, notes), so that path is exercised too.

## The metrics

| PLAN.md metric | Section | Inputs | How it is computed |
|---|---|---|---|
| Coverage % | `coverage` | the course's study notes | Share of slides with text that a note point cites, from the app's coverage report (set arithmetic in code). Also reports slides skipped with a reason, slides with no text, and silent gaps |
| Question to topic mapping | `mapping` | `--labels` | The mapper's automatic topics scored against your labels with `app.papers.eval`: top-1 accuracy, exact match, Jaccard, micro and macro precision/recall/F1, and a per-topic table |
| Answer correctness, verifier on vs off | `answers` | `--gold` | See below |
| Citation precision | `citations` | hand judgements | See below |
| OCR character error rate | `ocr` | `--ocr-gt` | Levenshtein edits divided by reference characters, after NFKC and whitespace normalisation. Mean per page and micro (pooled). OCR'd pages and text-layer pages are reported separately |
| $ and seconds per course | `cost` | the ledger and jobs | What processing the course cost before the evaluation started: dollars, tokens, model seconds, wall time of finished jobs, per 100 slides. The evaluation's own spend is shown apart |
| Topic-prediction backtest | `backtest` | past papers (and `--labels`) | Rolling mode: predict each paper's topics from earlier papers only, top-k precision and recall against a most-frequent-topics baseline and chance. Run on the gold labels (if given) and on the stored mapping |
| Ablations: RAG, verifier | `answers` | `--gold` | The 2x2 below |
| Plain-chat baseline | `baseline`, `answers`, `citations` | the same course | See below |

### Answer correctness and the ablations

Every gold question is answered five ways, and scored by the same `compare_answers` with the
same tolerance:

| Arm | Retrieval | Verifier |
|---|---|---|
| `lemma_verifier_off` | slides (RAG) | off |
| `lemma_verifier_on` | slides (RAG) | on |
| `no_rag_verifier_off` | none | off |
| `no_rag_verifier_on` | none | on |
| `plain_chat` | whole course in the prompt | none |

The Lemma and no-RAG arms share one drafted answer per question, so "verifier on" is exactly
"verifier off" plus the verifier. The verifier-on answer is the draft's final answer, or the
re-computed value when the verifier disagrees. The report gives the percentage correct with a
95% Wilson interval, how many wrong answers the verifier fixed, how many right answers it
overturned, the verdict mix and the share it could not verify, and each step's cost.

An answer matches when it equals the gold value, or either is an evident rounding of the
other (gold `0.0833` accepts `0.08333333`). A missing or unparseable answer is wrong in every
arm. A gold set of 5 to 20 questions gives very wide intervals: say so when you quote it.

### The plain-chat baseline

The same provider and models get the same material with no retrieval, no verifier and no
coverage check: every slide (numbered) and the past-paper text go in one prompt, then the model
is asked for complete study notes citing slide numbers, and for each gold answer. It is scored
by the same code: coverage (share of slides its notes cite), answer correctness, and citation
precision on a blind sample. Fairness notes are in the report: if the course does not fit in
`--baseline-max-chars` (default 600,000) slides go first and the rest is cut, and slides that
never reached the model count as not covered, as they would in a chat. The baseline costs real
money: the whole course is sent for the notes and again for every gold question (a provider
with prompt caching, such as Claude, makes the repeats cheap).

### Citation precision (hand-judged)

1. A run samples (claim, cited slide) pairs from Lemma's notes, and from the baseline's notes
   if it ran, shuffles them together and writes `citations.csv`. The file does not say which
   system a row came from (`citations_key.json` does), so you judge blind.
2. Open the CSV, read each claim and slide text, and fill `supports`: `y` (the slide clearly
   supports the claim), `p` (partly), `n` (it does not). Blank rows are skipped.
3. Run `python -m eval.run --score-citations <run folder>`. It prints and records, per system,
   judged / supported / partial / unsupported, strict precision (only `y`), a 95% Wilson
   interval and precision with half credit for `p`, and rewrites `report.md` and `report.json`.

```csv
row_id,claim,slide,slide_text,supports,comment
c001,"Bayes rule inverts a conditional probability.",lecture3.pdf#12,"Bayes rule: P(A|B) = ...",y,
c002,"The CLT needs finite variance.",lecture7.pdf#4,"Sums of random variables ...",n,"slide never says this"
```

## Input formats

Templates are in [templates/](templates/).

### Topic labels (`--labels`)

The format of `GET /courses/{id}/labels`, so you can export from the app, edit and re-use it.
Only the fields below matter:

```json
{ "version": 1,
  "questions": [
    { "paper": "final_2019.pdf", "label": "1(a)", "topics": ["Conditional probability"] },
    { "question_id": "<uuid>", "topics": ["Poisson processes", "Counting"] } ] }
```

- Find each question by `question_id`, or by `paper` (the file name as uploaded) plus `label`
  (the question's label as the app shows it, such as `3(b)(ii)`).
- `topics` are topic names (case and punctuation are ignored), or use `topic_ids`. An entry that
  names an unknown topic is not applied and is listed in the report. Several topics per question
  are allowed. Label **leaf** questions (the ones that carry marks).
- Labels are applied inside a transaction that is rolled back: the course is not changed.

### Gold answers (`--gold`)

```json
{ "version": 1,
  "answers": [
    { "id": "g1", "paper": "final_2019.pdf", "label": "1(a)", "gold": "0.375", "note": "official solutions" },
    { "id": "g2", "question": "A fair die is rolled twice. P(sum is 7)?", "gold": "1/6", "marks": 3 } ] }
```

- Each entry needs `gold` and a way to find the question: `question` (the text, used as is), or
  `question_id`, or `paper` plus `label` (the stem and sub-question text are joined).
- `gold` is anything the verifier's parser reads: numbers, fractions, percentages, scientific
  notation, LaTeX, units, symbolic expressions, a list (`x = 2 or x = 3`) or labelled parts
  (`(a) 0.3 (b) 0.7`). Entries whose `gold` does not parse are reported and skipped. Use
  numerical questions: prose answers cannot be scored automatically.
- `id` is optional (`g1`, `g2`, ... by position) and must be unique.

### OCR ground truth (`--ocr-gt`)

A directory of plain-text files, one per page, named `<file name of the uploaded document
without .pdf>.p<page number>.txt`, for example `final_2019.p3.txt`. The text is what a person
would type for that page. It is compared with the text Lemma extracted for the page (the text of
its slides, which is what search and notes see). To measure OCR rather than text extraction,
use **scanned** pages (image-only) and a vision-capable model: pages that come from a PDF's own
text layer are reported separately, and the report warns when no page went through OCR.
Handwriting CER (a stretch goal) uses the same format once handwriting OCR is evaluated.

## Reading the numbers

- Everything in `report.json` is also in `report.md`. The headline table puts Lemma and the
  plain chat side by side.
- `cost` reads the usage ledger. The headline is what the course cost *before* the run; anything
  the run itself spent (`--generate-notes`, the baseline, the answer arms) is shown separately. Calls served from the result cache are recorded at cost 0, so
  a course processed twice shows less than its first-time cost; free and local models cost 0.
  Use `--no-cache` for the evaluation's own calls.
- The verifier's sandbox matters: the local sandbox is best-effort and has no memory limit on
  Windows. The report names the sandbox used.
- The backtest needs at least two past papers with a known year. With a handful of papers its
  precision is noisy; compare it with the baseline and chance columns, not in isolation.

## Layout

```
eval/
  run.py            CLI and orchestration (run_eval, score_citations)
  context.py        Options, EvalContext (services, course snapshots, ledger)
  formats.py        loaders for labels, gold answers, OCR ground truth
  metrics.py        edit distance, CER, Wilson interval, judgement parsing
  report.py         report dict -> Markdown
  fixture.py        synthetic course + scripted offline model (FixtureLLM)
  stages/           one module per metric: overview coverage mapping backtest ocr
                    baseline answers citations cost
  templates/        starting points for the input files
  tests/            offline tests (fixture course, no network)
  results/          run output (git-ignored)
```
