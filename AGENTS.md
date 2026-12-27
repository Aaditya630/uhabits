# AGENTS.md — Custom Loop Habit Tracker

## Setup
- **Fork:** https://github.com/Aaditya630/uhabits
- **Base tag / branch:** `v2.3.2` -> `custom/v2.3.2`
- **OS / Hardware:** Windows, 8GB RAM, RTX 3050 Ti
- **Android SDK:** `F:\android sdk` (platform `android-36`, build-tools `36.0.0`, `platform-tools`)
- **JDK (Java 17):** `C:\Program Files\Microsoft\jdk-17.0.21.103-hotspot` (Android Studio's `F:\Andstd\jbr` is Java 25, too new for Gradle 8.11.1)
- **Test device:** Redmi 6A (Android 9) connected by USB
- **App ID (side-by-side install):** `org.isoron.uhabits.custom` (debug label: `Loop Custom`)

## Goal (everything on free tiers)
1. Keep all of Loop's existing features and my data.
2. Add Supabase email login and two-way sync, still working offline.
3. A simple website/web extension to log habits from my laptop.
4. An MCP server so my Hermes agent can read and log habits.
5. UI improvements, last, from my designs.

## Phases
- [x] **Phase 1:** Build unchanged Loop side-by-side on phone
- [x] **Phase 2:** Supabase schema
- [x] **Phase 3:** Phone sync (offline-first, two-way)
- [x] **Phase 4:** Website / web extension
- [ ] **Phase 5:** MCP server for Hermes (code complete & pushed; awaiting VPS setup and your OK)
- [ ] **Phase 6:** UI improvements from designs

## Rules
- Do one phase at a time. Stop after each, tell the user how to test it, and wait for their OK.
- Before phases 2-6, show a short plan first.
- Make small changes. Don't rewrite or upgrade working code without asking.
- Never uninstall or clear data from any app on the user's phone.
- Sync must preserve Yes, No, Unmarked, Skip, numeric values, notes, and schedules.
- Never commit secrets. The Supabase `service_role` / secret key must never be in the app or website.
- Commit to Git after the user confirms a phase works.
- Explain what the user needs to do in simple words. Keep replies short.
- Update this `AGENTS.md` after each phase.

## Current Progress
- **Phase 1 (complete & pushed):**
  - Cloned `Aaditya630/uhabits` into `F:\antigrav\uhabits`.
  - Created branch `custom/v2.3.2` from tag `v2.3.2`.
  - Read `docs/BUILD.md` (note: outdated — v2.3.2 actually requires Java 17 & Gradle 8.11.1).
  - Lowered `org.gradle.jvmargs` in `gradle.properties` to `-Xms512m -Xmx1280m` (for 8GB RAM).
  - Updated `applicationId` to `org.isoron.uhabits.custom`.
  - Updated `FileProvider` authority in `AndroidManifest.xml` to `${applicationId}`.
  - Updated `FileProvider.getUriForFile(...)` in `ViewExtensions.kt` and `BackupManager.dataChanged(...)` in `SettingsFragment.kt` to use `packageName`.
  - Added debug-only label `Loop Custom` in `uhabits-android/src/debug/res/values/strings.xml`.
  - Built debug APK with Microsoft JDK 17 (`BUILD SUCCESSFUL`).
  - Installed `org.isoron.uhabits.custom` side-by-side on Redmi 6A (`Success`).
  - User confirmed app works and backup imported correctly.
  - Next (in a new chat): show short plan for **Phase 2 (Supabase schema)** and wait for approval.
- **Phase 2 (complete, committed locally):**
  - Added `supabase/migrations/001_initial_schema.sql` (`habits` and `entries` only, midnight-to-midnight `entry_date`, text `habit_uuid`, `handle_sync_write()` trigger rejecting older `client_updated_at` and advancing `updated_at`, `value <> 1` blocking `YES_AUTO`, RLS + no `DELETE` privilege/policy).
  - Added `supabase/tests/test_schema.sql` (`BEGIN ... ROLLBACK` test suite verifying ownership, duplicates, `YES_AUTO` rejection, stale-write protection, soft deletes, and incremental sync).
  - User ran both scripts in Supabase SQL Editor (`ALL TESTS PASSED`), created their email user, and turned public sign-ups off.
  - Next: approve short plan for **Phase 3 (Android sync)** using test habits only in Loop Custom.
- **Phase 3 (complete, committed locally):**
  - Read `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` from gitignored `local.properties` into `BuildConfig` (no `service_role` key anywhere).
  - Added `INTERNET` permission in `AndroidManifest.xml`.
  - Added separate `sync_state.db` (`SyncStateDatabase.kt`) so Loop's `uhabits.db` stays untouched at version `25` and backup/export keep working.
  - Added `SupabaseClient.kt` (publishable key + user JWT auth, paginated pulls, never logs keys/passwords/tokens) and `SyncManager.kt` (manual two-way sync, skips `YES_AUTO`, tracks soft deletes, pulls cloud first after backup restore).
  - Added non-overlapping **Sync now** bar at the bottom of `ListHabitsRootView` and **Cloud Sync** sign-in/sign-out in Settings.
  - Fixed immediate main habit list refresh after sync by calling `adapter.notifyDataSetChanged()` in `ListHabitsActivity` and reinstalled over Loop Custom (`Success`).
  - Added Delete safety rule (`7283bd18`, pushed): active habits only show Archive; Delete appears only for archived habits with confirmation and is hidden if any active habit is selected.
  - Fixed `client_updated_at` to record real edit time in `sync_state.db` v2 (`pending_edits`, covering main list, detail page, widgets, and notifications; `uhabits.db` stays at version `25`).
  - Added Wi-Fi auto sync via Android's built-in `JobScheduler` (`AutoSyncJobService.kt`, unmetered only, retries with backoff, `AtomicBoolean` lock) + **Auto sync on Wi-Fi** switch in Settings; manual **Sync now** still works on mobile data.
  - User confirmed both auto sync and real `client_updated_at` edit timestamps work.
  - Next: build and test **Phase 4 (Chrome extension with reminders)** in `chrome-extension/`.
- **Phase 4 (complete & pushed):**
  - Built plain HTML/CSS/JS Manifest V3 Chrome extension in `chrome-extension/` (no build step, free, loaded unpacked).
  - Reuses the same Supabase `habits` and `entries` tables using only the publishable key + email login (stored in `chrome.storage.local`, never in Git).
  - Supports date picker, Yes/Skip/No/Clear, numerical values (`value * 1000`), notes, real `client_updated_at`, and never uploads `YES_AUTO` (`1`).
  - Schedules Chrome alarm notifications from synced Loop habit reminder times plus an optional daily reminder and test notification button.
  - User confirmed the extension works; safety check passed (no keys/passwords/keystores/backups/`local.properties` in Git) and commit `cd352e60` was pushed to `origin/custom/v2.3.2`.
- **Phase 4 follow-up (complete & pushed):**
  - Sync runs ~3s after any habit change (including reorder), on every app open/return, via Wi-Fi JobScheduler, or via **Sync now**.
  - Single sync lock + follow-up sync if edits arrive during a sync; pending edits/deletes are only cleared for rows actually uploaded (`edited_at <= uploaded client_updated_at`), so failed/interrupted syncs keep all pending changes.
  - Bottom bar always shows: `Syncing`, `Synced at HH:mm`, `Waiting for Wi-Fi`, `Auto sync off`, `Not signed in`, or `Failed`; status updates after background syncs too.
  - Loop's `uhabits.db` stays at version `25`; separate `sync_state.db` (still v2) is used.
  - User confirmed sync tests passed; safety check passed and changes pushed to `origin/custom/v2.3.2`.
- **Phase 5 (code complete & pushed; awaiting VPS setup + user OK):**
  - Built a read-only Python MCP stdio server in `mcp-server/loop_mcp/` exposing only `list_habits`, `get_habit`, `get_habit_history`, and `get_server_settings` (all `readOnlyHint=True`; no write/edit/delete/clear tools).
  - Uses only the Supabase publishable key + email login; rejects `service_role` / `sb_secret_` keys, fetches all pages of `habits` and `entries`, hides archived by default, skips soft-deleted rows and `YES_AUTO`, and never logs/prints credentials.
  - Ported Loop detail-screen statistics/state from `uhabits-core`; added Kotlin golden test `LoopStatsGoldenTest.kt` and Python parity tests against its fixture.
  - Python tests: 80 passed. Kotlin golden test: `:uhabits-core:jvmTest --tests org.isoron.uhabits.core.models.LoopStatsGoldenTest` passed.
  - Live `verify_history.py` check on a copied phone DB: all old phone history before 2026-12-27 matched Supabase values/notes; only 3 pending today edits and cloud-only entries noted.
  - Added `mcp-server/README.md` and `.gitignore`; safety check passed (no keys/passwords/databases/`local.properties` staged; `LEARN.md` left untracked).
  - Next: install on Linux VPS, add Hermes `mcp_servers.loop_habits` config, test in Hermes, then user confirms Phase 5 before Phase 6.
