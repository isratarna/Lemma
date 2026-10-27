# Ideas to Review

Candidate additions to [PLAN.md](PLAN.md). None of these are committed to the plan yet. Tick the ones to keep, then move them into the plan.

Effort: **S** = days, **M** = 1–2 weeks, **L** = 3+ weeks.

## Study features

- [ ] **Triage mode (S).** "My exam is in 3 days and I have 10 hours. What should I study?" Rank slides by marks per hour, using past-paper weight and the student's weak topics.
- [ ] **Mistake bank (S).** Every mistake the note checker or a quiz catches becomes a spaced-repetition card.
- [ ] **Marking-scheme answers (M).** Format answers the way marks are awarded (method marks, final answer, units), learned from past papers and any marking schemes.
- [ ] **Practice answer grading (M).** Photograph a handwritten practice answer and get it marked against the scheme, step by step.
- [ ] **Verified formula sheet (S).** One page of every formula in the course, each checked by the verifier and linked to its slide.
- [ ] **Slide errata list (S).** Export the errors found in the slides as a list to send to the lecturer or TA.
- [ ] **"Not sure" tags on notes (S).** The student marks a margin note as uncertain, and the checker looks at those notes first.
- [ ] **Topic map (M).** A graph of topics and their prerequisites, built from the slides, so weak foundations show up.
- [ ] **Printable revision pack (S).** Export notes, the formula sheet and top past-paper questions as a PDF.
- [ ] **Searchable handwriting (M).** Once ink is OCR'd, search across your own margin notes.

## Evaluation (makes the project stronger)

- [ ] **Backtest topic predictions (S).** Train on past papers up to year N−1, predict year N's topics, and report how well it did. One honest chart showing this is very convincing.
- [ ] **Small user study (M).** 5–10 classmates take a mock exam before and after using Marginalia. Report the score change and time spent.
- [ ] **Eval suite in CI (S).** Re-run the coverage, mapping and verifier metrics on every commit so a regression is caught right away.
- [ ] **Public evaluation dataset (S).** Release the question-to-topic labels for the public demo course. Others can cite it, and it backs up the numbers.

## Access and business

- [ ] **Free MCP tier (M).** Students use their own Claude, ChatGPT or Codex, with a usage limit such as 3 courses each. Your costs stay low because your server only runs the checks.
- [ ] **BYOK in the web app (S).** Students paste their own Anthropic or OpenAI API key.
- [ ] **Paid hosted tier (M).** The full web app with ink, with no setup needed.
- [ ] **Shared course processing (S).** Use a hash of each slide deck's content as a key, so when several students upload the same deck it's processed once. This saves cost at scale. Results stay private to each student.
- [ ] **Lecturer/TA edition (L).** A lecturer uploads the official materials and sees anonymous, aggregated data on which topics the class struggles with.
- [ ] **Open course packs (M).** Ready-made packs from openly licensed courses (MIT OCW and similar) for anyone to try, with no upload needed.

## Trust and safety

- [ ] **Academic integrity policy (S).** Position it as revision only. Say clearly that it is not for live exams or graded assignments.
- [ ] **Delete my data (S).** One button removes all of a student's uploads, notes and ink.
- [ ] **Local-only mode (L).** Run everything on the student's machine for those who don't want their notes on a server.

## Portfolio and visibility

- [ ] **Build in public (S).** A short weekly progress post on LinkedIn or a blog, with screenshots and numbers.
- [ ] **Hackathon or student competition (S).** Enter it once the core and the evaluation are ready.
- [ ] **Workshop paper (M).** Write up the verifier ablation or the topic-prediction backtest as a short paper.
