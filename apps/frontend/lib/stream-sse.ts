"use client";

import { AuthSessionError, authHeaders, isRefreshableAuthFailure } from "./api";
import { supabase } from "./supabaseClient";

export interface SSEHandlers {
  onMessage: (data: string) => void;
  onOpen?: () => void;
  onDisconnect?: () => void;
}

const INITIAL_RETRY_MS = 500;
const MAX_RETRY_MS = 15000;

function dispatchFrame(frame: string, onMessage: (data: string) => void): void {
  const dataLines: string[] = [];
  for (const line of frame.split("\n")) {
    // Comments (including ": keepalive") carry no payload.
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).replace(/^ /, ""));
    }
  }
  if (dataLines.length > 0) onMessage(dataLines.join("\n"));
}

async function canRefreshUnauthorizedResponse(response: Response): Promise<boolean> {
  if (response.status !== 401) return false;
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    return isRefreshableAuthFailure(response.status, body.detail);
  } catch {
    return false;
  }
}

/**
 * Subscribe to an authenticated text/event-stream endpoint.
 *
 * EventSource cannot send an Authorization header, so this uses fetch and the
 * current Supabase access token. Returns an unsubscribe function that aborts
 * the in-flight request and stops reconnects.
 */
export function subscribeSSE(url: string, handlers: SSEHandlers): () => void {
  let stopped = false;
  let authBlocked = false;
  let disconnected = false;
  let retryMs = INITIAL_RETRY_MS;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;
  let controller: AbortController | undefined;

  const markDisconnected = () => {
    if (disconnected) return;
    disconnected = true;
    handlers.onDisconnect?.();
  };

  const scheduleReconnect = () => {
    if (stopped || retryTimer) return;
    markDisconnected();
    retryTimer = setTimeout(() => {
      retryTimer = undefined;
      void connect();
    }, retryMs);
    retryMs = Math.min(retryMs * 2, MAX_RETRY_MS);
  };

  const connect = async () => {
    if (stopped || authBlocked) return;
    const current = new AbortController();
    controller = current;

    try {
      const fetchWithSession = async (forceRefresh = false) => {
        const headers = await authHeaders({ forceRefresh });
        if (stopped || current.signal.aborted) return null;
        return fetch(url, {
          headers: {
            ...headers,
            Accept: "text/event-stream",
          },
          signal: current.signal,
          credentials: "same-origin",
          cache: "no-store",
        });
      };
      let res = await fetchWithSession();
      if (!res) return;
      if (await canRefreshUnauthorizedResponse(res)) {
        res = await fetchWithSession(true);
        if (!res) return;
      }
      if (res.status === 401 || res.status === 403) {
        // Pause rather than repeatedly hitting an endpoint with rejected auth.
        // A later sign-in/token refresh event will safely start a fresh stream.
        authBlocked = true;
        await res.body?.cancel().catch(() => undefined);
        markDisconnected();
        return;
      }
      if (!res.ok || !res.body) throw new Error(`SSE failed: ${res.status}`);

      disconnected = false;
      retryMs = INITIAL_RETRY_MS;
      handlers.onOpen?.();

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (!stopped && !current.signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");

        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          dispatchFrame(frame, handlers.onMessage);
          boundary = buffer.indexOf("\n\n");
        }
      }
    } catch (error) {
      // A missing/unreadable session is not a transient stream outage; avoid
      // reconnecting forever without an Authorization header.
      if (error instanceof AuthSessionError) {
        authBlocked = true;
        markDisconnected();
        return;
      }
      // Aborts are expected on unsubscribe; everything else retries.
    }
    if (!stopped && !authBlocked) scheduleReconnect();
  };

  const authListener = supabase?.auth.onAuthStateChange((event, currentSession) => {
    if (stopped) return;
    if (event === "SIGNED_OUT") {
      authBlocked = true;
      if (retryTimer) {
        clearTimeout(retryTimer);
        retryTimer = undefined;
      }
      controller?.abort();
      markDisconnected();
      return;
    }

    if (
      authBlocked &&
      currentSession &&
      (event === "INITIAL_SESSION" ||
        event === "SIGNED_IN" ||
        event === "TOKEN_REFRESHED" ||
        event === "USER_UPDATED")
    ) {
      authBlocked = false;
      retryMs = INITIAL_RETRY_MS;
      // Supabase invokes listeners while holding an auth lock. Defer getSession
      // until the callback has returned before reconnecting the fetch stream.
      setTimeout(() => void connect(), 0);
    }
  });

  void connect();

  return () => {
    stopped = true;
    if (retryTimer) clearTimeout(retryTimer);
    authListener?.data.subscription.unsubscribe();
    controller?.abort();
    markDisconnected();
  };
}
