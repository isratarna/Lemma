#!/usr/bin/env node
// End-to-end check of the built web app against a real Lemma API.
//
//   1. create a course and upload a generated PDF (3 single slides + a 2x2 handout page)
//   2. wait for processing, open Topics, generate Study notes
//   3. open Coverage and check the headline and the slide grid
//   4. click a citation and land on the right slide (scrolled to and highlighted)
//   5. search, and open a result
//   6. phone width and dark mode screenshots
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
import { GRID_SLIDE_NUMBERS, SLIDE_COUNT, buildDeck } from "./fixtures.mjs";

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
      const topic = page.locator("[data-topic]").first();
      try {
        await topic.waitFor({ timeout: T(30000) });
      } catch {
        log("no topics yet; rebuilding");
        await page.getByRole("button", { name: "Rebuild topics" }).click();
        await topic.waitFor({ timeout: T(90000) });
      }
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
      await page.locator("[data-section] a[data-citation]").first().waitFor({ timeout: T(120000) });
      const sections = await page.locator("[data-section]").count();
      const citations = await page.locator("[data-section] a[data-citation]").count();
      assert(citations > 0, "no citations in the notes");
      const summary = await page.getByText(/\d+ of \d+ slides? cited/).first().innerText();
      await shot(page, "03-study-notes");
      return `${sections} sections, ${citations} citations; ${summary}`;
    });

    await step("coverage headline and slide grid", async () => {
      await nav(page, "Coverage").click();
      await page.waitForURL(/\/coverage$/);
      const headline = page.getByTestId("coverage-headline");
      await headline.waitFor({ timeout: T(15000) });
      const text = (await headline.innerText()).trim();
      const m = /^(\d+) of (\d+) slides? cited \((\d+(?:\.\d)?)%\)$/.exec(text);
      assert(m, `headline format: ${text}`);
      assert(Number(m[2]) === SLIDE_COUNT, `expected ${SLIDE_COUNT} slides with text, headline says ${m[2]}`);
      const cells = page.locator("a[data-status][data-slide]");
      await cells.first().waitFor({ timeout: T(15000) });
      const count = await cells.count();
      assert(count === SLIDE_COUNT, `expected ${SLIDE_COUNT} grid cells, found ${count}`);
      const label = await cells.first().getAttribute("aria-label");
      assert(/^Slide 1\b.*\. (Cited|Backfilled|Skipped|No text|Missing)/.test(label ?? ""), `cell label: ${label}`);
      await shot(page, "04-coverage");
      return `${text}; first cell: "${label}"`;
    });

    await step("a citation opens the right slide, scrolled to and highlighted", async () => {
      await nav(page, "Study notes").click();
      await page.waitForURL(/\/notes$/);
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
      await page.goto(`${courseUrl}/search`);
      await page.getByLabel("Search this course").fill("Bayes rule");
      const results = page.getByTestId("search-results").locator("li");
      await results.first().waitFor({ timeout: T(15000) });
      await page.waitForURL(/\?q=Bayes(\+|%20)rule/, { timeout: T(5000) });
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

    await step("dark mode", async () => {
      await page.emulateMedia({ colorScheme: "dark" });
      await page.goto(`${courseUrl}/coverage`);
      await page.getByTestId("coverage-headline").waitFor({ timeout: T(15000) });
      await shot(page, "07-coverage-dark");
      await page.goto(`${courseUrl}/notes`);
      await page.locator("[data-section]").first().waitFor({ timeout: T(15000) });
      await shot(page, "08-notes-dark");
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
        ["/topics", "10-phone-topics", "[data-topic]"],
        ["/notes", "11-phone-notes", "[data-section]"],
        ["/coverage", "12-phone-coverage", "a[data-status]"],
        ["/search?q=variance", "13-phone-search", "[data-testid=search-results] li"],
      ]) {
        await p.goto(`${courseUrl}${slug}`);
        await p.locator(ready).first().waitFor({ timeout: T(15000) });
        const wide = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
        if (wide > 1) overflow.push(`${slug || "/"} (+${wide}px)`);
        await shot(p, name);
      }
      const chip = p.locator('a[href*="?slide="]').first();
      await p.goto(`${courseUrl}/notes`);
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
