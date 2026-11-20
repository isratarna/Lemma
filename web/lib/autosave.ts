/**
 * Debounced, per-key autosave queue.
 *
 * - Latest wins: scheduling a key again replaces its unsent payload and
 *   restarts the debounce.
 * - At most one request per key is in flight, so the server never receives
 *   writes for the same note out of order. Edits made during a request are
 *   sent after it completes.
 * - Retryable failures (network, 5xx, 429) are retried with backoff. The
 *   payload is kept until it is saved or superseded by a newer one.
 * - Non-retryable failures (e.g. 422) stop retrying and report "failed";
 *   the next edit or `retryNow()` tries again.
 *
 * Framework-agnostic and timer-driven so it can be unit tested with fake timers.
 */

export type SaveStatus =
  | "idle" // nothing has been edited yet
  | "pending" // edits waiting for the debounce
  | "saving" // a request is in flight
  | "saved" // everything is on the server
  | "retrying" // last attempt failed with a transient error; will retry
  | "failed"; // last attempt failed permanently; needs a new edit or retryNow()

export interface SaveContext {
  /** True when flushing during page unload: use `fetch(..., {keepalive})`. */
  keepalive: boolean;
}

export interface AutosaveOptions<T> {
  save: (key: string, payload: T, ctx: SaveContext) => Promise<unknown>;
  debounceMs?: number;
  /** Delay before each retry; the last value repeats. */
  retryDelaysMs?: number[];
  isRetryable?: (error: unknown) => boolean;
  onStatusChange?: (status: SaveStatus, lastError: unknown) => void;
}

interface Entry<T> {
  pending: { payload: T } | null;
  timer: ReturnType<typeof setTimeout> | null;
  inFlight: Promise<void> | null;
  attempt: number;
  state: "ok" | "retrying" | "failed";
  lastError: unknown;
}

export const DEFAULT_DEBOUNCE_MS = 800;
export const DEFAULT_RETRY_DELAYS_MS = [1_000, 2_000, 5_000, 10_000, 30_000];

export class AutosaveQueue<T> {
  private readonly entries = new Map<string, Entry<T>>();
  private readonly save: AutosaveOptions<T>["save"];
  private readonly debounceMs: number;
  private readonly retryDelaysMs: number[];
  private readonly isRetryable: (error: unknown) => boolean;
  private readonly onStatusChange?: AutosaveOptions<T>["onStatusChange"];
  private everSaved = false;
  private lastStatus: SaveStatus = "idle";
  private lastError: unknown = undefined;
  private disposed = false;

  constructor(options: AutosaveOptions<T>) {
    this.save = options.save;
    this.debounceMs = options.debounceMs ?? DEFAULT_DEBOUNCE_MS;
    this.retryDelaysMs = options.retryDelaysMs?.length
      ? options.retryDelaysMs
      : DEFAULT_RETRY_DELAYS_MS;
    this.isRetryable = options.isRetryable ?? (() => true);
    this.onStatusChange = options.onStatusChange;
  }

  /** Queue `payload` for `key`, replacing any unsent payload for that key. */
  schedule(key: string, payload: T): void {
    if (this.disposed) return;
    const entry = this.entry(key);
    entry.pending = { payload };
    if (entry.state === "failed") {
      entry.state = "ok";
      entry.attempt = 0;
    }
    this.clearTimer(entry);
    entry.timer = setTimeout(() => {
      entry.timer = null;
      void this.run(key);
    }, this.debounceMs);
    this.emit();
  }

  /**
   * Send everything pending now, skipping the debounce. Resolves once every
   * request started by this call has settled (failures are not retried
   * within the returned promise; they are scheduled as usual).
   */
  flush(ctx: SaveContext = { keepalive: false }): Promise<void> {
    const runs: Promise<void>[] = [];
    for (const [key, entry] of this.entries) {
      if (entry.pending || entry.inFlight) {
        this.clearTimer(entry);
        runs.push(this.run(key, ctx));
      }
    }
    return Promise.all(runs).then(() => undefined);
  }

  /** Retry failed/retrying keys immediately (e.g. when the browser comes online). */
  retryNow(): void {
    for (const [key, entry] of this.entries) {
      if (entry.state !== "ok" && entry.pending && !entry.inFlight) {
        this.clearTimer(entry);
        entry.state = "ok";
        void this.run(key);
      }
    }
  }

  /** True if any edit has not yet been confirmed by the server. */
  hasUnsaved(): boolean {
    for (const entry of this.entries.values()) {
      if (entry.pending || entry.inFlight) return true;
    }
    return false;
  }

  /** Latest payload not yet confirmed by the server for `key`, if any. */
  peekPending(key: string): T | undefined {
    return this.entries.get(key)?.pending?.payload;
  }

  get status(): SaveStatus {
    return this.lastStatus;
  }

  /** Stop all timers. Pending payloads are kept (call flush() first to send them). */
  dispose(): void {
    this.disposed = true;
    for (const entry of this.entries.values()) this.clearTimer(entry);
  }

  // -------------------------------------------------------------------------

  private entry(key: string): Entry<T> {
    let e = this.entries.get(key);
    if (!e) {
      e = { pending: null, timer: null, inFlight: null, attempt: 0, state: "ok", lastError: null };
      this.entries.set(key, e);
    }
    return e;
  }

  private clearTimer(entry: Entry<T>): void {
    if (entry.timer !== null) {
      clearTimeout(entry.timer);
      entry.timer = null;
    }
  }

  private run(key: string, ctx: SaveContext = { keepalive: false }): Promise<void> {
    const entry = this.entry(key);
    if (entry.inFlight) {
      // Send whatever is newest once the current request settles. Skip if a
      // retry was scheduled in the meantime: its timer owns the next attempt.
      return entry.inFlight.then(() =>
        entry.inFlight || (entry.pending && entry.state === "ok" && entry.timer === null)
          ? this.run(key, ctx)
          : undefined,
      );
    }
    if (!entry.pending) return Promise.resolve();

    const { payload } = entry.pending;
    entry.pending = null;

    let settle!: () => void;
    const done = new Promise<void>((resolve) => (settle = resolve));
    entry.inFlight = done;
    this.emit();

    void (async () => {
      try {
        await this.save(key, payload, ctx);
        entry.attempt = 0;
        entry.state = "ok";
        entry.lastError = null;
        this.everSaved = true;
      } catch (error) {
        entry.lastError = error;
        // Keep the payload unless a newer edit has already replaced it.
        if (!entry.pending) entry.pending = { payload };
        if (this.isRetryable(error) && !this.disposed) {
          entry.state = "retrying";
          const delay =
            this.retryDelaysMs[Math.min(entry.attempt, this.retryDelaysMs.length - 1)];
          entry.attempt += 1;
          this.clearTimer(entry);
          entry.timer = setTimeout(() => {
            entry.timer = null;
            void this.run(key);
          }, delay);
        } else {
          entry.state = "failed";
        }
      } finally {
        entry.inFlight = null;
      }
      this.emit();
      settle();
    })();

    return done;
  }

  private computeStatus(): { status: SaveStatus; error: unknown } {
    let failed: unknown = undefined;
    let retrying: unknown = undefined;
    let hasFailed = false;
    let hasRetrying = false;
    let saving = false;
    let pending = false;
    for (const e of this.entries.values()) {
      if (e.state === "failed" && e.pending) {
        hasFailed = true;
        failed = e.lastError;
      } else if (e.state === "retrying") {
        hasRetrying = true;
        retrying = e.lastError;
      }
      if (e.inFlight) saving = true;
      else if (e.pending) pending = true;
    }
    if (hasFailed) return { status: "failed", error: failed };
    if (hasRetrying) return { status: "retrying", error: retrying };
    if (saving) return { status: "saving", error: undefined };
    if (pending) return { status: "pending", error: undefined };
    return { status: this.everSaved ? "saved" : "idle", error: undefined };
  }

  private emit(): void {
    const { status, error } = this.computeStatus();
    if (status !== this.lastStatus || error !== this.lastError) {
      this.lastStatus = status;
      this.lastError = error;
      this.onStatusChange?.(status, error);
    }
  }
}
