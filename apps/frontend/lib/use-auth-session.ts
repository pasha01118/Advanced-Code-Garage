"use client";

import { useEffect, useState } from "react";
import { supabase } from "./supabaseClient";
import type { Session } from "@supabase/supabase-js";

export interface AuthState {
  session: Session | null;
  loading: boolean;
  ready: boolean;
}

export function useAuthSession(): AuthState {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;

    const finish = () => {
      if (mounted) setLoading(false);
    };

    if (!supabase) {
      setTimeout(finish, 0);
      return () => {
        mounted = false;
      };
    }

    let authEventSeen = false;
    const { data: listener } = supabase.auth.onAuthStateChange((event, current) => {
      authEventSeen = true;
      if (!mounted) return;
      setSession((previous) => {
        // The API client reads the current token directly from Supabase. Keep
        // refresh-token events from changing this UI snapshot and retriggering
        // every protected page's data effect for the same signed-in user.
        if (event === "TOKEN_REFRESHED" && previous?.user.id === current?.user.id) {
          return previous;
        }
        if (
          event === "INITIAL_SESSION" &&
          previous?.user.id === current?.user.id &&
          previous?.access_token === current?.access_token
        ) {
          return previous;
        }
        return current;
      });
      setLoading(false);
    });

    supabase.auth
      .getSession()
      .then(({ data }) => {
        if (mounted) {
          // Do not let a late storage read overwrite a newer auth event.
          if (!authEventSeen) setSession(data.session);
          setLoading(false);
        }
      })
      .catch(() => finish());

    return () => {
      mounted = false;
      listener.subscription.unsubscribe();
    };
  }, []);

  return { session, loading, ready: !loading };
}