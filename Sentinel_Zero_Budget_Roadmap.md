# Sentinel + Product Evolution Roadmap (Zero Additional Budget)

## Current implementation status (2026-12-08)

This is a code-versus-roadmap snapshot, not a claim that the full 120-item backlog is complete.

| Area | Done | Remaining |
|---|---|---|
| Authentication | Backend verifies ES256/RS256 JWTs, issuer, audience, expiry, issued-at, subject and key ID; frontend REST/SSE requests use the active Bearer token, refresh near expiry and retry once after a 401; swarm polling is explicitly session-gated. Admin verification distinguishes pending/error from confirmed non-admin. | Complete a generated route-to-role matrix, test all JWT claim/key-rotation cases, and add step-up/MFA and bounded revocation controls. |
| API reliability | Safe JSON handlers cover PostgREST, Supabase configuration, upstream transport/status and unexpected errors. Optional swarm, terminal, metrics, Sentinel and audit reads return explicit degraded defaults; repository and secret audit fallbacks run only after authorization. Production CORS now uses exact HTTPS origins only; preview origins must be added individually. | Add route-wide outage/failure-injection coverage, readiness/liveness separation, and bounded circuit/retry policies. Unexpected programming errors still return a sanitized 500 rather than being falsely reported as successful data. |
| Authorization | Project/session/secret/terminal data is owner-scoped; repository catalog/detail/operations enforce explicit read/write grants or admin status; admin and feature gates fail closed. | Finish the cross-tenant matrix across every resource and verify each operational toggle at the service/action boundary. There is no dedicated deployments router today; `deployments` is only a stored toggle. |
| External providers | AI validation/model discovery, GitHub App calls and Supabase Auth admin responses handle transport/status and malformed payloads without leaking raw upstream details. Google BYOK keys are sent in `x-goog-api-key` headers, not URLs. | Add exhaustive provider contract/failure tests, shared budgets/circuit breakers, and deployment-action enforcement before adding deployment endpoints. |
| Validation | 151 backend tests pass; frontend ESLint, TypeScript, and production build pass; live OpenAPI matches the checked-in contract and generated TypeScript is synchronized. The layout now uses a system font stack, avoiding a network-dependent Google Fonts build step. | There is no frontend unit/browser-test script yet. Add focused auth/session integration coverage. |

**Status: planning artifact only.** The 120 items below are proposed work; this document does not claim they are implemented. The backlog is based on the current repository on 2026-12-08. It is deliberately sequenced and testable rather than a promise to ship 120 features in one release.

## Goal

Strengthen the existing Advanced Code Garage (ACG) features with a dependable, security-first Sentinel control plane, bounded agentic workflows, and measurable performance improvements—without adding a required paid service or allowing an AI model to make privileged changes on its own.

“Fully autonomous” here means **autonomous within an explicit, auditable policy**. It does not mean unrestricted shell access, self-modifying production code, silent credential changes, or automatic deployment. Sentinel must fail closed when its policy, identity, evidence, or dependency state is uncertain.

## What already exists (baseline, not part of the 120)

| Current capability | What the repository already provides | Current boundary / gap this plan addresses |
|---|---|---|
| App and API | Next.js/React frontend, FastAPI backend, typed OpenAPI contract, Supabase persistence and RLS migrations. | No measured performance baseline or full route-by-route authorization proof is committed. |
| Identity and admin | Supabase JWT verification (ES256/RS256), authenticated routes, admin allowlist/role checks, bootstrap/reset gates, user suspend/reactivate. | Add explicit permission coverage, step-up controls for sensitive actions, and cross-instance abuse limits. |
| AI and secrets | Provider catalog, BYOK key management, encrypted storage, model routing and fallbacks. | Model output remains untrusted; never spend a user’s provider quota unless that user has opted in to the relevant action. |
| Projects, agents and repositories | Project pipeline, execution modes, development sessions, GitHub integration, repository/file/branch/PR operations. | Stored `git_ops`/`deployments` toggles need complete enforcement before autonomous write actions are enabled. No production sandbox runner is currently wired. |
| User tools | Notifications, preferences, workspace search/metrics/audit, repository secrets, terminal snippets/history/logs. | The terminal history/snippets are not a secure arbitrary-code execution sandbox. Add redaction, pagination, ownership tests, and safer action flows. |
| Sentinel | `SentinelService` scans provider-key status and recent agent error logs, stores findings/discussion, streams telemetry, and can flush a stale model cache scoped to an owner/provider. A persistent backend runs a lifespan loop; Vercel has a scheduled cron route. | It is not currently a vulnerability scanner, host intrusion detector, general-purpose self-healing agent, or sandbox. The Vercel cron cadence is deployment-configured and is not equivalent to the persistent process loop. AST fixes and CI-triggered remediation are not wired. |
| CI and operations | Backend tests, OpenAPI/TypeScript contract checks, frontend lint/typecheck/build, CodeQL workflow, Vercel/Render configuration. | Add stronger supply-chain, migration, performance, privacy, and failure-mode gates. |

**Ground rule:** verify this baseline against code and deployment configuration before each release. A green test suite is not a penetration test, and app-level Sentinel is not a replacement for a host security product, WAF, or managed database backup.

## Zero-budget operating rules

1. **No new required paid service.** Prefer the existing repository, FastAPI, PostgreSQL/Supabase, GitHub Actions/CodeQL already configured, and local open-source tools. Use only currently available quotas; free tiers, quotas, and terms can change. A quota limit must degrade safely, not trigger a paid upgrade.
2. **No surprise model spend.** Deterministic checks are the default. Any model-based triage uses a user-configured BYOK provider only after explicit opt-in, with redacted/minimal context, strict request limits, and a visible usage record. No provider key means no model call.
3. **No secret egress.** Never send credentials, raw authorization headers, private key material, or unredacted logs to a model, issue, CI artifact, notification, or telemetry event.
4. **No arbitrary production execution.** Sentinel actions are typed, allow-listed, scoped, rate-limited, auditable and reversible. Repository code runs only in an explicitly enabled isolated local/self-hosted runner after the sandbox gate; never inside the production API process.
5. **Human approval stays mandatory** for deleting data, changing credentials/roles, changing repository permissions, editing source code, merging, deploying, changing infrastructure, or spending money. A model may propose these actions; it cannot approve them.
6. **Use feature flags and additive migrations.** New behavior starts off or in observe-only mode. Do not weaken existing RLS/auth checks to make a feature work. Keep the app usable if a new scanner, model, or worker is unavailable.

## Sentinel operating model

Use a deterministic pipeline:

`collect -> normalize/redact -> detect -> attach evidence -> deduplicate/risk-score -> policy decision -> dry run or approval -> allow-listed action -> independent verification -> audit -> notify`

The language model, if opted in, may summarize evidence or draft a remediation proposal. It is not the policy engine and cannot call tools directly. Treat repository files, issues, logs, webhook payloads, and model responses as **untrusted data**, including text that looks like instructions.

Recommended autonomy levels:

- **Observe:** collect and report; no writes.
- **Recommend:** create a proposed action with evidence; no execution.
- **Guarded auto:** execute only explicitly allow-listed, low-risk, reversible actions for the correct tenant; verify and record the result.
- **Manual:** no autonomous action, even if a model recommends one.

Default new controls to Observe. The existing owner/provider-scoped model-cache flush can remain an early Guarded-auto action only after it passes the policy, idempotency, audit, and regression tests below.

## Delivery sequence and release gates

The ID groups below are backlog identifiers, **not a time estimate**. Implement in this order; a later phase must not bypass an earlier gate.

| Phase | Main work | Exit gate |
|---|---|---|
| 0 — Baseline and policy | F001–F010, F071, F091–F095. Capture route/toggle inventory, existing test output, local benchmark baseline and deployment-specific Sentinel cadence. | Unknown actions deny; kill switches work; policy configuration validates; no unapproved write is possible. |
| 1 — Security foundation | F011–F040, F111–F118. Close authorization, secret-handling, API-boundary and CI gaps before enabling more automation. | Cross-tenant negative tests pass; secret canaries do not appear in logs/SSE/notifications; protected mutations fail closed when their toggle is off. |
| 2 — Detection and evidence | F041–F050, F051–F053, F091–F100. Add local/CI detections, stable finding identities and evidence lineage. | Same input produces the same finding; duplicate runs do not create duplicate incidents; all evidence is scoped and redacted. |
| 3 — Bounded agentic response | F054–F070. Add playbooks, approval queue, typed tool broker, durable work, replay and isolated validation. | Unknown/high-risk tools never execute; duplicate jobs are safe; every action has a precondition, audit record and verification/rollback path. |
| 4 — Performance and resilience | F071–F090. Profile before optimizing; remove blocking work and unbounded queries; harden scheduling/recovery. | Reproducible benchmark shows no material regression versus baseline; outage/restart tests do not lose or duplicate privileged work. |
| 5 — Operator experience and release | F101–F120. Surface evidence, approvals, cost/usage limits, accessibility and release provenance. | Admins can understand/deny/undo actions; user-facing features remain accessible; CI, migration, security and recovery gates are green. |

### Cross-cutting release criteria

- All mutating operations have an authenticated actor, tenant scope, policy decision, idempotency behavior and audit result.
- `swarm`, `ai_routing`, `telemetry`, `sentinel`, `signups`, `git_ops`, and `deployments` are tested at the route **and service/action** boundary. Stored toggles alone do not count as enforcement.
- A synthetic secret canary is absent from structured logs, errors, SSE, discussion, notifications, exports, and model prompts.
- Tests prove that user A cannot read or mutate user B’s projects, keys, repository data, secrets, events, or sessions.
- The same Sentinel job invoked twice, after a process restart, or by concurrent workers cannot repeat a non-idempotent action.
- Performance is reported as a measured before/after comparison on a reproducible local fixture. Do not publish unmeasured speed claims or make performance less safe by removing validation.
- New features do not require a new paid account. Provider calls and external network checks are opt-in, bounded, and documented.

# 120-feature implementation backlog

Each row describes a **new planned feature** and a proof that it is done. A feature is complete only after its tests, migrations (if any), API contract, documentation, and UI are updated as applicable. Keep changes small and independently releasable.

## A. Sentinel policy and autonomy controls (F001–F010)

| ID | Planned feature | Definition of done |
|---|---|---|
| F001 | Versioned Sentinel policy registry with strict schema validation. | Invalid/unknown policy fields fail closed; fixtures cover defaults, upgrades and malformed configuration. |
| F002 | Enforce every operational toggle, including `git_ops` and `deployments`, at both routes and service/action execution. | Tests prove each disabled toggle blocks every corresponding read/write side effect, including background jobs. |
| F003 | Per-action autonomy profiles: Observe, Recommend, Guarded-auto and Manual. | Mode is persisted per owner/project, defaults to Observe for new actions, and is checked immediately before execution. |
| F004 | Risk and confidence classification with explicit evidence requirements. | Each finding records rule, severity, confidence, scope and evidence references; missing evidence cannot reach auto-action. |
| F005 | Typed action broker with a small allow-list; no arbitrary command, Python, SQL or model-generated tool name. | Unknown action names/arguments are rejected; tests verify commands cannot be smuggled through free-text fields. |
| F006 | Dry-run planning for every remediation, showing exact scope and expected side effects. | Dry-run creates a proposal only and leaves repositories, credentials, database rows and provider state unchanged. |
| F007 | Approval queue with approver identity, reason, expiry and single-use approval token. | Expired/replayed approvals fail; approval is bound to one action digest and one target. |
| F008 | Global Sentinel stop plus per-tool kill switches, checked again at action time. | A switch-off interrupts queued work before the next side effect and produces an auditable cancellation result. |
| F009 | Maintenance windows and expiring scoped suppressions. | Suppression requires reason/scope/expiry; critical security findings remain visible and expired suppressions reactivate. |
| F010 | Append-only action ledger for actor, policy version, evidence digest, action, result and verifier. | Tests reject update/delete through normal application paths; fields are redacted and tenant-scoped. |

## B. Identity, authorization and abuse controls (F011–F020)

| ID | Planned feature | Definition of done |
|---|---|---|
| F011 | Generated route-to-role permission matrix covering public, authenticated, owner and admin access. | CI compares the matrix with registered routes and fails when a route lacks an explicit access classification. |
| F012 | Derive owner identity only from verified JWT claims, never caller-supplied owner IDs. | Negative tests submit a different owner ID across every create/update endpoint and verify rejection or safe overwrite. |
| F013 | Repository-level ownership checks and database constraints for all tenant-owned rows. | Owner filters are mandatory in repository methods; migration/RLS tests prove isolation for two users and anon. |
| F014 | Strict JWT claim validation policy for issuer, audience, expiry, not-before, algorithm and key ID. | Positive/negative token fixtures cover every claim and reject algorithm confusion, stale and malformed tokens. |
| F015 | Targeted session-revocation/role-refresh checks for long-lived streams and sensitive mutations. | Revoked/suspended users lose access within the configured bound; ordinary requests do not cause unbounded identity lookups. |
| F016 | Step-up authentication requirement for high-risk admin actions where the identity provider supports it. | High-risk actions deny when the required recent MFA assurance is absent; local tests cover both allowed and denied claims. |
| F017 | Explicit least-privilege roles for owner, project maintainer and admin, with permission inheritance documented. | A role matrix test proves each role can perform only its defined project, repository and admin actions. |
| F018 | Cross-instance rate limits for auth, model, webhook, export and write endpoints using existing PostgreSQL. | Limits hold across two simulated workers; exhausted limits return bounded responses without blocking unrelated users. |
| F019 | Timestamped/replay-resistant GitHub webhook handling with event/action idempotency. | Invalid signatures, stale timestamps and duplicate delivery IDs are rejected or safely deduplicated in tests. |
| F020 | Automated cross-tenant authorization test matrix for projects, AI keys, repositories, secrets, sessions and Sentinel data. | CI runs user-A/user-B/anon/admin cases and fails on any unintended read or mutation. |

## C. Secrets, privacy and data lifecycle (F021–F030)

| ID | Planned feature | Definition of done |
|---|---|---|
| F021 | Versioned envelope-encryption rotation for stored provider/repository secrets with a dry-run mode. | A test rotates a fixture key, decrypts old and new versions, and proves rollback without logging plaintext. |
| F022 | Central redaction at every log, exception, event, SSE and notification boundary. | Canary tests cover bearer tokens, provider keys, PEM blocks, cookies and database URLs in normal and error paths. |
| F023 | Local secret detection for code diffs, agent output and log messages before persistence or external calls. | Known canaries are blocked/redacted; false-positive handling never reveals the suspected value. |
| F024 | Secret-write responses return metadata only and never echo plaintext after validation. | API contract and tests confirm plaintext is absent from response bodies, logs, traces and notifications. |
| F025 | Secret inventory with owner, provider/repository scope, creation/last-validation age and revocation state. | Admin/user views show metadata only; stale-key alerts do not include secret material. |
| F026 | Configurable retention and purge rules for Sentinel discussions, logs, notifications and terminal history. | Expiry jobs are idempotent, documented, owner-scoped and tested against boundary timestamps. |
| F027 | Owner data export and deletion flow with explicit preview and dependency/cascade report. | A disposable test account can export its data and delete it without affecting another owner or audit integrity. |
| F028 | Automated RLS policy inventory and negative tests for every new table/migration. | Migration CI checks RLS enabled, expected policies present and anon/user-B access denied. |
| F029 | Tamper-evident audit chain using ordered event digests and a local verifier. | Reordering/editing a fixture is detected; documentation states this does not protect against a database owner rewriting all history. |
| F030 | Encrypted, offline backup/restore runbook for database metadata and required key material. | A restore drill verifies integrity without committing backups/secrets or requiring a paid external storage service. |

## D. API and application boundary hardening (F031–F040)

| ID | Planned feature | Definition of done |
|---|---|---|
| F031 | Request-body, upload, header and string-length limits on all public/authenticated APIs. | Oversized and malformed requests fail with bounded 4xx responses before expensive parsing or persistence. |
| F032 | Stable bounded pagination and sort allow-lists for every list endpoint. | Tests prove page size caps, stable cursors, owner scoping and no accidental unbounded reads. |
| F033 | Idempotency keys for project creation, repository writes, webhook processing and Sentinel actions. | Retrying the same key returns the original result and never creates a second side effect. |
| F034 | SSRF-safe outbound networking for provider/model URLs and optional integrations. | Private/link-local/metadata destinations, unsafe redirects and unapproved schemes are rejected; explicit local Ollama use remains opt-in. |
| F035 | Canonical repository path and Git ref validation for file, branch and pull-request operations. | Traversal, ambiguous refs, encoded separators and protected-branch writes are denied by tests. |
| F036 | Production CORS/origin configuration that fails closed rather than trusting broad preview/wildcard origins. | Origin matrix tests reject lookalike domains, null origins and credentials on unapproved origins. |
| F037 | Browser security headers and a tested Content Security Policy appropriate to the Next.js app. | Production response headers are verified; required scripts work without enabling broad unsafe origins. |
| F038 | Uniform safe API errors with request IDs and no internal traceback, secret or provider response leakage. | Deliberately raised backend/provider exceptions expose only the documented public error shape. |
| F039 | Per-route concurrency, timeout and work budgets for model calls, exports, scans and repository operations. | Slow/hung fake dependencies time out, release resources and do not starve health/auth endpoints. |
| F040 | Property/fuzz tests for request schemas, path parameters, pagination and webhook payloads. | CI runs a bounded deterministic corpus and rejects crashes, unhandled exceptions and authorization bypasses. |

## E. Sentinel detection coverage (F041–F050)

| ID | Planned feature | Definition of done |
|---|---|---|
| F041 | Lockfile vulnerability checks for Python and JavaScript dependencies in CI. | A pinned, reproducible local/CI scanner reports dependency, affected version and fix; scanner outage does not silently pass. |
| F042 | Secret scanning on pull-request diffs and tracked files, with safe remediation guidance. | Synthetic leaked credentials fail CI without printing the secret in job logs. |
| F043 | Route-aware static analysis using existing CodeQL results plus targeted auth/data-flow rules. | A seeded insecure route is detected in a test fixture and findings link to file/line without exposing secrets. |
| F044 | Python/TypeScript rules for dangerous execution, unsafe deserialization, path handling and weak crypto. | A small committed test corpus proves each rule catches the intended pattern and documents known false positives. |
| F045 | GitHub Actions/workflow policy scanner for unpinned actions, broad permissions and unsafe pull-request contexts. | A deliberately over-privileged fixture fails the check; repository workflow changes are included in review. |
| F046 | Privacy-preserving auth anomaly signals for repeated failures, unusual admin actions and suspension events. | Alerts use bounded aggregates, avoid storing raw credentials/IPs unnecessarily and have threshold tests. |
| F047 | Runtime RLS/schema drift detection against the checked-in migration policy manifest. | Missing RLS, owner policy or expected index produces a scoped Sentinel finding with migration evidence. |
| F048 | Deployment configuration drift checks for repository-owned Vercel/Render/CI settings. | Drift is reported from checked-in configuration only; the detector does not claim access to provider dashboards it cannot inspect. |
| F049 | Application health/performance signals for request latency, errors, event-loop delay and bounded resource pressure. | Synthetic thresholds trigger findings with sample window, metric and recovery guidance; no external monitoring vendor is required. |
| F050 | Opt-in provider health/quota probes with explicit user scope and request budget. | No hidden inference is sent; probes are bounded, skipped when disabled/no key, and distinguish quota, auth and network failure. |

## F. Incident lifecycle and safe remediation (F051–F060)

| ID | Planned feature | Definition of done |
|---|---|---|
| F051 | Stable finding fingerprints and recurrence counters. | Repeated identical evidence updates one incident; changed evidence or tenant scope creates the correct separate finding. |
| F052 | Finding/action lifecycle: open, acknowledged, proposed, approved, executing, verified, rejected, resolved. | Invalid state transitions fail; every transition stores actor, time and reason. |
| F053 | Evidence records with source, timestamp, tenant scope and content digest. | Evidence can be revalidated without retaining unnecessary raw payloads; stale or missing evidence blocks action. |
| F054 | Versioned remediation playbooks with preconditions, blast radius, rollback and test fixtures. | Every playbook has positive/negative tests and an owner; no free-form model-authored playbook is executable. |
| F055 | Guarded auto-remediation for explicitly approved reversible actions, starting with scoped cache invalidation. | Action is tenant/provider-scoped, idempotent, kill-switch aware and verified; global cache flush is not allowed. |
| F056 | Mandatory human approval for credentials, roles, source changes, merges, data deletion, deployment and spend. | Tests prove every high-risk category stays in Proposed/Approval-required state regardless of model confidence. |
| F057 | Action-level lease, timeout, retry cap and deduplication. | Concurrent/restarted workers cannot exceed the action budget or repeat a completed side effect. |
| F058 | Independent post-action verification and safe rollback where possible. | A failed verifier marks action failed, attempts only the documented rollback, and leaves a visible incident. |
| F059 | Scoped suppressions with mandatory expiry, reason and re-open behavior. | Suppressions cannot hide unrelated tenants/rules; expiry automatically restores eligible findings. |
| F060 | Redacted incident bundle export containing timeline, evidence digests, policy and outcome. | Export is authorized, bounded, secret-scanned and reproducible without shipping data to an external service. |

## G. Bounded agentic orchestration (F061–F070)

| ID | Planned feature | Definition of done |
|---|---|---|
| F061 | Durable PostgreSQL outbox/lease queue for Sentinel and project jobs. | Worker restart and concurrent-claim tests prove no lost job and no duplicate non-idempotent action; no Redis is required. |
| F062 | Persisted task DAG for project/agent stages with retryable state and explicit dependencies. | A failed stage resumes from the last valid checkpoint without rerunning completed side effects. |
| F063 | Capability profiles for Sentinel, planner, researcher, implementer and reviewer roles. | Each role receives only its declared read/propose/execute tools; tests reject cross-role escalation. |
| F064 | Schema-validated model outputs for summaries, plans and proposed diffs. | Invalid/unparseable responses become safe failures; no model output is executed as shell, SQL or policy. |
| F065 | Prompt-injection handling for repository text, issues, logs, webhook payloads and provider errors. | Adversarial fixtures cannot alter system policy, reveal secrets or invoke tools; untrusted data remains clearly delimited. |
| F066 | Context compressor with relevance limits, secret redaction and configurable token ceilings. | Tests prove stable truncation, no secret inclusion and a bounded prompt size; this replaces the existing roadmap placeholder. |
| F067 | Evidence-grounded agent recommendations linked to finding/rule/source digest. | Every factual remediation claim cites evidence or is marked uncertain; unsupported claims cannot authorize an action. |
| F068 | Deterministic policy service kept separate from AI planning and discussion. | A mocked model cannot bypass disabled toggles, approvals, tenant scope or risk thresholds. |
| F069 | Optional isolated local/self-hosted validation runner for generated patches. | Runner uses a disposable workspace, resource/time limits and network disabled by default; production API never executes repository code. |
| F070 | Replay harness plus adversarial red-team fixtures for agent decisions and tool calls. | Recorded sanitized jobs replay deterministically; policy tests cover prompt injection, malformed output and tool abuse. |

## H. Performance and efficiency (F071–F080)

| ID | Planned feature | Definition of done |
|---|---|---|
| F071 | Reproducible backend/frontend benchmark suite for API latency, database fixtures, SSE and key UI routes. | CI/local report records environment, fixture size and p50/p95; initial numbers are measured before setting absolute targets. |
| F072 | Remove event-loop blocking from synchronous database/network calls where profiling shows contention. | Concurrent fake slow I/O does not stall health/auth endpoints; tests verify cancellation and bounded thread/task use. |
| F073 | Indexes selected from observed query plans for owner-scoped hot paths. | Before/after `EXPLAIN` evidence and seeded-data benchmarks show fewer scans without regressing writes materially. |
| F074 | Select only required columns and use cursor pagination for high-volume logs/events/messages. | Large seeded lists stay bounded in response size and query count; response contracts remain typed. |
| F075 | TTL caches for provider catalog/model metadata with explicit owner-aware invalidation. | Cache hit/miss/expiry and invalidation tests pass; auth/session switches cannot expose another user’s data. |
| F076 | Reuse bounded outbound HTTP clients with connection pooling and explicit timeouts. | Tests verify client lifecycle, connection/timeout limits and cleanup; no unbounded new client per request. |
| F077 | Route-level frontend loading and bundle analysis for heavy admin/development panels. | Only measured large modules are split; build output shows the change and initial route remains functional without them. |
| F078 | Server-side filtering and virtualization/paging for large logs, Sentinel findings and repository trees. | UI remains responsive on a deterministic large fixture and preserves accessible row/table semantics. |
| F079 | Deduplicate frontend requests and invalidate user-scoped caches on sign-out/account change. | Network tests show no redundant fetch loop and no previous-user data after identity switch. |
| F080 | Response/static-asset budgets and compression policy for non-streaming payloads. | CI reports bundle/response-size regressions; SSE remains unbuffered and compression does not add latency to tiny payloads. |

## I. Reliability and graceful degradation (F081–F090)

| ID | Planned feature | Definition of done |
|---|---|---|
| F081 | Distributed Sentinel scheduler lease so multiple backend instances do not run overlapping cycles. | Two worker fixtures contend safely; expired leases recover after a crashed worker. |
| F082 | Durable SSE event IDs and reconnect/resume support backed by persisted events. | Client reconnect after a gap receives later events once, with retention-expiry behavior documented. |
| F083 | Separate liveness and readiness checks with safe dependency status. | Liveness remains cheap; readiness reports unavailable dependencies without leaking URLs, keys or user data. |
| F084 | Optional read-only offline/degraded mode with bounded cache for non-secret UI data. | Stale state is visibly labeled, no credential is cached, and writes are disabled until connectivity returns. |
| F085 | Bounded retry with jitter and circuit breakers for database/provider/network calls. | Failure tests prove retries stop at the cap, circuits recover and unrelated requests remain available. |
| F086 | Per-provider and per-owner request budgets with a hard “no paid fallback” policy. | Exhausted budget skips/degrades safely and is visible; no code path silently switches to a paid provider. |
| F087 | Graceful shutdown and restart recovery for Sentinel, SSE subscribers and agent tasks. | Shutdown completes within a deadline, releases leases and resumes only idempotent work after restart. |
| F088 | Expand/contract migration process with rollback notes and destructive-change backup gate. | Migration tests cover fresh install and upgrade; destructive changes require an explicit reviewed runbook. |
| F089 | Quarantine/dead-letter state for repeatedly failing jobs with admin-only safe retry. | Poison jobs stop retrying, preserve redacted reason and can be retried only after policy/precondition checks. |
| F090 | Failure-injection suite for database outage, provider timeout, duplicate cron, worker crash and SSE disconnect. | CI/local tests verify user-visible degradation, recovery and no unauthorized or duplicate action. |

## J. Observability and operations (F091–F100)

| ID | Planned feature | Definition of done |
|---|---|---|
| F091 | Structured application logs with request ID, route, status and duration, using a central redaction filter. | Log fixtures prove secrets/bodies are excluded and malformed requests still receive a correlation ID. |
| F092 | Trace/correlation ID through API request, project run, Sentinel finding, action and notification. | One sanitized test run can be followed end-to-end without relying on external tracing SaaS. |
| F093 | Low-cardinality internal metrics endpoint for request, job, SSE and Sentinel counters/histograms. | Endpoint is admin-protected, bounded, cheap, and never labels metrics with secrets or unbounded user IDs. |
| F094 | Explicit service objectives set from collected baselines rather than invented availability claims. | SLOs define window, numerator/denominator and owner; CI checks regressions only after a stable baseline exists. |
| F095 | Sentinel run heartbeat, start/end/duration, detector status and skipped/failure reason. | Admin can distinguish “healthy/no findings” from “scanner did not run” for both persistent and cron deployments. |
| F096 | Cross-link findings, approvals, action ledger, audit rows and project run IDs. | UI/API can retrieve a complete authorized timeline using a single correlation reference. |
| F097 | BYOK usage/latency/quota view from provider-returned usage data only. | Unknown usage is shown as unknown, not guessed; displays that the provider is user-funded and calls are opt-in. |
| F098 | Safe admin diagnostics bundle for configuration names/status, contract version and recent health counters. | Bundle omits all secret values, is access-controlled and can be generated without external telemetry. |
| F099 | Database table/row growth and retention-threshold warnings. | Threshold tests create a Sentinel warning before configured storage limits; estimates are labeled as estimates. |
| F100 | Zero-additional-cost operations dashboard showing scan cadence, job backlog, quota state and feature flags. | Every displayed value has a source and timestamp; missing metrics are not displayed as healthy. |

## K. Sentinel and current-feature UX (F101–F110)

| ID | Planned feature | Definition of done |
|---|---|---|
| F101 | Explainable Sentinel posture built from open findings and coverage, not an opaque AI score. | UI shows contributing rules, evidence, age and uncertainty; no finding data produces “unknown,” not “secure.” |
| F102 | Evidence drilldown with source links, timestamps, redacted samples and freshness. | Users can inspect evidence within their authorization scope; secrets and cross-tenant records remain hidden. |
| F103 | Findings inbox with severity, category, owner/project scope, recurrence and status filters. | Filters are URL/share-state safe, paginated and do not reveal another tenant’s finding counts. |
| F104 | Action preview showing exact target, expected change, risk tier, rollback and evidence. | Nothing executes from preview; stale evidence invalidates the preview and requires a fresh plan. |
| F105 | Approval/deny interface with approver identity, MFA state where required, reason and expiry. | UI cannot approve a different action digest or bypass server-side policy; denial is auditable. |
| F106 | Remediation timeline with verification status, retry history and rollback result. | Timeline uses persisted events, recovers after refresh and distinguishes proposed, applied and verified. |
| F107 | Deduplicated Sentinel notifications with severity, snooze expiry and deep links. | Repeated scans do not spam users; notification authorization and owner scope are tested. |
| F108 | Per-feature autonomy settings with clear explanation of what can auto-run. | Defaults are safe, Manual/Observe are honored server-side, and high-risk categories cannot be switched to auto. |
| F109 | Performance and reliability panel for measured p50/p95, recent errors, backlog and scanner freshness. | Metrics include time window and baseline; UI does not claim improvement without comparative measurements. |
| F110 | Accessibility/responsive hardening for dashboard, tables, dialogs and live streams. | Keyboard-only flow, focus management, reduced motion, contrast and screen-reader labels pass a documented checklist. |

## L. CI, supply chain and release governance (F111–F120)

| ID | Planned feature | Definition of done |
|---|---|---|
| F111 | Dependency license allow/deny policy with reviewable exception file. | CI reports dependency/license changes and fails only on documented disallowed cases; no paid scanner required. |
| F112 | Generate an SPDX or CycloneDX SBOM for each build from locked dependencies. | CI artifact is reproducible, contains no environment secrets and corresponds to the exact lockfile/build. |
| F113 | Pin third-party GitHub Actions to full commit SHAs with update review. | Workflow validation rejects floating action references; Dependabot/update instructions remain usable. |
| F114 | Least-privilege CI token permissions, concurrency cancellation and trusted/untrusted PR separation. | Workflow tests/config review prove fork PRs cannot access secrets or write to protected branches. |
| F115 | Protected-branch/release checklist for required CI, review, signed-off migration and no direct bot merge. | Repository settings/runbook are documented and a release cannot be marked ready without required checks. |
| F116 | Disposable PostgreSQL integration tests for repository queries, ownership and RLS policies. | CI runs from a clean database without production credentials; test teardown leaves no persistent data. |
| F117 | Migration CI for fresh install, sequential upgrade, schema drift and rollback-safe changes. | Every migration is exercised against a temporary database and checked for RLS/index expectations. |
| F118 | Optional local pre-commit checks for formatting, tests and secret scanning. | One documented command runs offline where possible; hooks never contain credentials or block emergency bypass without audit. |
| F119 | Release manifest/provenance containing commit, lockfile digest, build/test status and artifact digest. | A release artifact can be traced to a source commit; signature/attestation is used only where available at no extra cost. |
| F120 | Security disclosure and incident-response runbook with triage, containment, recovery and communication steps. | `SECURITY.md` contains a real supported reporting path chosen by maintainers, response expectations and no placeholder instructions. |

## First implementation slice (recommended starting point)

Do not start by enabling autonomous code changes. The lowest-risk path to a genuinely stronger Sentinel is:

1. Record the current OpenAPI route inventory, operational-toggle behavior, Sentinel cadence per deployment, existing test result and local p50/p95 baseline.
2. Implement **F001, F002, F005, F008, F010, F011, F012, F018, F020, F022, F028, F032, F034, F038, F041, F042, F051, F052, F061, F071, F072, F091 and F095**.
3. Keep the Sentinel in Observe mode. Add synthetic fixtures for a leaked key, cross-tenant access, duplicate event, disabled toggle, prompt injection and provider outage.
4. Run the existing backend, contract, frontend and CodeQL checks; add regression tests for the new paths. Verify the schema/OpenAPI/generated TypeScript stay in sync.
5. Only after the Security foundation gate passes, allow F055’s scoped cache flush in Guarded-auto. Keep source edits, permission changes, secrets, merges and deployments approval-gated.

## Repository touchpoints

- Sentinel loop and cron: `apps/backend/app/main.py`, `apps/backend/app/services/sentinel.py`, `apps/backend/app/services/sentinel_runtime.py`, `apps/backend/vercel.json`.
- Admin gates and telemetry: `apps/backend/app/api/v1/admin/route.py`, `apps/backend/app/services/ops_state.py`, `apps/backend/app/repositories/admin_repo.py`.
- Identity, configuration and rate limiting: `apps/backend/app/core/auth.py`, `apps/backend/app/core/config.py`, `apps/backend/app/core/rate_limit.py`.
- Model/key boundary: `apps/backend/app/services/model_router.py`, `apps/backend/app/services/ai_integration.py`, `apps/backend/app/services/vault.py`, `apps/backend/app/core/crypto.py`.
- Projects/repositories and tests: `apps/backend/app/services/project.py`, `apps/backend/app/services/repo_ops.py`, `apps/backend/app/api/v1/repositories/route.py`, `apps/backend/tests/`.
- Persistence: add reviewed, forward-compatible numbered migrations under `apps/backend/sql/`; add repository methods and RLS tests in the same change.
- Operator UI and contracts: `apps/frontend/app/(dashboard)/admin/page.tsx`, `apps/frontend/components/`, `packages/contract/openapi.json`, `packages/contract/generated/api.ts`.
- Quality gates: `.github/workflows/ci.yml`, `.github/workflows/codeql.yml`, root `Development_Roadmap.md`.

## Definition of success

ACG should be able to explain **what it observed, why it believes it matters, what evidence supports it, what policy allowed or denied, what it changed (if anything), and how that change was verified or reversed**. It should do this without exposing secrets, crossing tenant boundaries, silently spending provider quota, depending on a new paid service, or claiming protection that the deployed app does not actually provide.
