"use client";

import { useEffect, useSyncExternalStore } from "react";
import { ApiRequestError, AuthSessionError, getSwarm } from "./api";
import type { SwarmResponse } from "./types";

export interface LiveSwarm {
  swarm: SwarmResponse | null;
  error: string | null;
  refresh: () => void;
}

interface SwarmStoreState {
  swarm: SwarmResponse | null;
  error: string | null;
}

// One store and one poll loop shared by every hook consumer.
let state: SwarmStoreState = { swarm: null, error: null };
const listeners = new Set<() => void>();
let inFlight = false;
let pollTimer: ReturnType<typeof setInterval> | null = null;
let authFailure = false;

function stopPolling(): void {
  if (!pollTimer) return;
  clearInterval(pollTimer);
  pollTimer = null;
}

function startPolling(): void {
  if (pollTimer || authFailure || listeners.size === 0) return;
  pollTimer = setInterval(() => {
    void refreshShared();
  }, 5000);
}

function emit(): void {
  for (const listener of listeners) listener();
}

async function refreshShared(allowAfterAuthFailure = false): Promise<void> {
  if (inFlight || (authFailure && !allowAfterAuthFailure)) return;
  inFlight = true;
  try {
    const data = await getSwarm();
    state = { swarm: data, error: null };
    authFailure = false;
    startPolling();
  } catch (err) {
    state = { ...state, error: err instanceof Error ? err.message : "Failed to reach backend" };
    const isAuthFailure =
      err instanceof AuthSessionError ||
      (err instanceof ApiRequestError && (err.status === 401 || err.status === 403));
    if (isAuthFailure && listeners.size > 0) {
      authFailure = true;
      stopPolling();
    }
  } finally {
    inFlight = false;
    emit();
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (!authFailure) {
    void refreshShared();
    startPolling();
  }

  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      stopPolling();
      authFailure = false;
    }
  };
}

function getSnapshot(): SwarmStoreState {
  return state;
}

function subscribeWhenDisabled(): () => void {
  return () => undefined;
}

export function useLiveSwarm(enabled: boolean): LiveSwarm {
  const snapshot = useSyncExternalStore(
    enabled ? subscribe : subscribeWhenDisabled,
    getSnapshot,
    getSnapshot
  );

  useEffect(() => {
    if (enabled) return;
    state = { swarm: null, error: null };
    emit();
  }, [enabled]);
  return {
    swarm: snapshot.swarm,
    error: snapshot.error,
    refresh: () => {
      if (enabled) void refreshShared(true);
    },
  };
}
