"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, isApiError, type Job } from "./api";
import { PollAbortedError, isTerminalJobStatus, pollWithBackoff, progressChanged } from "./poll";

function readStored(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStored(key: string, value: string | null) {
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    // Storage unavailable: a reload just forgets the job.
  }
}

export interface JobRunner {
  job: Job | null;
  /** Error starting, polling or retrying (not the job's own failure: see job.error). */
  error: unknown;
  /** Starting, queued or running. */
  active: boolean;
  start: () => Promise<void>;
  retry: () => Promise<void>;
}

/**
 * Start a background job and follow it to the end with backoff polling.
 * The job id is kept in sessionStorage under `storageKey`, so a reload picks
 * the progress bar back up instead of losing track of a running job.
 */
export function useJob({
  storageKey,
  start,
  onDone,
}: {
  storageKey: string;
  start: () => Promise<Job>;
  onDone: (job: Job) => void;
}): JobRunner {
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<unknown>(undefined);
  const [starting, setStarting] = useState(false);
  const ctrlRef = useRef<AbortController | null>(null);
  const onDoneRef = useRef(onDone);
  const startRef = useRef(start);
  useEffect(() => {
    onDoneRef.current = onDone;
    startRef.current = start;
  });

  const follow = useCallback(
    (initial: Job) => {
      ctrlRef.current?.abort();
      const ctrl = new AbortController();
      ctrlRef.current = ctrl;
      setJob(initial);
      setError(undefined);
      const finish = (final: Job) => {
        if (ctrl.signal.aborted) return;
        writeStored(storageKey, final.status === "failed" ? final.id : null);
        if (final.status === "done") onDoneRef.current(final);
      };
      if (isTerminalJobStatus(initial.status)) {
        finish(initial);
        return;
      }
      writeStored(storageKey, initial.id);
      pollWithBackoff((signal) => api.getJob(initial.id, { signal }), {
        isDone: (j) => isTerminalJobStatus(j.status),
        onUpdate: (j) => {
          if (!ctrl.signal.aborted) setJob(j);
        },
        changed: progressChanged,
        isRetryableError: (e) => (isApiError(e) ? e.retryable : true),
        signal: ctrl.signal,
        initialMs: 700,
        maxMs: 5000,
        delayFirst: true,
      }).then(finish, (e: unknown) => {
        if (ctrl.signal.aborted || e instanceof PollAbortedError) return;
        setError(e);
      });
    },
    [storageKey],
  );

  // Resume a job started before a reload.
  useEffect(() => {
    const id = readStored(storageKey);
    if (!id) return;
    const ctrl = new AbortController();
    api.getJob(id, { signal: ctrl.signal }).then(
      (j) => {
        if (!ctrl.signal.aborted) follow(j);
      },
      () => writeStored(storageKey, null),
    );
    return () => ctrl.abort();
  }, [storageKey, follow]);

  useEffect(() => () => ctrlRef.current?.abort(), []);

  const run = useCallback(
    async (make: () => Promise<Job>) => {
      setStarting(true);
      setError(undefined);
      try {
        follow(await make());
      } catch (e) {
        setError(e);
      } finally {
        setStarting(false);
      }
    },
    [follow],
  );

  const startJob = useCallback(() => run(() => startRef.current()), [run]);
  const retry = useCallback(
    () => (job && job.status === "failed" ? run(() => api.retryJob(job.id)) : run(() => startRef.current())),
    [job, run],
  );

  const active = starting || (job !== null && !isTerminalJobStatus(job.status));
  return { job, error, active, start: startJob, retry };
}
