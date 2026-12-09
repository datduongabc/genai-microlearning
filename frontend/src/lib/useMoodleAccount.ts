import { useCallback, useEffect, useRef, useState } from "react";
import {
  apiErrorMessage,
  getMoodleAccount,
  MOODLE_ACCOUNT_CHANGED_EVENT,
  type MoodleAccount,
  type MoodleAccountStatus,
} from "../api";

export type MoodleAccountState = MoodleAccountStatus | "unknown";

const MOODLE_POLL_INTERVAL_MS = 5000;

export function useMoodleAccount(initialAccount?: MoodleAccount) {
  const [account, setAccount] = useState<MoodleAccount | null>(initialAccount ?? null);
  const [error, setError] = useState<string | null>(initialAccount?.error ?? null);
  const [reloads, setReloads] = useState(0);
  const [settled, setSettled] = useState(0);
  const requestVersion = useRef(0);
  const postVersion = useRef(0);
  const inFlightPosts = useRef(0);
  const mounted = useRef(true);
  const skipNextReload = useRef(false);
  const status: MoodleAccountState = account?.status ?? "unknown";

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    if (initialAccount && reloads === 0) return;
    if (inFlightPosts.current > 0) return;
    let cancelled = false;
    const version = requestVersion.current;
    Promise.resolve(getMoodleAccount())
      .then(
        (result) => {
          if (cancelled || version !== requestVersion.current || !result) return;
          setAccount(result);
          setError(result.error ?? null);
        },
        (err) => {
          if (cancelled || version !== requestVersion.current) return;
          setAccount((previous) => (previous?.status === "pending" ? previous : null));
          setError(apiErrorMessage(err, "Không kiểm tra được tài khoản Moodle."));
        },
      )
      .finally(() => {
        if (!cancelled && version === requestVersion.current) setSettled((n) => n + 1);
      });
    return () => {
      cancelled = true;
    };
  }, [initialAccount, reloads]);

  useEffect(() => {
    if (status !== "pending") return;
    const timer = window.setTimeout(() => setReloads((n) => n + 1), MOODLE_POLL_INTERVAL_MS);
    return () => window.clearTimeout(timer);
  }, [status, settled]);

  useEffect(() => {
    const reload = () => {
      if (skipNextReload.current) {
        skipNextReload.current = false;
        return;
      }
      setReloads((n) => n + 1);
    };
    window.addEventListener(MOODLE_ACCOUNT_CHANGED_EVENT, reload);
    return () => window.removeEventListener(MOODLE_ACCOUNT_CHANGED_EVENT, reload);
  }, []);

  const updateAccount = useCallback(async (action: () => Promise<MoodleAccount>) => {
    const myPost = ++postVersion.current;
    requestVersion.current += 1;
    inFlightPosts.current += 1;
    setError(null);
    try {
      const next = await action();
      if (!mounted.current || myPost !== postVersion.current) return;
      requestVersion.current += 1;
      setAccount(next);
      setError(next.error ?? null);
      skipNextReload.current = true;
      window.dispatchEvent(new Event(MOODLE_ACCOUNT_CHANGED_EVENT));
    } finally {
      inFlightPosts.current -= 1;
      if (mounted.current) setSettled((n) => n + 1);
    }
  }, []);

  return { account, status, error, setError, updateAccount };
}
