-- Loop Custom — Phase 2: Initial Supabase Schema
-- Syncs ONLY habits and entries (midnight-to-midnight calendar days).
-- No secret/service_role key is needed by the app, website, or MCP server:
-- all clients use the public (anon/publishable) key + user email login,
-- and Row Level Security (RLS) isolates every user's data.

-- 1. Trigger helper for safe offline-first syncing
create or replace function public.handle_sync_write()
returns trigger
language plpgsql
as $$
begin
    if tg_op = 'INSERT' then
        new.client_updated_at := coalesce(new.client_updated_at, now());
        new.updated_at := clock_timestamp();
        return new;
    end if;

    -- TG_OP = 'UPDATE'
    -- Ownership can never be reassigned.
    new.user_id := old.user_id;

    -- Older changes can never overwrite newer ones.
    -- Returning NULL cleanly skips the stale update.
    if new.client_updated_at is null or new.client_updated_at < old.client_updated_at then
        return null;
    end if;

    -- Strictly advance the server sync timestamp on every accepted update
    -- so incremental pulls ("WHERE updated_at > last_sync") never miss a row.
    new.updated_at := greatest(clock_timestamp(), old.updated_at + interval '1 microsecond');
    return new;
end;
$$;

-- 2. Habits table
-- Uses text for habit_uuid because Loop's existing UUIDs are not dashed RFC 4122
-- (new habits are 32-char hex; migrated habits from older backups are longer).
create table if not exists public.habits (
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    habit_uuid text not null check (length(btrim(habit_uuid)) > 0),

    name text not null default '',
    question text not null default '',
    description text not null default '',

    -- Schedule (Loop frequency fraction, e.g. 1/1 = daily, 3/7 = 3x/week)
    freq_num integer not null default 1 check (freq_num > 0),
    freq_den integer not null default 1 check (freq_den > 0),

    color integer not null default 8 check (color >= 0 and color <= 19),
    position integer not null default 0,
    archived boolean not null default false,

    -- Habit type: 0 = YES_NO, 1 = NUMERICAL
    type integer not null default 0 check (type in (0, 1)),
    -- Numerical target type: 0 = AT_LEAST, 1 = AT_MOST
    target_type integer not null default 0 check (target_type in (0, 1)),
    target_value double precision not null default 0.0,
    unit text not null default '',

    -- Reminder schedule (7-bit weekday bitmask: 0..127)
    reminder_hour integer check (reminder_hour is null or (reminder_hour >= 0 and reminder_hour <= 23)),
    reminder_min integer check (reminder_min is null or (reminder_min >= 0 and reminder_min <= 59)),
    reminder_days integer not null default 0 check (reminder_days >= 0 and reminder_days <= 127),

    -- Sync metadata
    client_updated_at timestamptz not null default now(),
    updated_at timestamptz not null default clock_timestamp(),
    deleted_at timestamptz,

    primary key (user_id, habit_uuid)
);

create index if not exists habits_user_updated_idx
    on public.habits (user_id, updated_at);

drop trigger if exists habits_sync_write on public.habits;
create trigger habits_sync_write
    before insert or update on public.habits
    for each row execute function public.handle_sync_write();

-- 3. Entries table (Loop's "Repetitions")
-- entry_date is a plain calendar date (midnight-to-midnight, no timezone shift).
-- Entry values match Loop:
--   -1 = UNKNOWN (Unmarked)
--    0 = NO
--    2 = YES_MANUAL (Yes)
--    3 = SKIP
--    1 = YES_AUTO (automatically calculated — blocked below!)
-- For numerical habits, Loop stores value * 1000 (e.g. 2.5 -> 2500).
create table if not exists public.entries (
    user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
    habit_uuid text not null,
    entry_date date not null,

    value integer not null,
    notes text not null default '',

    -- Sync metadata
    client_updated_at timestamptz not null default now(),
    updated_at timestamptz not null default clock_timestamp(),
    deleted_at timestamptz,

    primary key (user_id, habit_uuid, entry_date),
    foreign key (user_id, habit_uuid) references public.habits (user_id, habit_uuid),
    constraint entries_no_yes_auto check (value <> 1)
);

create index if not exists entries_user_updated_idx
    on public.entries (user_id, updated_at);

drop trigger if exists entries_sync_write on public.entries;
create trigger entries_sync_write
    before insert or update on public.entries
    for each row execute function public.handle_sync_write();

-- 4. Security: Row Level Security (RLS) + no permanent deletes
alter table public.habits enable row level security;
alter table public.entries enable row level security;

-- Block unauthenticated users completely.
revoke all on public.habits from anon;
revoke all on public.entries from anon;

-- Signed-in users can only SELECT, INSERT, and UPDATE (NO DELETE privilege).
revoke all on public.habits from authenticated;
revoke all on public.entries from authenticated;
grant select, insert, update on public.habits to authenticated;
grant select, insert, update on public.entries to authenticated;

-- Habits policies
drop policy if exists "habits_select_own" on public.habits;
create policy "habits_select_own"
    on public.habits for select
    to authenticated
    using (auth.uid() = user_id);

drop policy if exists "habits_insert_own" on public.habits;
create policy "habits_insert_own"
    on public.habits for insert
    to authenticated
    with check (auth.uid() = user_id);

drop policy if exists "habits_update_own" on public.habits;
create policy "habits_update_own"
    on public.habits for update
    to authenticated
    using (auth.uid() = user_id)
    with check (auth.uid() = user_id);

-- Entries policies
drop policy if exists "entries_select_own" on public.entries;
create policy "entries_select_own"
    on public.entries for select
    to authenticated
    using (auth.uid() = user_id);

drop policy if exists "entries_insert_own" on public.entries;
create policy "entries_insert_own"
    on public.entries for insert
    to authenticated
    with check (auth.uid() = user_id);

drop policy if exists "entries_update_own" on public.entries;
create policy "entries_update_own"
    on public.entries for update
    to authenticated
    using (auth.uid() = user_id)
    with check (auth.uid() = user_id);
