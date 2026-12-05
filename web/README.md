# Lemma web

The Next.js frontend for Lemma: courses, PDF upload, and the reader. The reader puts left and right margin pads (typed text and freehand ink) beside every page and saves them automatically.

## Requirements

- Node 24+ and npm 11+
- The FastAPI backend from `../api` running (default `http://localhost:8000`)

## Setup

```bash
cd web
npm install          # also copies pdf.js runtime assets into public/pdfjs/
cp .env.example .env.local   # optional; edit if the API isn't on localhost:8000
npm run dev          # http://localhost:3000
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Base URL of the backend API (no trailing slash). Inlined at build time, so rebuild after changing it. |

The backend must allow CORS from the web origin. For pdf.js range loading it should also expose `Content-Range`, `Accept-Ranges` and `Content-Length`.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Dev server |
| `npm run build` / `npm start` | Production build / serve |
| `npm run lint` | ESLint |
| `npm run typecheck` | Generates Next route types, then runs `tsc --noEmit` |
| `npm test` | Vitest unit tests (`lib/*.test.ts`) |
| `npm run e2e` | Browser test of the built app against a running API (see below) |

## Layout

```
app/
  layout.tsx                 header, theme init script, skip link
  page.tsx                   /               courses list + create
  courses/[id]/page.tsx      /courses/:id    documents by kind + upload
  documents/[id]/page.tsx    /documents/:id  reader
components/
  courses/                   CoursesView, CourseView, UploadPanel
  reader/
    Reader.tsx               loads doc, PDF and notes; layout, zoom, toolbar
    PageRow.tsx              one page + its pads; virtualised (mounts canvases only near the viewport)
    PdfPageCanvas.tsx        pdf.js page rendering (offscreen canvas swap, DPR-aware, size-capped)
    MarginPad.tsx            Write/Draw toggle, textarea, ink layer, undo
    InkCanvas.tsx            pointer input → perfect-freehand strokes, eraser
    ink.ts                   palette, sizes, stroke drawing
    notes.ts                 NotesStore + useNotesAutosave (flush on unmount/pagehide/beforeunload)
    Toolbar.tsx              ink tools, zoom, save indicator
  ui.tsx, ThemeToggle.tsx
lib/
  api.ts                     typed API client mirroring the backend contract; ApiError
  auth.ts                    auth seam (stub today; Supabase Auth goes here)
  autosave.ts                debounced per-key save queue (latest wins, retry/backoff)
  strokes.ts                 normalise/denormalise points, eraser hit-testing
  pdf.ts                     lazy pdf.js loader + worker setup
  theme.ts, theme-script.ts  light/dark/system theme
  useResource.ts, hooks.ts   small client hooks
scripts/copy-pdfjs-assets.mjs
```

## Course workspace

`/courses/:id` has three groups of pages (`components/course/`):

- **Material:** Documents, Topics, Study notes, Coverage, Search.
- **Past papers:** Papers (questions, topic chips with confidence, manual re-mapping, reference answers with verifier badges, plus interactive "Check my answer" card), Trends (marks share per topic, likely next exam, backtest with an honest caption), Errata (slide issues with PNG slide crops, claimed vs. recomputed values, collapsible code, Confirmed/Dismissed controls, "Copy as Markdown").
- **Study:** Practice (quizzes graded with partial credit), Reviews (spaced-repetition cards; Space shows the answer, 1-4 grade it), Plan (exam settings, day-by-day plan, mastery), and standalone Triage (`/courses/:id/triage`, "Exam in N hours" ranked topics with cut-off line and plain-language tooltip).

The note checker works in the reader (`components/reader/NoteCheckerBar.tsx`, `FeedbackPanel.tsx`). Its feedback is shown under each pad in a separate, dashed panel, never inside the pad, and the feedback code never touches the notes store. The course page shows a summary chip. On demo courses persistent writes are disabled, while signed-out visitors can test a stateless local scratchpad note via `POST /documents/{id}/note-check/preview` (`"Try sample mistake note"`). Demo courses display the MIT OpenCourseWare CC BY-NC-SA 4.0 attribution from `course.description`.

Pure logic lives in `lib/` with tests: `grading.ts`, `plan.ts`, `papers.ts`, `trends.ts`, `feedback.ts`, `shortcuts.ts`, `errata.ts`.

## End-to-end test

`npm run e2e` drives the built app in Chrome against a real API: course, slides, two generated past papers, questions and answers, trends, errata, a quiz, a review card, the plan and the note checker. Start the API first (a throwaway database is best), build with `NEXT_PUBLIC_API_URL` pointing at it (an exported variable beats `.env.local`), then run it. Steps for the note checker are skipped if the API has no such endpoints. Screenshots go to `e2e/output/`.

## How things work

- **pdf.js worker.** It is created with `new Worker(new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url))`. Turbopack emits the worker as a hashed asset that always matches the installed version. CMaps, standard fonts, wasm decoders and ICC profiles are copied to `public/pdfjs/` on `postinstall`, `predev` and `prebuild` (git-ignored).
- **Ink storage.** Points are `[x, y, pressure]`, with `x` and `y` normalised to 0..1 relative to the pad. Each pad keeps a fixed aspect ratio: 0.36 × the page width, by the page height. That holds in both the side-by-side and the phone drawer layouts, so ink redraws without distortion at any zoom. `size` is in reference pixels: CSS px when the pad is 400 px wide.
- **Autosave.** Each pad edit goes into `AutosaveQueue`, keyed by `page:side`. It waits 800 ms after the last edit, sends only the latest content, and never has two PUTs in flight for the same pad. Network errors, 5xx and 429 are retried with backoff (1 s, 2 s, 5 s, 10 s, 30 s, then every 30 s), and the queue also retries when the browser comes back online. Other 4xx errors, such as 422 for a page out of range, show "Not saved" and wait for the next edit or "Retry now". Pending saves are flushed on client navigation and when the tab is hidden or the page is unloaded (`fetch` keepalive), and the browser asks for confirmation before leaving with unsaved edits.
- **Safety.** If the notes fail to load, the pads become read-only, so empty pads can't overwrite saved notes.
- **Auth.** `lib/auth.ts` reads the Supabase session (`@supabase/supabase-js`) when `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` are configured, attaches `Authorization: Bearer ...` headers across API/PDF requests, and falls back gracefully to anonymous demo access (`GET /me`) when unauthenticated.
