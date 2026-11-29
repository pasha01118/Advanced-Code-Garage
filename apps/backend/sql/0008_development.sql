-- Advanced Code Garage (ACG) — 0008_development.sql
-- In-app development environment: owner-scoped sessions where the user and
-- joined agents discuss and complete an app-development goal. Messages are
-- written by the backend (service role); clients only read their own rows.

create extension if not exists "pgcrypto";

create table if not exists public.dev_sessions (
    id            uuid primary key default gen_random_uuid(),
    owner_id      uuid not null references auth.users(id) on delete cascade,
    title         text not null,
    goal          text not null,
    repository_id uuid references public.github_repositories(id) on delete set null,
    status        text not null default 'draft'
                  check (status in ('draft', 'discussing', 'done')),
    participants  text[] not null default '{}',
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);

create index if not exists dev_sessions_owner_idx
    on public.dev_sessions (owner_id, updated_at desc);

alter table public.dev_sessions enable row level security;
drop policy if exists "dev_sessions_select_own" on public.dev_sessions;
create policy "dev_sessions_select_own" on public.dev_sessions
    for select to authenticated
    using (auth.uid() = owner_id);

create table if not exists public.dev_messages (
    id         uuid primary key default gen_random_uuid(),
    session_id uuid not null references public.dev_sessions(id) on delete cascade,
    author     text not null,
    role       text not null check (role in ('user', 'agent', 'system')),
    kind       text not null default 'chat' check (kind in ('chat', 'task', 'status')),
    message    text not null,
    created_at timestamptz not null default now()
);

create index if not exists dev_messages_session_idx
    on public.dev_messages (session_id, created_at);

alter table public.dev_messages enable row level security;
drop policy if exists "dev_messages_select_own" on public.dev_messages;
create policy "dev_messages_select_own" on public.dev_messages
    for select to authenticated
    using (
        exists (
            select 1 from public.dev_sessions s
            where s.id = session_id and s.owner_id = auth.uid()
        )
    );
