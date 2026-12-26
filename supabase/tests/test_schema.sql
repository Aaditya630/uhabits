-- Loop Custom — Phase 2: Schema Rules Test Script
-- Run this in the Supabase SQL Editor AFTER running 001_initial_schema.sql.
-- Everything runs inside BEGIN ... ROLLBACK, so NO test data is saved.
-- If every rule passes, you will see: "ALL TESTS PASSED"

begin;

do $$
declare
    user_a uuid := gen_random_uuid();
    user_b uuid := gen_random_uuid();
    t0 timestamptz := '2026-12-26 10:00:00+00';
    t_old timestamptz := '2026-12-26 09:00:00+00';
    t_new timestamptz := '2026-12-26 11:00:00+00';
    t_del timestamptz := '2026-12-26 12:00:00+00';
    sync_cursor timestamptz;
    v_name text;
    v_value integer;
    v_count integer;
    v_deleted timestamptz;
begin
    -- Create two temporary test users (removed by ROLLBACK at the end)
    insert into auth.users (id, email) values
        (user_a, 'test_user_a_' || user_a::text || '@example.com'),
        (user_b, 'test_user_b_' || user_b::text || '@example.com');

    -- Become User A (simulating a signed-in app/website/MCP user)
    perform set_config('request.jwt.claims', json_build_object('sub', user_a::text, 'role', 'authenticated')::text, true);
    perform set_config('request.jwt.claim.sub', user_a::text, true);
    set local role authenticated;

    -- TEST 1: User A can insert and read a habit (with non-standard Loop UUID)
    insert into public.habits (habit_uuid, name, question, freq_num, freq_den, client_updated_at)
    values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', 'Meditate', 'Did you meditate?', 1, 1, t0);

    select count(*), max(updated_at) into v_count, sync_cursor
    from public.habits
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234';
    assert v_count = 1, 'TEST 1 FAILED: User A could not read their own habit';

    -- TEST 2: Duplicate habit is rejected
    begin
        insert into public.habits (habit_uuid, name, client_updated_at)
        values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', 'Duplicate', t_new);
        raise exception 'TEST 2 FAILED: Duplicate habit was allowed';
    exception when unique_violation then
        null;
    end;

    -- TEST 3: User A can log manual entries (Yes = 2, Skip = 3, Unmarked = -1, No = 0)
    insert into public.entries (habit_uuid, entry_date, value, notes, client_updated_at)
    values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', '2026-12-26', 2, 'Morning session', t0);

    -- Duplicate entry for the same habit + date is rejected
    begin
        insert into public.entries (habit_uuid, entry_date, value, client_updated_at)
        values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', '2026-12-26', 0, t_new);
        raise exception 'TEST 3b FAILED: Duplicate entry was allowed';
    exception when unique_violation then
        null;
    end;

    -- TEST 4: Automatically calculated entry (YES_AUTO = 1) is rejected
    begin
        insert into public.entries (habit_uuid, entry_date, value, client_updated_at)
        values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', '2026-12-25', 1, t0);
        raise exception 'TEST 4 FAILED: YES_AUTO (value = 1) was allowed';
    exception when check_violation then
        null;
    end;

    -- TEST 5: Older change cannot overwrite a newer habit or entry
    update public.habits
    set name = 'OLD NAME', client_updated_at = t_old
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234';

    select name into v_name
    from public.habits
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234';
    assert v_name = 'Meditate', 'TEST 5a FAILED: Older habit edit overwrote newer data';

    insert into public.entries (habit_uuid, entry_date, value, notes, client_updated_at)
    values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', '2026-12-26', 0, 'OLD NOTE', t_old)
    on conflict (user_id, habit_uuid, entry_date) do update
    set value = excluded.value,
        notes = excluded.notes,
        client_updated_at = excluded.client_updated_at;

    select value into v_value
    from public.entries
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234'
      and entry_date = '2026-12-26';
    assert v_value = 2, 'TEST 5b FAILED: Older entry upsert overwrote newer data';

    -- TEST 6: Newer change succeeds and advances updated_at for incremental sync
    update public.entries
    set value = 3, notes = 'Skipped today', client_updated_at = t_new
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234'
      and entry_date = '2026-12-26';

    select value into v_value
    from public.entries
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234'
      and entry_date = '2026-12-26';
    assert v_value = 3, 'TEST 6a FAILED: Newer entry edit did not apply';

    -- TEST 7: Permanent DELETE is blocked (deleting only hides data via deleted_at)
    begin
        delete from public.habits
        where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234';
        raise exception 'TEST 7a FAILED: Permanent DELETE on habits was allowed';
    exception when insufficient_privilege then
        null;
    end;

    begin
        delete from public.entries
        where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234';
        raise exception 'TEST 7b FAILED: Permanent DELETE on entries was allowed';
    exception when insufficient_privilege then
        null;
    end;

    -- Soft delete works and shows up in incremental sync
    update public.habits
    set deleted_at = t_del, client_updated_at = t_del
    where habit_uuid = 'a1b2c3d4e5f60718293a4b5c6d7e8f901234';

    select count(*), max(deleted_at) into v_count, v_deleted
    from public.habits
    where updated_at > sync_cursor;
    assert v_count = 1 and v_deleted is not null, 'TEST 7c FAILED: Soft delete did not appear in incremental sync';

    -- TEST 8: User B cannot see, edit, or attach entries to User A's habit
    set local role postgres;
    perform set_config('request.jwt.claims', json_build_object('sub', user_b::text, 'role', 'authenticated')::text, true);
    perform set_config('request.jwt.claim.sub', user_b::text, true);
    set local role authenticated;

    select count(*) into v_count from public.habits;
    assert v_count = 0, 'TEST 8a FAILED: User B could read User A''s habits';

    select count(*) into v_count from public.entries;
    assert v_count = 0, 'TEST 8b FAILED: User B could read User A''s entries';

    begin
        insert into public.entries (habit_uuid, entry_date, value, client_updated_at)
        values ('a1b2c3d4e5f60718293a4b5c6d7e8f901234', '2026-12-24', 2, t_new);
        raise exception 'TEST 8c FAILED: User B attached an entry to User A''s habit';
    exception when foreign_key_violation then
        null;
    end;

    -- Restore role before rollback
    set local role postgres;
    raise notice 'ALL TESTS PASSED';
end;
$$;

rollback;
