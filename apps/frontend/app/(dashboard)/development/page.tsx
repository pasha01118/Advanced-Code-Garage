"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Code2,
  Loader2,
  Plus,
  RefreshCw,
  Send,
  Users,
  Workflow,
} from "lucide-react";
import {
  createDevSession,
  getDevStreamUrl,
  listDevAgents,
  listDevMessages,
  listDevSessions,
  listRepositories,
  sendDevMessage,
  setDevAgent,
} from "@/lib/api";
import { subscribeSSE } from "@/lib/stream-sse";
import { useAuthSession } from "@/lib/use-auth-session";
import type {
  DevAgent,
  DevMessage,
  DevSession,
  RepositoryOut,
} from "@/lib/types";

function mergeMessages(current: DevMessage[], incoming: DevMessage[]): DevMessage[] {
  if (incoming.length === 0) return current;
  const byId = new Map(current.map((message) => [message.id, message]));
  let changed = false;
  for (const message of incoming) {
    if (!byId.has(message.id)) changed = true;
    byId.set(message.id, message);
  }
  return changed ? [...byId.values()] : current;
}

function formatTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString();
}

function StatusBadge({ status }: { status: string }) {
  const color =
    status === "done"
      ? "border-emerald-800/60 bg-emerald-950/40 text-emerald-300"
      : status === "discussing"
        ? "border-blue-800/60 bg-blue-950/40 text-blue-300"
        : "border-slate-700 bg-slate-800/60 text-slate-400";
  return (
    <span className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${color}`}>
      {status}
    </span>
  );
}

export default function DevelopmentPage() {
  const { session, loading: authLoading } = useAuthSession();
  const userId = session?.user.id;
  const [agents, setAgents] = useState<DevAgent[]>([]);
  const [sessions, setSessions] = useState<DevSession[]>([]);
  const [repositories, setRepositories] = useState<RepositoryOut[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [messages, setMessages] = useState<DevMessage[]>([]);
  const [title, setTitle] = useState("");
  const [goal, setGoal] = useState("");
  const [repositoryId, setRepositoryId] = useState("");
  const [createParticipants, setCreateParticipants] = useState<string[]>([]);
  const [draft, setDraft] = useState("");
  const [asTask, setAsTask] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [live, setLive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const selected = sessions.find((item) => item.id === selectedId) ?? null;
  const participants = selected?.participants ?? [];

  const selectSession = (id: string) => {
    if (id === selectedId) return;
    setSelectedId(id);
    setMessages([]);
    setNotice(null);
  };

  const refreshSessions = useCallback(async () => {
    const result = await listDevSessions();
    setSessions(result.sessions);
    return result.sessions;
  }, []);

  useEffect(() => {
    if (authLoading || !userId) return;
    let cancelled = false;
    void Promise.allSettled([
      listDevAgents(),
      listDevSessions(),
      listRepositories(),
    ]).then(([agentResult, sessionResult, repoResult]) => {
      if (cancelled) return;
      if (agentResult.status === "fulfilled") {
        setAgents(agentResult.value.agents);
        setCreateParticipants(agentResult.value.agents.map((agent) => agent.name));
      }
      if (sessionResult.status === "fulfilled") {
        const list = sessionResult.value.sessions;
        setSessions(list);
        if (list.length > 0) {
          setSelectedId((current) => current ?? list[0].id);
          setMessages([]);
        }
      }
      if (repoResult.status === "fulfilled") setRepositories(repoResult.value.repositories);
      const failed = [agentResult, sessionResult, repoResult].find(
        (result) => result.status === "rejected"
      );
      if (failed?.status === "rejected") {
        const reason = failed.reason;
        setError(reason instanceof Error ? reason.message : "Failed to load development workspace");
      }
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [authLoading, userId]);

  useEffect(() => {
    if (!selectedId) return;
    let cancelled = false;
    void listDevMessages(selectedId)
      .then((result) => {
        if (!cancelled) {
          setMessages(result.messages);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load messages");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedId]);

  useEffect(() => {
    if (!selectedId) return;
    const unsubscribe = subscribeSSE(getDevStreamUrl(selectedId), {
      onOpen: () => setLive(true),
      onDisconnect: () => setLive(false),
      onMessage: (data) => {
        try {
          const message = JSON.parse(data) as DevMessage;
          if (message?.id && message?.session_id === selectedId) {
            setMessages((current) => mergeMessages(current, [message]));
          }
        } catch {
          // Ignore malformed frames; REST responses still carry the messages.
        }
      },
    });
    return unsubscribe;
  }, [selectedId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [messages]);

  const createSession = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!title.trim() || !goal.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createDevSession({
        title: title.trim(),
        goal: goal.trim(),
        repository_id: repositoryId || null,
        participants: createParticipants,
      });
      setSessions((current) => [created, ...current]);
      setSelectedId(created.id);
      setMessages([]);
      setTitle("");
      setGoal("");
      setRepositoryId("");
      setNotice("Development session created. Agents are ready to discuss.");
      await refreshSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create session");
    } finally {
      setBusy(false);
    }
  };

  const toggleAgent = async (name: string, joined: boolean) => {
    if (!selectedId) return;
    setBusy(true);
    setNotice(null);
    try {
      const updated = await setDevAgent(selectedId, { agent: name, join: !joined });
      setSessions((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      await listDevMessages(selectedId).then((result) => setMessages(result.messages));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update agents");
    } finally {
      setBusy(false);
    }
  };

  const sendCurrentMessage = async () => {
    if (!selectedId || !draft.trim()) return;
    const payload = { message: draft.trim(), kind: asTask ? "task" as const : "chat" as const };
    setBusy(true);
    setError(null);
    setDraft("");
    try {
      const result = await sendDevMessage(selectedId, payload);
      setMessages((current) => mergeMessages(current, result.messages));
      await refreshSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send message");
    } finally {
      setBusy(false);
    }
  };

  const toggleCreateAgent = (name: string) => {
    setCreateParticipants((current) =>
      current.includes(name) ? current.filter((item) => item !== name) : [...current, name]
    );
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2">
            <Code2 className="w-6 h-6 text-blue-400" /> Development Environment
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Open a session, invite agents, and discuss tasks until the team reports completion.
          </p>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-slate-500">
          <span className={`h-2 w-2 rounded-full ${live ? "bg-emerald-400" : "bg-slate-600"}`} />
          {live ? "Live discussion" : "Stream offline"}
          <button
            type="button"
            onClick={() => void refreshSessions()}
            className="ml-2 rounded-lg border border-slate-800 p-1.5 text-slate-400 hover:text-slate-200"
            aria-label="Refresh sessions"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-red-800/40 bg-red-950/40 px-4 py-3 text-sm text-red-300">
          <AlertTriangle className="h-4 w-4 shrink-0" /> {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-800/40 bg-emerald-950/30 px-4 py-2.5 text-sm text-emerald-300">
          {notice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[320px_minmax(0,1fr)]">
        <div className="space-y-4">
          <section className="rounded-xl border border-slate-800 bg-slate-900 p-5">
            <h2 className="mb-4 flex items-center gap-2 text-sm font-semibold text-slate-200">
              <Plus className="h-4 w-4 text-blue-400" /> New session
            </h2>
            <form onSubmit={createSession} className="space-y-3">
              <input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="Session title"
                aria-label="Session title"
                required
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-600 outline-none focus:border-blue-600"
              />
              <textarea
                value={goal}
                onChange={(event) => setGoal(event.target.value)}
                placeholder="What should the team build?"
                aria-label="Session goal"
                required
                rows={3}
                className="w-full resize-none rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-600 outline-none focus:border-blue-600"
              />
              <select
                value={repositoryId}
                onChange={(event) => setRepositoryId(event.target.value)}
                aria-label="Repository"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-300 outline-none focus:border-blue-600"
              >
                <option value="">No linked repository</option>
                {repositories.map((repository) => (
                  <option key={repository.id} value={repository.id}>
                    {repository.full_name}
                  </option>
                ))}
              </select>
              {agents.length > 0 && (
                <div>
                  <p className="mb-1.5 flex items-center gap-1.5 text-[11px] text-slate-500">
                    <Users className="h-3 w-3" /> Join at creation
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {agents.map((agent) => {
                      const active = createParticipants.includes(agent.name);
                      return (
                        <button
                          key={agent.name}
                          type="button"
                          onClick={() => toggleCreateAgent(agent.name)}
                          className={`rounded-full border px-2.5 py-1 text-[11px] transition ${
                            active
                              ? "border-blue-600/60 bg-blue-950/40 text-blue-300"
                              : "border-slate-700 bg-slate-950 text-slate-500 hover:text-slate-300"
                          }`}
                        >
                          {agent.name}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
              <button
                type="submit"
                disabled={busy || !title.trim() || !goal.trim()}
                className="flex w-full items-center justify-center gap-2 rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:bg-slate-700"
              >
                <Plus className="h-4 w-4" /> Start session
              </button>
            </form>
          </section>

          <section className="rounded-xl border border-slate-800 bg-slate-900 p-3">
            <h2 className="mb-2 flex items-center gap-2 px-1 text-sm font-semibold text-slate-200">
              <Workflow className="h-4 w-4 text-purple-400" /> Sessions
              {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-500" />}
            </h2>
            {sessions.length === 0 ? (
              <p className="px-1 py-6 text-center text-xs text-slate-500">
                {loading ? "Loading sessions…" : "No sessions yet. Start one above."}
              </p>
            ) : (
              <div className="space-y-1.5">
                {sessions.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => selectSession(item.id)}
                    className={`w-full rounded-lg border px-3 py-2.5 text-left transition ${
                      item.id === selectedId
                        ? "border-blue-700/60 bg-blue-950/30"
                        : "border-transparent bg-slate-950/40 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium text-slate-200">{item.title}</span>
                      <StatusBadge status={item.status} />
                    </div>
                    <p className="mt-1 line-clamp-2 text-[11px] text-slate-500">{item.goal}</p>
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>

        <section className="flex min-h-[600px] flex-col rounded-xl border border-slate-800 bg-slate-900">
          {!selected ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center">
              <Bot className="h-10 w-10 text-slate-600" />
              <p className="text-sm text-slate-400">Select or create a session to begin.</p>
            </div>
          ) : (
            <>
              <header className="border-b border-slate-800 p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h2 className="truncate text-lg font-semibold text-slate-100">{selected.title}</h2>
                    <p className="mt-1 text-sm text-slate-500">{selected.goal}</p>
                  </div>
                  <StatusBadge status={selected.status} />
                </div>
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <span className="mr-1 flex items-center gap-1.5 text-[11px] text-slate-500">
                    <Users className="h-3.5 w-3.5" /> Agents
                  </span>
                  {agents.map((agent) => {
                    const joined = participants.includes(agent.name);
                    return (
                      <button
                        key={agent.name}
                        type="button"
                        disabled={busy}
                        onClick={() => void toggleAgent(agent.name, joined)}
                        title={agent.role}
                        className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] transition disabled:opacity-50 ${
                          joined
                            ? "border-emerald-800/60 bg-emerald-950/30 text-emerald-300"
                            : "border-slate-700 bg-slate-950 text-slate-500 hover:text-slate-300"
                        }`}
                      >
                        {joined ? <CheckCircle2 className="h-3 w-3" /> : <Bot className="h-3 w-3" />}
                        {agent.name}
                      </button>
                    );
                  })}
                  {agents.length === 0 && <span className="text-[11px] text-slate-600">Loading agents…</span>}
                </div>
              </header>

              <div className="flex-1 space-y-3 overflow-y-auto p-5">
                {messages.length === 0 && (
                  <p className="py-10 text-center text-sm text-slate-600">
                    No messages yet. Ask the agents to discuss the goal.
                  </p>
                )}
                {messages.map((message) => {
                  const mine = message.role === "user";
                  const system = message.role === "system";
                  return (
                    <div
                      key={message.id}
                      className={`flex ${mine ? "justify-end" : "justify-start"}`}
                    >
                      <div
                        className={`max-w-[85%] rounded-xl border px-3.5 py-2.5 ${
                          mine
                            ? "border-blue-700/50 bg-blue-950/40"
                            : system
                              ? "border-slate-800 bg-slate-950/60"
                              : "border-purple-900/40 bg-purple-950/20"
                        }`}
                      >
                        <div className="mb-1 flex items-center gap-2 text-[10px] uppercase tracking-wide text-slate-500">
                          <span>{message.author}</span>
                          {message.kind === "task" && (
                            <span className="rounded bg-amber-900/40 px-1.5 py-0.5 text-amber-300">task</span>
                          )}
                          <span>{formatTime(message.created_at)}</span>
                        </div>
                        <p className="whitespace-pre-wrap text-sm text-slate-200">{message.message}</p>
                      </div>
                    </div>
                  );
                })}
                <div ref={bottomRef} />
              </div>

              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void sendCurrentMessage();
                }}
                className="border-t border-slate-800 p-4"
              >
                <div className="mb-2 flex items-center gap-3">
                  <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400">
                    <input
                      type="checkbox"
                      checked={asTask}
                      onChange={(event) => setAsTask(event.target.checked)}
                      className="h-3.5 w-3.5 accent-blue-600"
                    />
                    Treat as task
                  </label>
                  <span className="text-[11px] text-slate-600">
                    Tasks produce a plan, implementation hand-off, and review.
                  </span>
                </div>
                <div className="flex items-end gap-2">
                  <textarea
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && !event.shiftKey) {
                        event.preventDefault();
                        void sendCurrentMessage();
                      }
                    }}
                    placeholder={asTask ? "TASK: describe the work…" : "Message the agents…"}
                    aria-label="Message"
                    rows={2}
                    className="max-h-40 min-h-[44px] flex-1 resize-y rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder-slate-600 outline-none focus:border-blue-600"
                  />
                  <button
                    type="submit"
                    disabled={busy || !draft.trim()}
                    className="flex h-11 items-center gap-2 rounded-lg bg-blue-600 px-4 text-sm font-medium text-white transition hover:bg-blue-500 disabled:cursor-not-allowed disabled:bg-slate-700"
                  >
                    <Send className="h-4 w-4" /> Send
                  </button>
                </div>
              </form>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
