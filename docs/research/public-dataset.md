# Public demo dataset

Week 0 research for Marginalia. Checked November 2026. Links only; nothing is downloaded into the repo.

## What the demo needs

- Lecture **slides** as PDF, ideally one slide per page, so slide-level citations and the coverage checker work without extra steps.
- **Several past exams, with solutions**, ideally from more than one term, so trend ranking means something and answers can be scored.
- **Typed** (text-layer) exams first; scanned papers are a later OCR test.
- A **quantitative** subject, so the maths verifier has numerical answers to check.
- An **open licence** that allows a free public demo.

## Licence: what CC BY-NC-SA 4.0 allows

All candidates below are MIT OpenCourseWare, licensed **CC BY-NC-SA 4.0** (the archived 18.05 Spring 2014 copy on DSpace is CC BY-NC-SA 3.0). Per the OCW terms page:

- **Allowed:** a free public demo that displays the material, and derived works such as generated notes, quizzes and topic labels.
- **Attribution:** credit MIT OCW and the course authors, link the licence, and say what was changed. Don't imply MIT endorses Marginalia.
- **Share-alike:** anything built from the material (generated notes, the released question-to-topic labels) must also be CC BY-NC-SA. That suits the "public evaluation dataset" idea.
- **Non-commercial:** OCW defines this as not selling, profiting from or commercialising the material or derived works. So the OCW course pack must stay in the free tier, outside any paywall, and the demo page should carry no ads. A later paid hosted tier must not include OCW content. "Free of charge" alone does not settle non-commercial use, so keep the demo clearly separate from any paid offering.
- **Third-party content:** some files contain items "used with permission" (e.g. student-made review slides in 6.041). Skip those or check each one.

## Shortlist

| # | Course | Slide decks | Past exams | Solutions | Typed or scanned | Fit |
|---|---|---|---|---|---|---|
| 1 | **6.041/6.431 Probabilistic Systems Analysis, Fall 2010** | 25 lectures + one combined file. Typed, but **several slides per PDF page** (two columns; Lecture 1 is 4 pages) | **9**: Quiz 1 (Sp09, Fa09, Fa10), Quiz 2 (Sp08, Fa09, Fa10), Final (Sp09, Fa09, Fa10) | Yes, all 9 | Typed (Fa10 Quiz 1 checked: full text layer) | Best for past-paper trends |
| 2 | **18.05 Intro to Probability and Statistics, Spring 2022** | 26 slide PDFs (23 classes; Classes 5 and 6 split; Studio 1). **One slide per page** (Beamer, "1/18") | **3** real exams (Exam 1, Exam 2, Final) + about 9 practice and review sets | Yes, all exams and practice sets | Typed (Exam 1 and Class 10 slides checked) | Best for slide citations |
| 3 | **6.003 Signals and Systems, Fall 2011** | 25 lecture PDFs, labelled "notes" but they are **slides, one per page** (Lecture 8 is 75 slides) | **11**: Fall 2011 (Q1 to Q3, Final), Spring 2010 (Q1, Q2, Final), Fall 2009 (Q1 to Q3, Final) | Yes, all 11 | Typed (Fa09 Final checked) | Strong all-rounder, but many answers are sketches and plots |
| 4 | **6.041SC Probabilistic Systems Analysis, Fall 2013** | Lecture slides per unit (same course as #1; layout not checked) | Quiz 1, Quiz 2, Final (Fall 2013) + Spring 2009 and Fall 2009 finals | Yes | Typed (likely; not checked) | Backup for #1; overlaps it |
| 5 | **6.006 Introduction to Algorithms, Spring 2020** | Lecture **notes**, not slides | 3 quizzes + final, one term, plus review sets | Yes | Typed (likely; not checked) | Weak: no slides, one term, few numerical answers |

Rejected: **6.034 Artificial Intelligence, Fall 2010** (20 quizzes and finals over 2007 to 2010, but no slides and the exams page lists no separate solutions), **18.650 Statistics for Applications** (slides but no exams), **6.036 Intro to ML** (materials sit in the Open Learning Library; no past exams found on OCW).

### Links

1. 6.041 Fall 2010: https://ocw.mit.edu/courses/6-041-probabilistic-systems-analysis-and-applied-probability-fall-2010/ (slides: `/pages/lecture-notes/`, exams: `/pages/exams/`)
2. 18.05 Spring 2022: https://ocw.mit.edu/courses/18-05-introduction-to-probability-and-statistics-spring-2022/ (slides: `/pages/classes-reading-and-in-class-materials/`, exams: `/pages/exams/`). Older 2014 run archived on DSpace: https://dspace.mit.edu/handle/1721.1/153490
3. 6.003 Fall 2011: https://ocw.mit.edu/courses/6-003-signals-and-systems-fall-2011/ (slides: `/pages/lecture-notes/`, exams: `/pages/exams/`)
4. 6.041SC Fall 2013: https://ocw.mit.edu/courses/6-041sc-probabilistic-systems-analysis-and-applied-probability-fall-2013/
5. 6.006 Spring 2020: https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/ (quizzes: `/pages/quizzes/`)

OCW terms of use: https://ocw.mit.edu/pages/privacy-and-terms-of-use/ · Licence: https://creativecommons.org/licenses/by-nc-sa/4.0/

## Recommendation

**Primary: 6.041/6.431 Fall 2010. Fallback for ingestion: 18.05 Spring 2022.**

Why 6.041:

- **Most exam data with solutions:** 9 typed exams over three to four terms, the same three exam types each term. That is the minimum for a meaningful frequency and trend chart, and enough for a small backtest (predict Fall 2010 topics from the earlier papers).
- **Ideal for the verifier:** the quizzes ask for numerical answers or arithmetic expressions ("sums, products, ratios, factorials"), which code can evaluate and compare with the official solutions.
- **Broad topic spread:** 25 lectures from counting to Markov chains to inference give a rich question-to-topic mapping task.
- **Well known:** a recognisable course helps the demo. Lecture videos and recitation problems also exist if needed later.

The catch is the **multi-slide page layout**. The coverage checker and slide citations need one unit per slide, so ingestion must split each page into its slides. The layout looks regular, so a fixed crop per page should work, but count slides per page across all 25 decks before relying on it.

Why 18.05 as fallback: its Beamer slides are one per page, so it is the easiest course to get the core app and citations working in weeks 1 to 5. Its weakness is only one term of real exams (3), though about nine practice sets with solutions help, and the archived 2014 run adds another term.

Suggested order: build ingestion on 18.05 first, then switch the public demo to 6.041 once the slide splitter exists. 6.003 is the alternative if a signals course suits the demo better; its exams are equally rich (11 over three terms), but more answers are plots, which the verifier can't check.

## Open checks

- Count slides per page in every 6.041 deck; confirm none are scanned or hand-annotated.
- Check the 6.041 exam PDFs for "used with permission" third-party items.
- Confirm the contents of the archived 18.05 Spring 2014 bundle on DSpace (exams and slides).
- Hand-label about 150 questions: 6.041 has about 9 exams × 8 to 12 parts, which should be roughly enough.
