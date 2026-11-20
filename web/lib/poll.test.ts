import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import {
  PollAbortedError,
  backoffDelay,
  isTerminalDocumentStatus,
  isTerminalJobStatus,
  pollWithBackoff,
  progressChanged,
} from "./poll";

type Job = { status: string; progress: number };

/** A scripted fetcher plus a fake sleep that records the delays it was asked for. */
function script(values: (Job | Error)[]) {
  let i = 0;
  const fetchOnce = vi.fn(async () => {
    const v = values[Math.min(i++, values.length - 1)];
    if (v instanceof Error) throw v;
    return v;
  });
  const delays: number[] = [];
  const sleep = vi.fn(async (ms: number) => {
    delays.push(ms);
  });
  return { fetchOnce, sleep, delays };
}

const done = (j: Job) => isTerminalJobStatus(j.status);

describe("backoffDelay", () => {
  it("grows geometrically and caps at maxMs", () => {
    const t = { initialMs: 1000, factor: 2, maxMs: 5000 };
    expect([0, 1, 2, 3, 4].map((s) => backoffDelay(s, t))).toEqual([1000, 2000, 4000, 5000, 5000]);
  });
  it("defaults to 1 s x1.5 up to 8 s", () => {
    expect(backoffDelay(0)).toBe(1000);
    expect(backoffDelay(1)).toBe(1500);
    expect(backoffDelay(20)).toBe(8000);
  });
});

describe("pollWithBackoff", () => {
  it("polls until done, backing off while nothing changes", async () => {
    const queued = { status: "queued", progress: 0 };
    const { fetchOnce, sleep, delays } = script([queued, queued, queued, { status: "done", progress: 1 }]);
    const updates: Job[] = [];
    const result = await pollWithBackoff(fetchOnce, {
      isDone: done,
      onUpdate: (j) => updates.push(j),
      sleep,
      initialMs: 100,
      factor: 2,
      maxMs: 1000,
    });
    expect(result.status).toBe("done");
    expect(fetchOnce).toHaveBeenCalledTimes(4);
    expect(updates).toHaveLength(4);
    expect(delays).toEqual([200, 400, 800]);
  });

  it("resets the delay when progress moves", async () => {
    const { fetchOnce, sleep, delays } = script([
      { status: "running", progress: 0.1 },
      { status: "running", progress: 0.1 },
      { status: "running", progress: 0.5 },
      { status: "running", progress: 0.5 },
      { status: "done", progress: 1 },
    ]);
    await pollWithBackoff(fetchOnce, {
      isDone: done,
      changed: progressChanged,
      sleep,
      initialMs: 100,
      factor: 2,
    });
    // 0.1 -> (unchanged) 200 -> 400 -> (moved to 0.5) reset 100 -> (unchanged) 200
    expect(delays).toEqual([200, 400, 100, 200]);
  });

  it("waits before the first fetch when delayFirst is set", async () => {
    const { fetchOnce, sleep, delays } = script([{ status: "done", progress: 1 }]);
    await pollWithBackoff(fetchOnce, { isDone: done, sleep, initialMs: 250, delayFirst: true });
    expect(delays).toEqual([250]);
  });

  it("retries transient errors and gives up on others", async () => {
    const transient = new ApiError("network", 0, "offline");
    const { fetchOnce, sleep } = script([transient, transient, { status: "done", progress: 1 }]);
    const ok = await pollWithBackoff(fetchOnce, {
      isDone: done,
      sleep,
      isRetryableError: (e) => (e instanceof ApiError ? e.retryable : false),
    });
    expect(ok.status).toBe("done");

    const fatal = new ApiError("http", 404, "Not found.");
    const s2 = script([fatal]);
    await expect(
      pollWithBackoff(s2.fetchOnce, {
        isDone: done,
        sleep: s2.sleep,
        isRetryableError: (e) => (e instanceof ApiError ? e.retryable : false),
      }),
    ).rejects.toBe(fatal);
    expect(s2.fetchOnce).toHaveBeenCalledTimes(1);
  });

  it("stops after maxErrors consecutive transient errors", async () => {
    const err = new ApiError("http", 503, "down");
    const { fetchOnce, sleep } = script([err]);
    await expect(pollWithBackoff(fetchOnce, { isDone: done, sleep, maxErrors: 3 })).rejects.toBe(err);
    expect(fetchOnce).toHaveBeenCalledTimes(3);
  });

  it("rejects with PollAbortedError when aborted", async () => {
    const ctrl = new AbortController();
    const fetchOnce = vi.fn(async () => {
      ctrl.abort();
      return { status: "running", progress: 0 };
    });
    await expect(
      pollWithBackoff(fetchOnce, { isDone: done, signal: ctrl.signal, initialMs: 10 }),
    ).rejects.toBeInstanceOf(PollAbortedError);
  });

  it("aborts a real sleep promptly", async () => {
    vi.useFakeTimers();
    try {
      const ctrl = new AbortController();
      const p = pollWithBackoff(async () => ({ status: "running", progress: 0 }), {
        isDone: done,
        signal: ctrl.signal,
        initialMs: 60_000,
      });
      const assertion = expect(p).rejects.toBeInstanceOf(PollAbortedError);
      await vi.advanceTimersByTimeAsync(10);
      ctrl.abort();
      await assertion;
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("status helpers", () => {
  it("knows terminal statuses", () => {
    expect(isTerminalDocumentStatus("ready")).toBe(true);
    expect(isTerminalDocumentStatus("failed")).toBe(true);
    expect(isTerminalDocumentStatus("processing")).toBe(false);
    expect(isTerminalDocumentStatus("uploaded")).toBe(false);
    expect(isTerminalJobStatus("done")).toBe(true);
    expect(isTerminalJobStatus("queued")).toBe(false);
  });

  it("detects progress changes at percent granularity", () => {
    expect(progressChanged(undefined, { status: "running", progress: 0.2 })).toBe(false);
    expect(progressChanged({ status: "queued", progress: 0 }, { status: "running", progress: 0 })).toBe(true);
    expect(progressChanged({ status: "running", progress: 0.201 }, { status: "running", progress: 0.203 })).toBe(false);
    expect(progressChanged({ status: "running", progress: 0.2 }, { status: "running", progress: 0.3 })).toBe(true);
  });
});
