import type {
  AuthMeOut,
  AdminBootstrapOut,
  AdminBootstrapRequest,
  AdminForgotPasswordOut,
  AdminForgotPasswordRequest,
  AIDeleteOut,
  AIModelListOut,
  AIKeyStatusListOut,
  AIValidateOut,
  AISaveKeyRequest,
  AppStateOut,
  SetAppStateRequest,
  ProviderUsageListOut,
  ExecutionMode,
  LogEntry,
  ProjectInitRequest,
  ProjectInitResponse,
  ProjectListOut,
  ProjectStatus,
  ProviderCatalogListOut,
  RunSentinelOut,
  SwarmResponse,
  SentinelSnapshotOut,
  SentinelEventOut,
  SentinelDiscussionEntryOut,
  UserListOut,
  UpdateAccountRequest,
  UpdateAccountOut,
  PreferencesOut,
  UpdatePreferencesRequest,
  SnippetOut,
  SnippetListOut,
  SnippetCreateRequest,
  SnippetUpdateRequest,
  HistoryListOut,
  LogHistoryOut,
  NotificationOut,
  NotificationListOut,
  NotificationCountsOut,
  ProjectTemplateListOut,
  ProjectMetaUpdateRequest,
  BulkProjectRequest,
  BulkProjectResultOut,
  SearchOut,
  AuditListOut,
  MetricsOverviewOut,
  InstallationListOut,
  SyncOut,
  RepositoryOut,
  RepositoryListOut,
  SecretAuditListOut,
  SecretCreateRequest,
  SecretListOut,
  SecretOut,
  SecretRevokeOut,
  BranchListOut,
  TreeListOut,
  FileOut,
  FileWriteRequest,
  CommitOut,
  PullListOut,
  PullOut,
  PullCreateRequest,
  CompareOut,
  ConfigOut,
  ConfigPreviewOut,
  ConfigPreviewRequest,
  ConfigApplyRequest,
  TemplateListOut,
  RepoAuditListOut,
  RepoRoleListOut,
  RepoPermissionRequest,
  DevAgentList,
  DevSession,
  DevSessionList,
  DevSessionCreate,
  DevMessageList,
  DevMessageCreate,
} from "./types";
import { supabase } from "./supabaseClient";

const API_BASE = (process.env.NEXT_PUBLIC_API_URL || "/api").replace(/\/+$/, "");

function apiUrl(path: string): string {
  const base = API_BASE.endsWith("/api") ? API_BASE : `${API_BASE}/api`;
  return `${base}${path}`;
}

// SSE endpoints live under the same /api base as REST calls.
export function streamUrl(path: string): string {
  return apiUrl(path);
}

export class AuthSessionError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "AuthSessionError";
  }
}

const SESSION_REFRESH_WINDOW_SECONDS = 60;

export async function authHeaders(
  options: { forceRefresh?: boolean } = {}
): Promise<Record<string, string>> {
  if (!supabase) {
    throw new AuthSessionError("Supabase authentication is not configured.");
  }
  try {
    const { data, error } = await supabase.auth.getSession();
    if (error) throw error;
    let session = data.session;
    if (!session) {
      throw new AuthSessionError("Sign in to access this resource.");
    }

    const expiresAt = session.expires_at;
    if (
      options.forceRefresh ||
      (typeof expiresAt === "number" &&
        expiresAt <= Math.floor(Date.now() / 1000) + SESSION_REFRESH_WINDOW_SECONDS)
    ) {
      const refreshed = await supabase.auth.refreshSession();
      if (refreshed.error || !refreshed.data.session) {
        throw new AuthSessionError(
          "Your sign-in session could not be refreshed. Retry or sign in again."
        );
      }
      session = refreshed.data.session;
    }

    if (!session.access_token) {
      throw new AuthSessionError("The active sign-in session has no access token. Please sign in again.");
    }
    return { Authorization: `Bearer ${session.access_token}` };
  } catch (error) {
    if (error instanceof AuthSessionError) throw error;
    throw new AuthSessionError("Unable to read the active sign-in session. Please retry.");
  }
}

export class ApiRequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
    this.name = "ApiRequestError";
  }
}

export function isRefreshableAuthFailure(status: number, detail: unknown): boolean {
  // Missing credentials cannot be repaired by refreshing a token. Retry only
  // when the backend explicitly says the supplied token was invalid or expired.
  return status === 401 && detail === "Invalid or expired token";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(apiUrl(path), init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail) && body.detail.length > 0) {
        const first = body.detail[0] as { msg?: string };
        if (first?.msg) detail = first.msg;
      }
    } catch {
      // ignore non-JSON error bodies
    }
    throw new ApiRequestError(detail, res.status);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

async function requestAuthed<T>(path: string, init: RequestInit = {}): Promise<T> {
  const send = async (forceRefresh = false): Promise<T> => {
    const headers = new Headers(init.headers);
    for (const [name, value] of Object.entries(await authHeaders({ forceRefresh }))) {
      headers.set(name, value);
    }
    return request<T>(path, { ...init, headers });
  };

  try {
    return await send();
  } catch (error) {
    // Refresh only when the backend identifies an expired/invalid token. A
    // missing Authorization header gets one stable error rather than another
    // refresh event and a page-level reload loop.
    if (
      error instanceof ApiRequestError &&
      isRefreshableAuthFailure(error.status, error.message)
    ) {
      return send(true);
    }
    throw error;
  }
}

export function getSwarm(): Promise<SwarmResponse> {
  return requestAuthed("/v1/agents/swarm");
}

export function setExecutionMode(mode: ExecutionMode): Promise<{ system_mode: ExecutionMode; status: string }> {
  return requestAuthed("/v1/agents/mode", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  });
}

export function initializeProject(body: ProjectInitRequest): Promise<ProjectInitResponse> {
  return requestAuthed("/v1/projects/", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export interface ProjectFilters {
  status?: string;
  tag?: string;
  search?: string;
  limit?: number;
}

function queryString(values: object): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

export function listProjects(filters: ProjectFilters = {}): Promise<ProjectListOut> {
  return requestAuthed(`/v1/projects/${queryString(filters)}`);
}

export function getProjectStatus(projectId: string): Promise<ProjectStatus> {
  return requestAuthed(`/v1/projects/${encodeURIComponent(projectId)}`);
}

export function getLogsStreamUrl(): string {
  return streamUrl("/v1/logs/stream");
}

export function parseLogEvent(raw: string): LogEntry | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as LogEntry;
  } catch {
    return null;
  }
}

// -- AI Integration ----------------------------------------------------------

export function getAICatalog(): Promise<ProviderCatalogListOut> {
  return requestAuthed("/v1/ai/catalog");
}

export function getAIKeyStatuses(): Promise<AIKeyStatusListOut> {
  return requestAuthed("/v1/ai/keys");
}

export function saveAIKey(payload: AISaveKeyRequest): Promise<AIValidateOut> {
  return requestAuthed("/v1/ai/keys", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function validateAIKey(provider: string): Promise<AIValidateOut> {
  return requestAuthed(`/v1/ai/keys/${encodeURIComponent(provider)}/validate`, {
    method: "POST",
  });
}

export function getAIModels(provider: string): Promise<AIModelListOut> {
  return requestAuthed(`/v1/ai/keys/${encodeURIComponent(provider)}/models`);
}

export function deleteAIKey(provider: string): Promise<AIDeleteOut> {
  return requestAuthed(`/v1/ai/keys/${encodeURIComponent(provider)}`, {
    method: "DELETE",
  });
}

export function getAuthMe(): Promise<AuthMeOut> {
  return requestAuthed("/v1/auth/me");
}

// -- Admin bootstrap (first-run sign-up, no confirmation email) -------------

export function bootstrapAdmin(payload: AdminBootstrapRequest): Promise<AdminBootstrapOut> {
  return request("/v1/auth/bootstrap", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function adminForgotPassword(payload: AdminForgotPasswordRequest): Promise<AdminForgotPasswordOut> {
  return request("/v1/auth/admin/forgot-password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// -- Admin Panel --------------------------------------------------------------

export function getAppState(): Promise<AppStateOut> {
  return requestAuthed("/v1/admin/state");
}

export function setAppState(payload: SetAppStateRequest): Promise<AppStateOut> {
  return requestAuthed("/v1/admin/state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function setToggle(name: string, enabled: boolean): Promise<AppStateOut> {
  return requestAuthed(`/v1/admin/toggles/${encodeURIComponent(name)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
}

export function getProviderUsage(): Promise<ProviderUsageListOut> {
  return requestAuthed("/v1/admin/providers/usage");
}

export function getSentinelEvents(): Promise<SentinelEventOut[]> {
  return requestAuthed("/v1/admin/sentinel/events");
}

export function getSentinelDiscussion(): Promise<SentinelDiscussionEntryOut[]> {
  return requestAuthed("/v1/admin/sentinel/discussion");
}

export function getSentinelSnapshot(): Promise<SentinelSnapshotOut> {
  return requestAuthed("/v1/admin/sentinel/snapshot");
}

export function runSentinel(): Promise<RunSentinelOut> {
  return requestAuthed("/v1/admin/sentinel/run", { method: "POST" });
}

export function getSentinelStreamUrl(): string {
  return streamUrl("/v1/admin/sentinel/stream");
}

export function listUsers(): Promise<UserListOut> {
  return requestAuthed("/v1/admin/users");
}

export function suspendUser(userId: string, durationMinutes: number): Promise<{ user_id: string; suspended: boolean; duration_minutes: number }> {
  return requestAuthed(`/v1/admin/users/${encodeURIComponent(userId)}/suspend`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ duration_minutes: durationMinutes }),
  });
}

export function reactivateUser(userId: string): Promise<{ user_id: string; suspended: boolean }> {
  return requestAuthed(`/v1/admin/users/${encodeURIComponent(userId)}/reactivate`, { method: "POST" });
}

export function updateAdminAccount(payload: UpdateAccountRequest): Promise<UpdateAccountOut> {
  return requestAuthed("/v1/admin/account", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// -- Preferences --------------------------------------------------------------

export function getPreferences(): Promise<PreferencesOut> {
  return requestAuthed("/v1/preferences/");
}

export function updatePreferences(payload: UpdatePreferencesRequest): Promise<PreferencesOut> {
  return requestAuthed("/v1/preferences/", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// -- Terminal power tools -----------------------------------------------------

export function listSnippets(): Promise<SnippetListOut> {
  return requestAuthed("/v1/terminal/snippets");
}

export function createSnippet(payload: SnippetCreateRequest): Promise<SnippetOut> {
  return requestAuthed("/v1/terminal/snippets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateSnippet(id: string, payload: SnippetUpdateRequest): Promise<SnippetOut> {
  return requestAuthed(`/v1/terminal/snippets/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteSnippet(id: string): Promise<void> {
  return requestAuthed(`/v1/terminal/snippets/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function listCommandHistory(limit = 100): Promise<HistoryListOut> {
  return requestAuthed(`/v1/terminal/history${queryString({ limit })}`);
}

export function addCommandHistory(command: string): Promise<{ id: string; saved: boolean }> {
  return requestAuthed("/v1/terminal/history", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ command }),
  });
}

export function clearCommandHistory(): Promise<void> {
  return requestAuthed("/v1/terminal/history", { method: "DELETE" });
}

export function getLogHistory(filters: {
  limit?: number;
  level?: string;
  search?: string;
} = {}): Promise<LogHistoryOut> {
  return requestAuthed(`/v1/terminal/logs${queryString(filters)}`);
}

// -- Notifications ------------------------------------------------------------

export function listNotifications(unreadOnly = false, limit = 100): Promise<NotificationListOut> {
  return requestAuthed(`/v1/notifications/${queryString({ unread_only: unreadOnly, limit })}`);
}

export function getNotificationCounts(): Promise<NotificationCountsOut> {
  return requestAuthed("/v1/notifications/counts");
}

export function markNotificationRead(id: string): Promise<NotificationOut> {
  return requestAuthed(`/v1/notifications/${encodeURIComponent(id)}/read`, { method: "POST" });
}

export function markAllNotificationsRead(): Promise<{ updated: number }> {
  return requestAuthed("/v1/notifications/read-all", { method: "POST" });
}

export function deleteNotification(id: string): Promise<void> {
  return requestAuthed(`/v1/notifications/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function clearNotifications(): Promise<void> {
  return requestAuthed("/v1/notifications/", { method: "DELETE" });
}

// -- Workspace upgrade APIs ---------------------------------------------------

export function searchWorkspace(q: string): Promise<SearchOut> {
  return requestAuthed(`/v1/workspace/search${queryString({ q })}`);
}

export function listProjectTemplates(): Promise<ProjectTemplateListOut> {
  return requestAuthed("/v1/workspace/templates");
}

export function getWorkspaceMetrics(): Promise<MetricsOverviewOut> {
  return requestAuthed("/v1/workspace/metrics");
}

export function getAuditLog(filters: {
  all_users?: boolean;
  limit?: number;
  action?: string;
  since?: string;
} = {}): Promise<AuditListOut> {
  return requestAuthed(`/v1/workspace/audit${queryString(filters)}`);
}

export function updateProjectMeta(id: string, payload: ProjectMetaUpdateRequest): Promise<{ id: string; updated: boolean }> {
  return requestAuthed(`/v1/workspace/projects/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function bulkProjectAction(payload: BulkProjectRequest): Promise<BulkProjectResultOut> {
  return requestAuthed("/v1/workspace/projects/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// -- GitHub + secrets vault ---------------------------------------------------

export function listGithubInstallations(): Promise<InstallationListOut> {
  return requestAuthed("/v1/github/installations");
}

export function syncGithubInstallation(installationId: number): Promise<SyncOut> {
  return requestAuthed(`/v1/github/installations/${installationId}/sync`, {
    method: "POST",
  });
}

export function listRepositories(): Promise<RepositoryListOut> {
  return requestAuthed("/v1/repositories/");
}

export function getRepository(repositoryId: string): Promise<RepositoryOut> {
  return requestAuthed(`/v1/repositories/${encodeURIComponent(repositoryId)}`);
}

export function listSecrets(repositoryId?: string): Promise<SecretListOut> {
  return requestAuthed(`/v1/secrets/${queryString({ repository_id: repositoryId })}`);
}

export function saveSecret(payload: SecretCreateRequest): Promise<SecretOut> {
  return requestAuthed("/v1/secrets/", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function revokeSecret(secretId: string): Promise<SecretRevokeOut> {
  return requestAuthed(`/v1/secrets/${encodeURIComponent(secretId)}`, {
    method: "DELETE",
  });
}

export function getSecretAudit(secretId: string): Promise<SecretAuditListOut> {
  return requestAuthed(`/v1/secrets/${encodeURIComponent(secretId)}/audit`);
}

// -- Repository operations + customization -----------------------------------

function repoPath(repositoryId: string): string {
  return `/v1/repositories/${encodeURIComponent(repositoryId)}`;
}

export function listBranches(repositoryId: string): Promise<BranchListOut> {
  return requestAuthed(`${repoPath(repositoryId)}/branches`);
}

export function createBranch(
  repositoryId: string,
  payload: { name: string; from_ref?: string }
): Promise<{ name: string; sha: string; protected: boolean }> {
  return requestAuthed(`${repoPath(repositoryId)}/branches`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteBranch(repositoryId: string, branch: string): Promise<unknown> {
  return requestAuthed(
    `${repoPath(repositoryId)}/branches/${branch.split("/").map(encodeURIComponent).join("/")}`,
    { method: "DELETE" }
  );
}

export function listFiles(
  repositoryId: string,
  filters: { branch?: string; path?: string } = {}
): Promise<TreeListOut> {
  return requestAuthed(`${repoPath(repositoryId)}/files${queryString(filters)}`);
}

export function getFile(
  repositoryId: string,
  path: string,
  branch?: string
): Promise<FileOut> {
  return requestAuthed(
    `${repoPath(repositoryId)}/file${queryString({ path, branch })}`
  );
}

export function writeFile(repositoryId: string, payload: FileWriteRequest): Promise<CommitOut> {
  return requestAuthed(`${repoPath(repositoryId)}/file`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function listPulls(repositoryId: string, state = "open"): Promise<PullListOut> {
  return requestAuthed(`${repoPath(repositoryId)}/pulls${queryString({ state })}`);
}

export function createPull(repositoryId: string, payload: PullCreateRequest): Promise<PullOut> {
  return requestAuthed(`${repoPath(repositoryId)}/pulls`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updatePull(
  repositoryId: string,
  number: number,
  payload: { title?: string; body?: string; state?: "open" | "closed" }
): Promise<PullOut> {
  return requestAuthed(`${repoPath(repositoryId)}/pulls/${number}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function mergePull(
  repositoryId: string,
  number: number,
  payload: {
    merge_method?: "merge" | "squash" | "rebase";
    commit_title?: string;
    commit_message?: string;
    idempotency_key?: string;
  }
): Promise<{ merged: boolean; sha: string; message: string }> {
  return requestAuthed(`${repoPath(repositoryId)}/pulls/${number}/merge`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function compareRefs(
  repositoryId: string,
  base: string,
  head: string
): Promise<CompareOut> {
  return requestAuthed(`${repoPath(repositoryId)}/compare${queryString({ base, head })}`);
}

export function getRepoConfig(repositoryId: string, branch?: string): Promise<ConfigOut> {
  return requestAuthed(`${repoPath(repositoryId)}/config${queryString({ branch })}`);
}

export function previewRepoConfig(
  repositoryId: string,
  payload: ConfigPreviewRequest
): Promise<ConfigPreviewOut> {
  return requestAuthed(`${repoPath(repositoryId)}/config/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function applyRepoConfig(
  repositoryId: string,
  payload: ConfigApplyRequest
): Promise<CommitOut> {
  return requestAuthed(`${repoPath(repositoryId)}/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function listRepoTemplates(repositoryId: string): Promise<TemplateListOut> {
  return requestAuthed(`${repoPath(repositoryId)}/templates`);
}

export function listRepoAudit(repositoryId: string): Promise<RepoAuditListOut> {
  return requestAuthed(`${repoPath(repositoryId)}/audit`);
}

export function listRepoPermissions(repositoryId: string): Promise<RepoRoleListOut> {
  return requestAuthed(`${repoPath(repositoryId)}/permissions`);
}

export function grantRepoPermission(
  repositoryId: string,
  payload: RepoPermissionRequest
): Promise<unknown> {
  return requestAuthed(`${repoPath(repositoryId)}/permissions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function revokeRepoPermission(repositoryId: string, userId: string): Promise<unknown> {
  return requestAuthed(
    `${repoPath(repositoryId)}/permissions/${encodeURIComponent(userId)}`,
    { method: "DELETE" }
  );
}

// -- In-app development environment ------------------------------------------

const DEV_BASE = "/v1/development";

export function listDevAgents(): Promise<DevAgentList> {
  return requestAuthed(`${DEV_BASE}/agents`);
}

export function listDevSessions(): Promise<DevSessionList> {
  return requestAuthed(`${DEV_BASE}/sessions`);
}

export function createDevSession(payload: DevSessionCreate): Promise<DevSession> {
  return requestAuthed(`${DEV_BASE}/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function setDevAgent(
  sessionId: string,
  payload: { agent: string; join: boolean }
): Promise<DevSession> {
  return requestAuthed(
    `${DEV_BASE}/sessions/${encodeURIComponent(sessionId)}/agents`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function listDevMessages(sessionId: string): Promise<DevMessageList> {
  return requestAuthed(
    `${DEV_BASE}/sessions/${encodeURIComponent(sessionId)}/messages`
  );
}

export function sendDevMessage(
  sessionId: string,
  payload: DevMessageCreate
): Promise<DevMessageList> {
  return requestAuthed(
    `${DEV_BASE}/sessions/${encodeURIComponent(sessionId)}/messages`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function getDevStreamUrl(sessionId: string): string {
  return streamUrl(
    `${DEV_BASE}/sessions/${encodeURIComponent(sessionId)}/stream`
  );
}