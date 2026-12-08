"use client";

import { useCallback, useEffect, useState } from "react";
import { getAuthMe } from "./api";

export interface AdminStatus {
  /** null means the backend has not confirmed the caller's role yet. */
  isAdmin: boolean | null;
  loading: boolean;
  error: string | null;
  retry: () => void;
}

interface Verification {
  userId?: string;
  sessionVersion?: number;
  attempt: number;
  isAdmin: boolean | null;
  error: string | null;
}

/**
 * Effective admin status as decided by the backend (app_metadata.role or the
 * ADMIN_USER_IDS allowlist). A transport/auth-provider failure stays unknown;
 * it must not be presented as a confirmed non-admin denial.
 */
export function useAdminStatus(
  enabled: boolean,
  userId?: string,
  sessionVersion?: number
): AdminStatus {
  const [verification, setVerification] = useState<Verification | null>(null);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt((current) => current + 1), []);

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    getAuthMe()
      .then((me) => {
        if (alive) {
          setVerification({ userId, sessionVersion, attempt, isAdmin: me.is_admin, error: null });
        }
      })
      .catch((err: unknown) => {
        if (alive) {
          setVerification({
            userId,
            sessionVersion,
            attempt,
            isAdmin: null,
            error: err instanceof Error ? err.message : "Unable to verify admin access.",
          });
        }
      });

    return () => {
      alive = false;
    };
  }, [enabled, userId, sessionVersion, attempt]);

  const matchesCurrentRequest = Boolean(
    enabled &&
      verification &&
      verification.userId === userId &&
      verification.sessionVersion === sessionVersion &&
      verification.attempt === attempt
  );
  const isAdmin = matchesCurrentRequest ? verification?.isAdmin ?? null : null;
  const error = matchesCurrentRequest ? verification?.error ?? null : null;

  return {
    isAdmin,
    loading: enabled && !matchesCurrentRequest,
    error,
    retry,
  };
}

/** Boolean convenience for navigation and admin-only UI controls. */
export function useIsAdmin(
  enabled: boolean,
  userId?: string,
  sessionVersion?: number
): boolean {
  return useAdminStatus(enabled, userId, sessionVersion).isAdmin === true;
}
