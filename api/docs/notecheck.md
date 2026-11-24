# AI note checker

Code: `app/notecheck/` (checking, ink, hashing, read side, job), `app/routers/notecheck.py`
(API). Tests: `tests/test_notecheck.py`. Migration: `0005`.

The student's margin notes are checked against the slides. **The checker never writes to
`margin_notes`.** Its output is separate, read-only advice stored in `note_feedback`.

## How a check works

`POST /documents/{id}/note-check` queues a `check_notes` job. For each non-empty pad (typed
text or ink; whitespace-only text counts as empty), optionally filtered by `pages` and `sides`:

1. **Read** the note and the reference material in short read-only sessions: the slides on the
   pad's page (up to 8), plus the top hybrid-search neighbours from the course's slide decks
   (`NOTECHECK_NEIGHBOURS`, default 6).
2. **Ink** (if any): the strokes are rendered to a PNG with PyMuPDF (cropped to the ink, on a
   white page, long edge at most 1400 px) and transcribed by the fast vision model, purpose
   `ink_ocr`. The prompt allows mixed Bangla and English and says not to translate, romanise
   or fix anything. The transcription is cached in `llm_cache` under a hash of the strokes
   (plus model and pad shape), so re-checking unchanged ink makes no vision call (the ledger
   records a cache hit). With a model that has no vision (the default `FakeLLM`), ink is
   skipped and the pad gets an info finding, "Ink not checked ...", quote `[ink]`.
3. **Check**: the smart model (purpose `notecheck`) gets the course title and topic names in
   `system`, and the numbered slides plus `<note>` and `<ink>` in the prompt. It returns
   findings `{status, severity, quote, message, suggestion, slide_refs, confidence}`.
4. **Ground** (in code, `ground_findings`). A finding is dropped unless:
   - it cites at least one slide number that was in the prompt (ids are mapped back to slide
     uuids), and
   - its quote is in the student's typed note (case and whitespace differences are tolerated
     and the exact excerpt is stored), or it is `[ink]` and an ink transcription exists. A
     quote that is only in the transcription is stored as `[ink]`.

   Also: `ok` is always `info`; `uncertain` is never `error` (it becomes `warning`);
   duplicates (same quote and message) are merged; confidence is clamped to 0..1.
5. **Store** in one short write transaction: the pad's non-dismissed feedback is replaced, the
   check is recorded in `note_checks` (so a pad with nothing to flag still counts as checked),
   and new errors become review cards. No transaction is held during any model call. A
   failure on one pad does not stop the others; the job then fails and retries, and the
   finished pads are answered from the result cache. Old feedback is kept if a check fails.

TrackedLLM's result cache applies to the `notecheck` call: re-checking an unchanged note
against unchanged slides returns the same findings at no cost.

## Stale feedback

`note_hash` = sha256 of the pad's text and strokes when the check ran. A feedback item is
`stale: true` when the pad's current hash differs (or the pad is gone). Saving identical
content again does not make it stale.

## Dismissed feedback

`PATCH /note-feedback/{id}` `{"dismissed": true}` hides it from the default list and from the
summary. A re-check keeps dismissed rows, and does not re-add a finding that matches one (same
quote and status; for `[ink]` findings, same message).

## Mistake bank

Each new `error` finding becomes a spaced-repetition card (`source: note_checker`, tags
`mistake`, `note_checker`) through `app.study.cards.upsert_mistake_card`. The card key is
stable per (document, page, side, quote), so re-checking, even with reworded messages, never
adds a second card. An existing card is left alone (its schedule is kept). The front shows the
quote ("You wrote: ..."); the back shows the suggestion, the message and the page. The card's
topic is the topic of the first cited slide that has one.

## API

| Method | Path | Result |
|---|---|---|
| POST | `/documents/{id}/note-check` body `{"pages": [int] \| null, "sides": ["left","right"] \| null}` (body optional) | `202` Job, kind `check_notes` |
| GET | `/documents/{id}/note-feedback?include_dismissed=false` | NoteFeedback[] |
| PATCH | `/note-feedback/{id}` body `{"dismissed": bool}` | NoteFeedback |
| GET | `/courses/{id}/note-feedback/summary` | Summary |

NoteFeedback: `{id, document_id, page, side, status, severity, quote, message, suggestion,
slide_ids: string[], confidence, stale, dismissed, created_at}`. `status`: `ok` | `issue` |
`uncertain`. `severity`: `error` | `warning` | `info`. Lists are ordered by page, side, then
severity (errors first), then the model's order.

Summary: `{checked_pads, issues, warnings, stale, by_document: [{document_id, issues,
warnings}]}`.

- `checked_pads`: pads checked at least once.
- `issues` / `warnings`: live (not dismissed, not stale) findings that are not `ok`, with
  severity `error` / `warning`.
- `stale`: non-dismissed findings whose note changed after the check.
- `by_document`: documents with at least one issue or warning.

Everything is scoped to the signed-in user. Another user's course or document is 404. Demo
courses can be read (the lists are the caller's own, so empty), but starting a check or a
PATCH on one is 403. Unknown page numbers in `pages` are ignored; `pages` must be >= 1.

## Settings

`NOTECHECK_NEIGHBOURS` (6): course-wide search hits added to the page's own slides.
