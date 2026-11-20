import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AutosaveQueue, type SaveContext, type SaveStatus } from "./autosave";

interface Call {
  key: string;
  payload: string;
  ctx: SaveContext;
  resolve: () => void;
  reject: (e: unknown) => void;
}

/** A save function whose calls stay pending until the test settles them. */
function controllableSave() {
  const calls: Call[] = [];
  const save = vi.fn(
    (key: string, payload: string, ctx: SaveContext) =>
      new Promise<void>((resolve, reject) => {
        calls.push({ key, payload, ctx, resolve, reject });
      }),
  );
  return { calls, save };
}

/** Let promise callbacks run. */
const tick = () => vi.advanceTimersByTimeAsync(0);

describe("AutosaveQueue", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("debounces and sends only the latest payload (latest wins)", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 800 });

    q.schedule("1:left", "a");
    await vi.advanceTimersByTimeAsync(500);
    q.schedule("1:left", "ab");
    await vi.advanceTimersByTimeAsync(500);
    q.schedule("1:left", "abc");
    expect(save).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(800);
    expect(save).toHaveBeenCalledTimes(1);
    expect(calls[0].payload).toBe("abc");
  });

  it("debounces keys independently", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 800 });
    q.schedule("1:left", "L");
    q.schedule("1:right", "R");
    await vi.advanceTimersByTimeAsync(800);
    expect(calls.map((c) => [c.key, c.payload])).toEqual([
      ["1:left", "L"],
      ["1:right", "R"],
    ]);
  });

  it("never has two requests in flight for one key; edits during a save go next", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 100 });

    q.schedule("k", "v1");
    await vi.advanceTimersByTimeAsync(100);
    expect(calls).toHaveLength(1);

    q.schedule("k", "v2");
    q.schedule("k", "v3");
    await vi.advanceTimersByTimeAsync(100); // debounce elapses while v1 is in flight
    expect(calls).toHaveLength(1);

    calls[0].resolve();
    await tick();
    expect(calls).toHaveLength(2);
    expect(calls[1].payload).toBe("v3");
  });

  it("reports pending → saving → saved", async () => {
    const { calls, save } = controllableSave();
    const statuses: SaveStatus[] = [];
    const q = new AutosaveQueue<string>({
      save,
      debounceMs: 100,
      onStatusChange: (s) => statuses.push(s),
    });
    expect(q.status).toBe("idle");
    q.schedule("k", "x");
    await vi.advanceTimersByTimeAsync(100);
    calls[0].resolve();
    await tick();
    expect(statuses).toEqual(["pending", "saving", "saved"]);
    expect(q.hasUnsaved()).toBe(false);
  });

  it("retries transient failures with backoff and keeps the payload", async () => {
    const { calls, save } = controllableSave();
    const statuses: SaveStatus[] = [];
    const q = new AutosaveQueue<string>({
      save,
      debounceMs: 100,
      retryDelaysMs: [1000, 3000],
      onStatusChange: (s) => statuses.push(s),
    });

    q.schedule("k", "x");
    await vi.advanceTimersByTimeAsync(100);
    calls[0].reject(new Error("offline"));
    await tick();
    expect(q.status).toBe("retrying");
    expect(q.hasUnsaved()).toBe(true);

    await vi.advanceTimersByTimeAsync(999);
    expect(calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(calls).toHaveLength(2);
    expect(calls[1].payload).toBe("x");

    calls[1].reject(new Error("still offline"));
    await tick();
    await vi.advanceTimersByTimeAsync(2999);
    expect(calls).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(calls).toHaveLength(3);

    // The last delay repeats.
    calls[2].reject(new Error("again"));
    await tick();
    await vi.advanceTimersByTimeAsync(3000);
    expect(calls).toHaveLength(4);

    calls[3].resolve();
    await tick();
    expect(q.status).toBe("saved");
    expect(statuses).toContain("retrying");
  });

  it("a newer edit replaces the payload being retried", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 100, retryDelaysMs: [5000] });
    q.schedule("k", "old");
    await vi.advanceTimersByTimeAsync(100);
    calls[0].reject(new Error("offline"));
    await tick();

    q.schedule("k", "new");
    await vi.advanceTimersByTimeAsync(100);
    expect(calls).toHaveLength(2);
    expect(calls[1].payload).toBe("new");
  });

  it("does not overwrite a newer edit when an older in-flight save fails", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 100, retryDelaysMs: [1000] });
    q.schedule("k", "v1");
    await vi.advanceTimersByTimeAsync(100);
    q.schedule("k", "v2");
    calls[0].reject(new Error("boom"));
    await tick();
    await vi.advanceTimersByTimeAsync(1000);
    expect(calls.at(-1)!.payload).toBe("v2");
  });

  it("stops retrying non-retryable errors until the next edit", async () => {
    const { calls, save } = controllableSave();
    const err = new Error("422");
    const q = new AutosaveQueue<string>({
      save,
      debounceMs: 100,
      isRetryable: (e) => e !== err,
    });
    q.schedule("k", "bad");
    await vi.advanceTimersByTimeAsync(100);
    calls[0].reject(err);
    await tick();
    expect(q.status).toBe("failed");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(calls).toHaveLength(1);

    q.schedule("k", "good");
    await vi.advanceTimersByTimeAsync(100);
    expect(calls).toHaveLength(2);
    calls[1].resolve();
    await tick();
    expect(q.status).toBe("saved");
  });

  it("flush skips the debounce and passes keepalive through", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 800 });
    q.schedule("a", "1");
    q.schedule("b", "2");
    const done = q.flush({ keepalive: true });
    await tick();
    expect(calls.map((c) => c.payload)).toEqual(["1", "2"]);
    expect(calls.every((c) => c.ctx.keepalive)).toBe(true);
    calls.forEach((c) => c.resolve());
    await done;
    expect(q.hasUnsaved()).toBe(false);
    // The cancelled debounce timers must not send again.
    await vi.advanceTimersByTimeAsync(1000);
    expect(calls).toHaveLength(2);
  });

  it("flush waits for an in-flight save and then sends the newest edit", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 100 });
    q.schedule("k", "v1");
    await vi.advanceTimersByTimeAsync(100);
    q.schedule("k", "v2");
    let flushed = false;
    const done = q.flush().then(() => (flushed = true));
    await tick();
    expect(calls).toHaveLength(1);
    calls[0].resolve();
    await tick();
    expect(calls[1].payload).toBe("v2");
    expect(flushed).toBe(false);
    calls[1].resolve();
    await done;
    expect(flushed).toBe(true);
  });

  it("retryNow retries immediately instead of waiting for backoff", async () => {
    const { calls, save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 100, retryDelaysMs: [60_000] });
    q.schedule("k", "x");
    await vi.advanceTimersByTimeAsync(100);
    calls[0].reject(new Error("offline"));
    await tick();
    q.retryNow();
    await tick();
    expect(calls).toHaveLength(2);
  });

  it("dispose stops timers", async () => {
    const { save } = controllableSave();
    const q = new AutosaveQueue<string>({ save, debounceMs: 100 });
    q.schedule("k", "x");
    q.dispose();
    await vi.advanceTimersByTimeAsync(1000);
    expect(save).not.toHaveBeenCalled();
    expect(q.peekPending("k")).toBe("x");
  });
});
