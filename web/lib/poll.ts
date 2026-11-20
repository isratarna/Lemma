/**
 * Polling with exponential backoff, for ingestion and background jobs.
 *
 * The delay starts at `initialMs` and grows by `factor` up to `maxMs`. It drops
 * back to `initialMs` whenever `changed(prev, next)` says the value moved (for
 * example, the progress went up), so an active job is followed closely and an
 * idle one is asked less and less often. Transient errors (network, 5xx, 429)
 * are retried with the same backoff; any other error, or `maxErrors` transient
 * ones in a row, rejects.
 */

export interface PollOptions<T> {
  isDone: (value: T) => boolean;
  onUpdate?: (value: T) => void;
  /** True when the value moved enough to reset the backoff. */
  changed?: (prev: T | undefined, next: T) => boolean;
  isRetryableError?: (error: unknown) => boolean;
  signal?: AbortSignal;
  initialMs?: number;
  factor?: number;
  maxMs?: number;
  maxErrors?: number;
  /** Wait before the first fetch (use when the caller already has a fresh value). */
  delayFirst?: boolean;
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
}

export class PollAbortedError extends Error {
  constructor() {
    super("Polling was cancelled.");
    this.name = "PollAbortedError";
  }
}

export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new PollAbortedError());
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new PollAbortedError());
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

/** The delay after `step` consecutive unchanged polls (step 0 = initial). */
export function backoffDelay(
  step: number,
  { initialMs = 1000, factor = 1.5, maxMs = 8000 }: { initialMs?: number; factor?: number; maxMs?: number } = {},
): number {
  return Math.min(maxMs, Math.round(initialMs * factor ** Math.max(0, step)));
}

export async function pollWithBackoff<T>(
  fetchOnce: (signal?: AbortSignal) => Promise<T>,
  options: PollOptions<T>,
): Promise<T> {
  const {
    isDone,
    onUpdate,
    changed = () => false,
    isRetryableError = () => true,
    signal,
    maxErrors = 5,
    delayFirst = false,
    sleep: wait = sleep,
  } = options;
  const timing = { initialMs: options.initialMs, factor: options.factor, maxMs: options.maxMs };

  let step = 0;
  let errors = 0;
  let prev: T | undefined;

  if (delayFirst) await wait(backoffDelay(0, timing), signal);

  for (;;) {
    if (signal?.aborted) throw new PollAbortedError();
    let value: T;
    try {
      value = await fetchOnce(signal);
    } catch (e) {
      if (signal?.aborted) throw new PollAbortedError();
      errors += 1;
      if (!isRetryableError(e) || errors >= maxErrors) throw e;
      await wait(backoffDelay(step, timing), signal);
      step += 1;
      continue;
    }
    errors = 0;
    onUpdate?.(value);
    if (isDone(value)) return value;
    step = changed(prev, value) ? 0 : step + 1;
    prev = value;
    await wait(backoffDelay(step, timing), signal);
  }
}

// -- status helpers ------------------------------------------------------------------

export function isTerminalDocumentStatus(status: string): boolean {
  return status === "ready" || status === "failed";
}

export function isTerminalJobStatus(status: string): boolean {
  return status === "done" || status === "failed";
}

/** Reset the backoff when status or progress (to the percent) changed. */
export function progressChanged(
  prev: { status: string; progress: number } | undefined,
  next: { status: string; progress: number },
): boolean {
  if (!prev) return false;
  return prev.status !== next.status || Math.round(prev.progress * 100) !== Math.round(next.progress * 100);
}
