-- Advanced Code Garage (ACG) — 0009_sentinel_foundation.sql
-- Persist structured Sentinel findings and the policy mode active when they
-- were observed. Existing rows are retained with safe legacy/observe defaults.

alter table public.sentinel_events
    add column if not exists rule_id text not null default 'legacy',
    add column if not exists fingerprint text,
    add column if not exists confidence numeric not null default 1.0,
    add column if not exists policy_version integer not null default 1,
    add column if not exists policy_mode text not null default 'observe',
    add column if not exists evidence jsonb not null default '[]'::jsonb;

create index if not exists sentinel_events_fingerprint_idx
    on public.sentinel_events (fingerprint)
    where fingerprint is not null;

alter table public.sentinel_events
    drop constraint if exists sentinel_events_confidence_check;
alter table public.sentinel_events
    add constraint sentinel_events_confidence_check
    check (confidence >= 0 and confidence <= 1);

alter table public.sentinel_events
    drop constraint if exists sentinel_events_policy_version_check;
alter table public.sentinel_events
    add constraint sentinel_events_policy_version_check
    check (policy_version >= 1);

alter table public.sentinel_events
    drop constraint if exists sentinel_events_policy_mode_check;
alter table public.sentinel_events
    add constraint sentinel_events_policy_mode_check
    check (policy_mode in ('observe', 'recommend', 'guarded_auto', 'manual'));

alter table public.sentinel_events
    drop constraint if exists sentinel_events_evidence_array_check;
alter table public.sentinel_events
    add constraint sentinel_events_evidence_array_check
    check (jsonb_typeof(evidence) = 'array');
