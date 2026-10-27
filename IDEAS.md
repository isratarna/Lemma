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

## Image attachments

- [ ] **Images in margin notes (M).** Add image files to a margin pad, anchored to the slide or card, like voice notes.
  - **Ways to add:** upload a file, drag and drop, paste a screenshot from the clipboard, or take a photo with the phone camera.
  - **Uses:** a photo of whiteboard work, a hand-solved problem, a diagram from a textbook, or a screenshot from another source.
  - **Annotate:** draw on the image with the same ink tools as the pads, and crop or rotate it.
  - **Searchable:** OCR the image text in a background job, so it's searchable and the AI note checker can review it like typed notes. Handwritten Bangla + English ties in with the handwriting OCR stretch goal.
  - **How to build it:** compress and resize in the browser before upload (WebP), store in object storage (S3 or Supabase Storage), and keep metadata (card ID, size, OCR text) in Postgres, using the same pipeline as voice notes.

## Voice features

- [ ] **A. Voice notes anchored to the material (M).** Record a short voice note attached to a specific slide, card or past-paper question, beside the margin notes. Fits after the core app, around weeks 9–10.
- [ ] **B. Voice-to-text dictation, Bangla + English (S for v1, L for v2).** Speak and the words appear as typed notes, in Bangla, English or both mixed. Version 2 is a stretch goal or thesis component, and the most research-worthy idea in the project.

### A. Voice notes: details

**User flow**

1. Click the mic button on a margin pad. Recording starts, with a timer and a live waveform.
2. Click stop. The note appears in the pad as a small playable chip, e.g. "▶ 0:42 · B4 · buys_computer".
3. Play it back at 1×, 1.5× or 2×. Rename, delete, or drag it to a different slide.
4. Each note is transcribed automatically, so it's searchable and the AI note checker can review it.

**What sets it apart**

- **Anchoring:** every voice note is tied to an exact slide or card, not a generic recordings list.
- **Revision playlist:** "play all my voice notes for Decision Trees, in slide order", like a personal podcast for the night before the exam.
- **Timestamp links:** tapping a sentence in the transcript jumps to that moment in the audio.

**How to build it**

- **Recording:** browser `MediaRecorder` API, saving Opus/WebM audio.
- **Storage:** object storage (S3 or Supabase Storage), with metadata (card ID, duration, transcript) in Postgres.
- **Transcription:** a background job running Whisper or a hosted speech-to-text API, so the user never waits.
- **Search:** transcripts are indexed alongside typed notes, using the same embeddings and RAG pipeline.

### B. Dictation: details

**User flow**

1. Click the mic in Write mode and speak.
2. Words appear live, grey while provisional and black once confirmed.
3. Voice commands: "new bullet", "next line", "bold that", "undo", "stop dictation".
4. Optional clean-up: removes filler words (umm, mane), adds punctuation, and keeps technical terms exact (Gini, KNN, Naive Bayes).

**What sets it apart (the hard ML part)**

- **Bangla–English code-switching:** students really say things like "Gini impurity holo 1 minus sum of p squared". Most dictation tools fail on mixed speech. This is a real research gap and strong thesis material.
- **Course vocabulary biasing:** feed the speech model the course's own terms from the uploaded slides, so it writes "Stirling numbers", not "sterling numbers".
- **Script choice:** output Bangla script, Banglish (romanised) or English, as the student prefers.

**How to build it**

- **Version 1 (fast):** the browser's Web Speech API. Free, but quality and Bangla support depend on the browser.
- **Version 2 (the portfolio piece):** stream audio to a server running Whisper, or a similar open model, fine-tuned on Bangla–English code-mixed speech.
  - Data: public Bangla speech datasets, plus your own recorded notes.
  - Measure word error rate (WER) before and after fine-tuning, and with and without vocabulary biasing.
- **Commands:** simple rules or a small intent classifier that turns "new bullet" and similar phrases into formatting instead of text.

**Evaluation to add to the plan:** WER on Bangla, English and mixed speech, plus how accurately technical terms are transcribed.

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
