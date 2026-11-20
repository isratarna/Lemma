"use client";

import { useCallback, useEffect, useRef, useState } from "react";

interface State<T> {
  key: string | null;
  data: T | undefined;
  error: unknown;
}

/**
 * Minimal client-side fetch hook: loads `fetcher` whenever `key` changes,
 * aborts stale requests, and exposes `reload` and `mutate`.
 * Pass `key = null` to skip loading.
 */
export function useResource<T>(
  key: string | null,
  fetcher: (signal: AbortSignal) => Promise<T>,
) {
  const [version, setVersion] = useState(0);
  const fullKey = key === null ? null : `${key}#${version}`;
  const [state, setState] = useState<State<T>>({ key: null, data: undefined, error: undefined });

  const fetcherRef = useRef(fetcher);
  useEffect(() => {
    fetcherRef.current = fetcher;
  });

  useEffect(() => {
    if (fullKey === null) return;
    const ctrl = new AbortController();
    fetcherRef.current(ctrl.signal).then(
      (data) => {
        if (!ctrl.signal.aborted) setState({ key: fullKey, data, error: undefined });
      },
      (error: unknown) => {
        if (!ctrl.signal.aborted) setState((s) => ({ key: fullKey, data: s.data, error }));
      },
    );
    return () => ctrl.abort();
  }, [fullKey]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const mutate = useCallback(
    (update: (prev: T | undefined) => T | undefined) =>
      setState((s) => ({ ...s, data: update(s.data) })),
    [],
  );

  const settled = state.key === fullKey;
  return {
    data: state.data,
    error: settled ? state.error : undefined,
    loading: fullKey !== null && !settled,
    reload,
    mutate,
  };
}
