#!/usr/bin/env node
// End-to-end check of the built web app against a real Lemma API.
//
//   1. create a course and upload a generated PDF (3 single slides + a 2x2 handout page)
//   2. wait for processing, open Topics, generate Study notes
//   3. open Coverage and check the headline and the slide grid
//   4. click a citation and land on the right slide (scrolled to and highlighted)
//   5. search (the pop-up in the course header), and open a result
//   6. upload two past papers: questions, topic chips, answers with verifier badges, metadata edit
//   7. trends, errata, a quiz (answer, grade, summary), a review card, the exam plan
//   8. the note checker in the reader (skipped when the API has no such endpoints)
//   9. phone width and dark mode screenshots
//
// It needs a running API (E2E_API_URL, default http://localhost:8000) and a
// production build (`npm run build`). It starts `next start` itself unless
// E2E_WEB_URL points at a running web app. Chrome comes from E2E_CHROME, or
// Playwright's "chrome" channel (the installed Google Chrome).
//
// Run: npm run e2e   (see README.md, "End-to-end test")
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import { GRID_SLIDE_NUMBERS, PAPER_QUESTIONS, SLIDE_COUNT, buildDeck, buildPaper } from "./fixtures.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const webDir = path.resolve(here, "..");
const API = (process.env.E2E_API_URL || "http://localhost:8000").replace(/\/+$/, "");
const PORT = Number(process.env.E2E_PORT || 3000);
const WEB = (process.env.E2E_WEB_URL || `http://localhost:${PORT}`).replace(/\/+$/, "");
const OUT = path.resolve(process.env.E2E_OUT || path.join(here, "output"));
const HEADED = process.env.E2E_HEADED === "1";
const SLOW = Number(process.env.E2E_TIMEOUT_SCALE || 1);
const T = (ms) => Math.round(ms * SLOW);

mkdirSync(OUT, { recursive: true });

const steps = [];
let failed = false;

function log(msg) {
  console.log(`[e2e] ${msg}`);
}

async function step(name, fn) {
  const started = Date.now();
  try {
    const detail = await fn();
    const ms = Date.now() - started;
    steps.push({ name, ok: true, ms, detail });
    log(`ok   ${name} (${(ms / 1000).toFixed(1)} s)${detail ? `: ${detail}` : ""}`);
  } catch (e) {
    failed = true;
    steps.push({ name, ok: false, ms: Date.now() - started, detail: e?.message ?? String(e) });
    log(`FAIL ${name}: ${e?.message ?? e}`);
    throw e;
  }
}

function assert(cond, message) {
  if (!cond) throw new Error(message);
}

async function waitForHttp(url, timeoutMs) {
  const end = Date.now() + timeoutMs;
  let last = "";
  while (Date.now() < end) {
    try {
      const res = await fetch(url);
      if (res.ok) return;
      last = `HTTP ${res.status}`;
    } catch (e) {
      last = e?.cause?.code ?? e?.message ?? String(e);
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`${url} not reachable after ${timeoutMs / 1000} s (${last})`);
}

function startWeb() {
  if (process.env.E2E_WEB_URL) return null;
  if (!existsSync(path.join(webDir, ".next", "BUILD_ID"))) {
    throw new Error("No production build: run `npm run build` first (with NEXT_PUBLIC_API_URL pointing at the API).");
  }
  const nextBin = path.join(webDir, "node_modules", "next", "dist", "bin", "next");
  log(`starting next start on port ${PORT}`);
  const child = spawn(process.execPath, [nextBin, "start", "-p", String(PORT)], {
    cwd: webDir,
    stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, PORT: String(PORT) },
    // Own process group on POSIX, so stopWeb can end next's worker processes too.
    detached: process.platform !== "win32",
  });
  child.stdout.on("data", (d) => process.env.E2E_VERBOSE && process.stdout.write(`[next] ${d}`));
  child.stderr.on("data", (d) => process.stderr.write(`[next] ${d}`));
  return child;
}

/** Stop `next start` and the server process it forks (killing only the parent leaves it running). */
function stopWeb(child) {
  if (!child || child.exitCode !== null || child.killed) return;
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    try {
      process.kill(-child.pid, "SIGTERM");
    } catch {
      child.kill("SIGTERM");
    }
  }
}

async function portInUse(port) {
  try {
    await fetch(`http://localhost:${port}/`, { signal: AbortSignal.timeout(1500) });
    return true;
  } catch (e) {
    return e?.name === "TimeoutError";
  }
}

async function shot(page, name) {
  const file = path.join(OUT, `${name}.png`);
  await page.screenshot({ path: file, fullPage: false });
  return file;
}

function nav(page, label) {
  return page.getByRole("navigation", { name: "Course sections" }).getByRole("link", { name: label, exact: true });
}

async function main() {
  await step("API is up", async () => {
    await waitForHttp(`${API}/health`, T(15000));
    return API;
  });

  if (!process.env.E2E_WEB_URL) {
    await step(`port ${PORT} is free for next start`, async () => {
      assert(
        !(await portInUse(PORT)),
        `port ${PORT} is already in use. Stop that server, set E2E_PORT to a free port (and allow it in the API's CORS_ORIGINS), or set E2E_WEB_URL to test a running app.`,
      );
    });
  }
  const web = startWeb();
  process.on("exit", () => stopWeb(web));

  const launch = { headless: !HEADED };
  if (process.env.E2E_CHROME) launch.executablePath = process.env.E2E_CHROME;
  else launch.channel = "chrome";
  const browser = await chromium.launch(launch);
  const pageErrors = [];

  try {
    await step("web app is up", async () => {
      await waitForHttp(`${WEB}/`, T(30000));
      return WEB;
    });

    const context = await browser.newContext({ viewport: { width: 1360, height: 900 }, colorScheme: "light" });
    const page = await context.newPage();
    page.on("pageerror", (e) => pageErrors.push(`pageerror: ${e.message}`));
    page.on("console", (m) => {
      if (m.type() === "error") pageErrors.push(`console: ${m.text()}`);
    });

    const title = `E2E probability ${new Date().toISOString().slice(0, 19).replace("T", " ")}`;
    let courseUrl = "";

    await step("the build talks to this API", async () => {
      const first = page.waitForRequest((r) => /\/courses(\?|$)/.test(r.url()), { timeout: T(15000) });
      await page.goto(`${WEB}/`);
      const url = (await first).url();
      assert(
        url.startsWith(`${API}/`),
        `the app calls ${url}, not ${API}. Rebuild with NEXT_PUBLIC_API_URL=${API} (a web/.env.local can override it).`,
      );
      return url;
    });

    await step("create a course", async () => {
      await page.goto(`${WEB}/`);
      await page.getByLabel("New course").fill(title);
      await page.getByRole("button", { name: "Create" }).click();
      await page.getByRole("link", { name: title }).click();
      await page.waitForURL(/\/courses\/[0-9a-f-]+$/, { timeout: T(15000) });
      courseUrl = page.url().replace(/\/$/, "");
      return courseUrl;
    });

    await step("upload a PDF and wait until it is ready", async () => {
      const buffer = await buildDeck();
      await page.locator('input[type="file"]').setInputFiles({ name: "e2e-deck.pdf", mimeType: "application/pdf", buffer });
      await page.getByText("Uploaded", { exact: true }).waitFor({ timeout: T(20000) });
      const row = page.locator('li[data-document][data-status="ready"]');
      await row.waitFor({ timeout: T(120000) });
      const text = await row.innerText();
      assert(text.includes(`${SLIDE_COUNT} slides`), `expected "${SLIDE_COUNT} slides" in the row, got: ${text}`);
      await shot(page, "01-documents");
      return text.replace(/\s+/g, " ");
    });

    await step("topics list slides as deep links", async () => {
      await nav(page, "Topics").click();
      await page.waitForURL(/\/topics$/);
      // Topics open by chapter: one folder per slide deck.
      const chapter = page.locator("[data-chapter]").first();
      try {
        await chapter.waitFor({ timeout: T(30000) });
      } catch {
        log("no topics yet; rebuilding");
        await page.getByRole("button", { name: "Rebuild topics" }).click();
        await chapter.waitFor({ timeout: T(90000) });
      }
      await shot(page, "02-topic-chapters");
      await chapter.click();
      await page.waitForURL(/\/topics\?chapter=/);
      await page.locator("[data-topic]").first().waitFor({ timeout: T(15000) });
      const topics = await page.locator("[data-topic]").count();
      const chips = page.locator("[data-topic] a[data-citation]");
      const href = await chips.first().getAttribute("href");
      assert(/\/documents\/[0-9a-f-]+\?slide=\d+$/.test(href ?? ""), `topic chip href looks wrong: ${href}`);
      await shot(page, "02-topics");
      return `${topics} topics, ${await chips.count()} slide links`;
    });

    await step("generate study notes", async () => {
      await nav(page, "Study notes").click();
      await page.waitForURL(/\/notes$/);
      await page.getByRole("button", { name: /Generate study notes|Regenerate notes/ }).click();
      // Notes open by chapter too; the coverage line sits above the folders.
      await page.locator("[data-chapter]").first().waitFor({ timeout: T(120000) });
      const summary = await page.getByText(/\d+ of \d+ slides? covered/).first().innerText();
      await page.locator("[data-chapter]").first().click();
      await page.locator("[data-section] a[data-citation]").first().waitFor({ timeout: T(15000) });
      const sections = await page.locator("[data-section]").count();
      const citations = await page.locator("[data-section] a[data-citation]").count();
      assert(citations > 0, "no citations in the notes");
      await shot(page, "03-study-notes");
      return `${sections} sections, ${citations} citations; ${summary}`;
    });

    await step("coverage headline and slide grid", async () => {
      await nav(page, "Study notes").click();
      await page.getByRole("link", { name: "Check every slide" }).click();
      await page.waitForURL(/\/coverage$/);
      const headline = page.getByTestId("coverage-headline");
      await headline.waitFor({ timeout: T(15000) });
      const text = (await headline.innerText()).trim();
      const m = /^(\d+) of (\d+) slides? covered \((\d+(?:\.\d)?)%\)$/.exec(text);
      assert(m, `headline format: ${text}`);
      assert(Number(m[2]) === SLIDE_COUNT, `expected ${SLIDE_COUNT} slides with text, headline says ${m[2]}`);
      const cells = page.locator("a[data-status][data-slide]");
      await cells.first().waitFor({ timeout: T(15000) });
      const count = await cells.count();
      assert(count === SLIDE_COUNT, `expected ${SLIDE_COUNT} grid cells, found ${count}`);
      const label = await cells.first().getAttribute("aria-label");
      assert(/^Slide 1\b.*\. (In the notes|Left out on purpose|No text|Missed)/.test(label ?? ""), `cell label: ${label}`);
      await shot(page, "04-coverage");
      return `${text}; first cell: "${label}"`;
    });

    await step("a citation opens the right slide, scrolled to and highlighted", async () => {
      await nav(page, "Study notes").click();
      await page.waitForURL(/\/notes$/);
      await page.locator("[data-chapter]").first().click();
      const chips = page.locator("[data-section] a[data-citation]");
      await chips.first().waitFor({ timeout: T(15000) });
      // Prefer a slide on the 2x2 handout page, which exercises region scrolling.
      const hrefs = await chips.evaluateAll((els) => els.map((e) => e.getAttribute("href")));
      const num = (h) => Number(/slide=(\d+)/.exec(h ?? "")?.[1] ?? 0);
      let index = hrefs.findIndex((h) => GRID_SLIDE_NUMBERS.includes(num(h)) && num(h) !== GRID_SLIDE_NUMBERS[0]);
      if (index < 0) index = hrefs.findIndex((h) => num(h) > 1);
      if (index < 0) index = 0;
      const href = hrefs[index];
      const n = num(href);
      await chips.nth(index).click();
      await page.waitForURL((u) => u.pathname.startsWith("/documents/") && u.searchParams.get("slide") === String(n), {
        timeout: T(15000),
      });
      const region = page.locator(`[data-slide="${n}"][data-flash="true"]`);
      await region.waitFor({ state: "attached", timeout: T(20000) });
      const box = await region.boundingBox();
      const vh = page.viewportSize().height;
      assert(box && box.y >= 0 && box.y < vh && box.y + box.height > 0, `slide ${n} region not in view: ${JSON.stringify(box)}`);
      const pageLabel = await page
        .locator(`[data-slide="${n}"]`)
        .locator("xpath=ancestor::*[@data-page][1]")
        .getAttribute("data-page");
      await shot(page, "05-reader-deep-link");
      const outlined = await page.locator(`[data-page="3"] [data-slide]`).count();
      return `${href} -> slide ${n} on page ${pageLabel}, in view at y=${Math.round(box.y)}; page 3 has ${outlined} outlined regions`;
    });

    await step("search finds slides and links to them", async () => {
      // Search is a pop-up opened from the icon in the course header.
      await page.goto(courseUrl);
      await page.getByTestId("open-search").click();
      await page.getByRole("dialog").getByRole("searchbox").fill("Bayes rule");
      const results = page.getByTestId("search-results").locator("li");
      await results.first().waitFor({ timeout: T(15000) });
      const first = results.first();
      const text = (await first.innerText()).replace(/\s+/g, " ");
      const href = await first.locator("a").getAttribute("href");
      assert(/Bayes/i.test(text), `first result doesn't mention Bayes: ${text}`);
      assert(/\?slide=\d+$/.test(href ?? ""), `result href: ${href}`);
      assert((await first.locator("mark").count()) > 0, "no highlighted terms in the snippet");
      await shot(page, "06-search");
      await first.locator("a").click();
      const n = /slide=(\d+)/.exec(href)[1];
      await page.locator(`[data-slide="${n}"][data-flash="true"]`).waitFor({ state: "attached", timeout: T(20000) });
      return `${await results.count()} results; first: ${text.slice(0, 80)}…`;
    });


    // -- round 3: past papers, trends, errata, practice, reviews, plan, note checker ------------
    let noteCheckerAvailable = true;
    const exam = new Date(Date.now() + 10 * 86400000);
    const examDate = `${exam.getFullYear()}-${String(exam.getMonth() + 1).padStart(2, "0")}-${String(exam.getDate()).padStart(2, "0")}`;

    await step("upload two past papers", async () => {
      await page.goto(courseUrl);
      await page.getByText("Past paper", { exact: true }).first().click();
      const input = page.locator('input[type="file"]');
      await input.setInputFiles([
        { name: "final_2019.pdf", mimeType: "application/pdf", buffer: await buildPaper({ year: 2019, kind: "Final" }) },
        { name: "midterm_2018.pdf", mimeType: "application/pdf", buffer: await buildPaper({ year: 2018, kind: "Midterm" }) },
      ]);
      await page.waitForFunction(
        () => document.querySelectorAll('li[data-document][data-status="ready"]').length >= 3,
        null,
        { timeout: T(120000) },
      );
      return "3 documents ready";
    });

    await step("past papers: questions, topics, metadata", async () => {
      await nav(page, "Past papers").click();
      await page.waitForURL(/\/papers$/);
      const questions = page.locator("[data-question]");
      await questions.first().waitFor({ timeout: T(60000) });
      const leaves = await page.locator("[data-question]:has(button:text-is('Answer'), button:text-is('Show answer'))").count();
      assert(leaves >= PAPER_QUESTIONS, `expected at least ${PAPER_QUESTIONS} leaf questions, saw ${leaves}`);
      const chips = await page.locator("[data-topic-chip]").count();
      assert(chips > 0, "no topic chips on any question");
      const chipText = (await page.locator("[data-topic-chip]").first().innerText()).replace(/\s+/g, " ");
      assert(/\d+%/.test(chipText), `chip has no confidence: ${chipText}`);
      await shot(page, "15-papers");

      // Edit the metadata of the first paper.
      await page.getByRole("button", { name: "Edit details" }).first().click();
      const form = page.getByRole("form", { name: /^Details of/ });
      await form.getByLabel("Year").fill("2017");
      await form.getByRole("button", { name: "Save" }).click();
      await page.getByText("Edited by you").first().waitFor({ timeout: T(10000) });
      const title = await page.locator("[data-paper]").first().locator("button[aria-expanded]").first().innerText();
      assert(/2017/.test(title), `title did not show the new year: ${title}`);

      // Re-map one question by hand.
      const target = page.locator("[data-question]:has([data-topic-chip])").first();
      await target.getByRole("button", { name: "Change topics" }).click();
      const boxes = target.getByRole("checkbox");
      const boxCount = await boxes.count();
      assert(boxCount >= 2, "topic picker has fewer than two topics");
      for (let i = 0; i < boxCount; i++) if (await boxes.nth(i).isChecked()) await boxes.nth(i).uncheck();
      await boxes.nth(boxCount - 1).check();
      await target.getByRole("button", { name: "Save topics" }).click();
      await target.locator("[data-topic-chip]", { hasText: "you" }).first().waitFor({ timeout: T(10000) });
      return `${chips} topic chips, metadata edited, one question re-mapped by hand`;
    });

    await step("past papers: generate answers with verifier badges and slide citations", async () => {
      await page.getByRole("button", { name: /Generate (missing )?answers|Regenerate all answers/ }).click();
      await page.locator("[data-verdict]").first().waitFor({ timeout: T(120000) });
      const target = page.locator("[data-question]:has([data-verdict])").first();
      await target.getByRole("button", { name: "Show answer" }).click();
      const pill = await target.locator("[data-verdict]").first().innerText();
      assert(/Verified|Disagrees|Unverifiable|Not checked/.test(pill), `verifier badge text: ${pill}`);
      const cites = await target.locator("a[data-citation]").count();
      assert(cites > 0, "the answer cites no slide");
      await shot(page, "16-papers-answers");
      return `badge "${pill.split("\n")[0].trim()}", ${cites} slide chips`;
    });

    await step("trends: chart, likely next, backtest caption", async () => {
      await nav(page, "Exam trends").click();
      await page.waitForURL(/\/trends$/);
      await page.getByTestId("marks-chart").waitFor({ timeout: T(30000) });
      const rows = await page.getByTestId("marks-chart").locator("li").count();
      assert(rows >= 2, `marks chart has ${rows} rows`);
      const dir = await page.getByTestId("marks-chart").locator("li").first().getAttribute("data-direction");
      assert(["rising", "steady", "falling"].includes(dir), `direction: ${dir}`);
      await page.getByTestId("likely-next").waitFor({ timeout: T(10000) });
      const caption = await page.getByTestId("backtest-caption").innerText();
      assert(/anecdote|within what chance|no better than|worse than/.test(caption), `caption is not hedged: ${caption}`);
      await shot(page, "17-trends");
      return `${rows} topics; caption: ${caption.slice(0, 90)}...`;
    });

    await step("errata: check slides, then the empty or filled list", async () => {
      await nav(page, "Slide mistakes").click();
      await page.waitForURL(/\/errata$/);
      const check = page.getByRole("button", { name: "Check slides" }).first();
      await check.waitFor({ timeout: T(15000) });
      await check.click();
      await page.getByRole("button", { name: "Check slides" }).first().waitFor({ timeout: T(60000) });
      await page.getByText(/No errors found|Nothing checked yet|possible errors?/).first().waitFor({ timeout: T(30000) });
      const issues = await page.locator("[data-issue]").count();
      const copy = page.getByRole("button", { name: "Copy the list" });
      assert((await copy.isDisabled()) === (issues === 0), "Copy as Markdown should be enabled exactly when there are issues");
      await shot(page, "18-errata");
      return issues ? `${issues} issues` : "no issues found (placeholder AI), Copy the list correctly disabled";
    });

    await step("practice: build a quiz, answer, see the grade and a summary", async () => {
      await nav(page, "Quiz").click();
      await page.waitForURL(/\/practice$/);
      await page.getByLabel("How many questions?", { exact: true }).fill("3");
      await page.getByRole("button", { name: "Start quiz" }).click();
      await page.waitForURL(/\?quiz=/, { timeout: T(15000) });
      const q = page.getByTestId("quiz-question");
      await q.waitFor({ timeout: T(60000) });
      const first = await q.locator("article").innerText();
      assert(first.trim().length > 20, "the question has no text");
      await shot(page, "19-practice-question");
      for (let i = 0; i < 3; i++) {
        await page.getByTestId("quiz-question").waitFor();
        // Leave the last answer blank so the quiz files a mistake card.
        if (i < 2) await page.getByLabel("Your answer").fill("1/6");
        await page.getByRole("button", { name: "Check answer" }).click();
        const result = page.getByTestId("quiz-result");
        await result.waitFor({ timeout: T(60000) });
        const text = await result.innerText();
        assert(/Correct|Partly correct|Mostly wrong|No credit/.test(text), `no grade in: ${text.slice(0, 120)}`);
        assert(/\d+%/.test(text), "no percentage");
        assert(/Correct answer/.test(text), "the correct answer isn't shown");
        if (i === 0) await shot(page, "20-practice-result");
        await page.getByRole("button", { name: /Next question|See summary/ }).click();
      }
      await page.getByTestId("quiz-summary").waitFor({ timeout: T(15000) });
      const summary = (await page.getByTestId("quiz-summary").innerText()).replace(/\s+/g, " ");
      assert(/average over 3 answered/.test(summary), `summary: ${summary.slice(0, 160)}`);
      await shot(page, "21-practice-summary");
      return `3 answered; ${summary.slice(0, 80)}...`;
    });

    await step("reviews: due count and a keyboard-graded card", async () => {
      await nav(page, "Review mistakes").click();
      await page.waitForURL(/\/reviews$/);
      const count = page.getByTestId("due-count");
      await count.waitFor({ timeout: T(15000) });
      const before = Number(/^(\d+)/.exec((await count.innerText()).trim())?.[1]);
      assert(before >= 1, `expected a mistake card to be due after the blank answer, saw "${await count.innerText()}"`);
      await page.getByTestId("review-card").waitFor();
      await shot(page, "22-review-front");
      await page.keyboard.press("Space");
      await page.getByTestId("card-back").waitFor({ timeout: T(5000) });
      await shot(page, "23-review-back");
      await page.keyboard.press("3");
      await page.waitForFunction(
        (n) => Number(/^(\d+)/.exec(document.querySelector('[data-testid="due-count"]')?.textContent?.trim() ?? "")?.[1]) === n,
        before - 1,
        { timeout: T(10000) },
      );
      return `${before} due -> ${before - 1} after pressing Space then 3`;
    });

    await step("plan: set an exam date, day-by-day plan, triage, mastery", async () => {
      await nav(page, "Study plan").click();
      await page.waitForURL(/\/plan$/);
      const form = page.getByRole("form", { name: "Exam settings" });
      await form.getByLabel("Exam date").waitFor({ timeout: T(15000) });
      await form.getByLabel("Exam date").fill(examDate);
      await form.getByLabel("Hours per day").fill("2");
      await form.getByLabel("Timezone").fill("UTC");
      await form.getByRole("button", { name: "Save" }).click();
      await page.getByText(/Saved\./).waitFor({ timeout: T(10000) });
      await page.locator("[data-day]").first().waitFor({ timeout: T(15000) });
      const days = await page.locator("[data-day]").count();
      const reasons = await page.locator("[data-day] [data-kind] p").first().innerText();
      assert(reasons.length > 5, "a block has no reason");
      const score = await page.getByTestId("score-change").innerText();
      assert(/\d+% → \d+%/.test(score), `score change: ${score}`);
      await shot(page, "24-plan");

      await page.getByRole("tab", { name: "Short on time" }).click();
      await page.getByTestId("cutoff").waitFor({ timeout: T(15000) });
      await shot(page, "25-triage");
      await page.getByRole("tab", { name: "My progress" }).click();
      await page.getByTestId("mastery").waitFor({ timeout: T(15000) });
      const bars = await page.getByTestId("mastery").locator("[role=img]").count();
      assert(bars >= 2, "mastery shows fewer than two topics");
      await shot(page, "26-mastery");
      return `${days} days, score ${score}, triage cut-off shown, ${bars} topics in mastery`;
    });

    await step("note checker: check a typed note, feedback sits beside the pad, pad untouched", async () => {
      await page.goto(courseUrl);
      const slides = page.locator('li[data-document][data-status="ready"]', { hasText: "e2e-deck.pdf" });
      await slides.locator("a").first().click();
      await page.waitForURL(/\/documents\//);
      await page.getByTestId("note-checker").waitFor({ timeout: T(30000) });
      const disabled = await page.getByRole("button", { name: /Check my notes: page/ }).isDisabled();
      if (disabled) {
        const why = await page.getByTestId("note-checker").innerText();
        if (/isn't available on this server/.test(why)) {
          noteCheckerAvailable = false;
          return "SKIPPED: the API has no note-checker endpoints (404)";
        }
        throw new Error(`check button disabled: ${why}`);
      }
      const text = "E[X] = 3 for a fair die";
      const pad = page.locator("textarea").first();
      await pad.fill(text);
      await page.getByText(/^Saved/).first().waitFor({ timeout: T(15000) });
      await page.getByRole("button", { name: "Check my notes: page 1" }).click();
      await page.getByText(/Checking your notes/).first().waitFor({ timeout: T(10000) }).catch(() => undefined);
      await page.waitForFunction(() => !document.body.innerText.includes("Checking your notes"), null, { timeout: T(90000) });
      await page.waitForTimeout(500);
      const panels = await page.locator("[data-feedback-panel]").count();
      const value = await pad.inputValue();
      assert(value === text, `the pad changed: "${value}"`);
      if (panels > 0) {
        const inside = await page.evaluate(
          () => [...document.querySelectorAll("[data-feedback-panel]")].some((el) => el.closest(".pad-ruled") !== null),
        );
        assert(!inside, "a feedback panel is inside a pad");
        const label = await page.locator("[data-feedback-panel]").first().getAttribute("aria-label");
        assert(/not part of your notes/i.test(label), `panel label: ${label}`);
      }

      // Handwriting can't be read by the offline model: the checker files an info finding for it.
      // That gives the feedback panel something to show, dismiss and keep apart from the pad.
      const firstPad = page.locator(".pad-ruled").first();
      await page.getByRole("radio", { name: "Draw" }).first().click();
      const box = await firstPad.boundingBox();
      await page.mouse.move(box.x + 20, box.y + 40);
      await page.mouse.down();
      await page.mouse.move(box.x + 70, box.y + 80, { steps: 6 });
      await page.mouse.move(box.x + 40, box.y + 120, { steps: 6 });
      await page.mouse.up();
      await page.getByText(/^Saved/).first().waitFor({ timeout: T(15000) });
      await page.getByRole("button", { name: "Check my notes: page 1" }).click();
      await page.locator("[data-feedback-panel]").first().waitFor({ timeout: T(90000) });
      const panel = page.locator("[data-feedback-panel][data-side='left']").first();
      const panelText = (await panel.innerText()).replace(/\s+/g, " ");
      assert(/checker/i.test(panelText) && /not part of your notes/i.test(panelText), `panel text: ${panelText}`);
      const nested = await page.evaluate(
        () => [...document.querySelectorAll("[data-feedback-panel]")].some((el) => el.closest(".pad-ruled") !== null),
      );
      assert(!nested, "a feedback panel is inside a pad");
      assert((await pad.inputValue()) === text, "checking changed the typed note");
      await shot(page, "27-note-checker");
      const items = await panel.locator("[data-feedback]").count();
      await panel.getByRole("button", { name: /Dismiss/ }).first().click();
      await page.waitForFunction(
        (n) => (document.querySelector("[data-feedback-panel][data-side='left']")?.querySelectorAll("[data-feedback]").length ?? 0) < n,
        items,
        { timeout: T(10000) },
      );
      return `${panels} panels for the typed note; handwriting gave ${items} item(s) (${panelText.slice(0, 70)}...); dismissed one; pad text unchanged`;
    });

    await step("note checker: summary chip on the course page", async () => {
      if (!noteCheckerAvailable) return "SKIPPED: no note-checker endpoints";
      await page.goto(courseUrl);
      const chip = page.getByTestId("feedback-chip");
      await chip.waitFor({ timeout: T(15000) });
      const t = await chip.innerText();
      assert(/Note checker/.test(t), `chip text: ${t}`);
      await shot(page, "28-course-chip");
      return t.replace(/\s+/g, " ");
    });

    await step("dark mode", async () => {
      await page.emulateMedia({ colorScheme: "dark" });
      await page.goto(`${courseUrl}/coverage`);
      await page.getByTestId("coverage-headline").waitFor({ timeout: T(15000) });
      await shot(page, "07-coverage-dark");
      await page.goto(`${courseUrl}/notes`);
      await page.locator("[data-chapter]").first().click();
      await page.locator("[data-section]").first().waitFor({ timeout: T(15000) });
      await shot(page, "08-notes-dark");
      await page.goto(`${courseUrl}/trends`);
      await page.getByTestId("marks-chart").waitFor({ timeout: T(15000) });
      await shot(page, "29-trends-dark");
      await page.goto(`${courseUrl}/plan`);
      await page.locator("[data-day]").first().waitFor({ timeout: T(15000) });
      await shot(page, "30-plan-dark");
      const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      assert(bg !== "rgb(246, 245, 241)", `body background still light in dark mode: ${bg}`);
      return `body background ${bg}`;
    });

    await step("phone width", async () => {
      const phone = await browser.newContext({
        viewport: { width: 390, height: 844 },
        deviceScaleFactor: 2,
        isMobile: true,
        hasTouch: true,
      });
      const p = await phone.newPage();
      p.on("pageerror", (e) => pageErrors.push(`pageerror (phone): ${e.message}`));
      const overflow = [];
      for (const [slug, name, ready] of [
        ["", "09-phone-documents", "li[data-document]"],
        ["/topics", "10-phone-topics", "[data-chapter]"],
        ["/notes", "11-phone-notes", "[data-chapter]"],
        ["/coverage", "12-phone-coverage", "a[data-status]"],
        ["/papers", "31-phone-papers", "[data-question]"],
        ["/trends", "32-phone-trends", "[data-testid=marks-chart] li"],
        ["/errata", "33-phone-errata", "h2:visible"],
        ["/practice", "34-phone-practice", "form[aria-label='Build a quiz']"],
        ["/reviews", "35-phone-reviews", "[data-testid=due-count]"],
        ["/plan", "36-phone-plan", "[data-day]"],
      ]) {
        await p.goto(`${courseUrl}${slug}`);
        await p.locator(ready).first().waitFor({ timeout: T(15000) });
        const wide = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        if (wide > 1) overflow.push(`${slug || "/"} (+${wide}px)`);
        await shot(p, name);
      }
      const chip = p.locator('a[href*="?slide="]').first();
      await p.goto(`${courseUrl}/notes`);
      await p.locator("[data-chapter]").first().click();
      await chip.waitFor({ timeout: T(15000) });
      await chip.click();
      await p.waitForURL(/\/documents\/.+\?slide=\d+/);
      await p.locator('[data-flash="true"]').waitFor({ state: "attached", timeout: T(20000) });
      await shot(p, "14-phone-reader");
      await phone.close();
      assert(overflow.length === 0, `horizontal scroll at phone width: ${overflow.join(", ")}`);
      return "no horizontal scroll";
    });

    const serious = pageErrors.filter((e) => !/Failed to load resource/.test(e));
    await step("no page errors", async () => {
      assert(serious.length === 0, serious.slice(0, 5).join("\n"));
      return pageErrors.length ? `${pageErrors.length} resource warnings ignored` : "";
    });
  } finally {
    await browser.close().catch(() => undefined);
    stopWeb(web);
  }
}

main()
  .catch(() => {
    failed = true;
  })
  .finally(() => {
    console.log("");
    for (const s of steps) console.log(`${s.ok ? "PASS" : "FAIL"}  ${s.name}`);
    console.log(`\nScreenshots: ${OUT}`);
    process.exit(failed ? 1 : 0);
  });
