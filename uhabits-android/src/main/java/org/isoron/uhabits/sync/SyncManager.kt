package org.isoron.uhabits.sync

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Handler
import android.os.Looper
import org.isoron.platform.time.LocalDate
import org.isoron.uhabits.core.commands.ArchiveHabitsCommand
import org.isoron.uhabits.core.commands.ChangeHabitColorCommand
import org.isoron.uhabits.core.commands.Command
import org.isoron.uhabits.core.commands.CommandRunner
import org.isoron.uhabits.core.commands.CreateHabitCommand
import org.isoron.uhabits.core.commands.CreateRepetitionCommand
import org.isoron.uhabits.core.commands.DeleteHabitsCommand
import org.isoron.uhabits.core.commands.EditHabitCommand
import org.isoron.uhabits.core.commands.UnarchiveHabitsCommand
import org.isoron.uhabits.core.models.Entry
import android.os.SystemClock
import org.isoron.uhabits.core.models.Frequency
import org.isoron.uhabits.core.models.Habit
import org.isoron.uhabits.core.models.HabitList
import org.isoron.uhabits.core.models.HabitType
import org.isoron.uhabits.core.models.ModelFactory
import org.isoron.uhabits.core.models.NumericalHabitType
import org.isoron.uhabits.core.models.PaletteColor
import org.isoron.uhabits.core.models.Reminder
import org.isoron.uhabits.core.models.Timestamp
import org.isoron.uhabits.core.models.WeekdayList
import org.json.JSONObject
import java.io.IOException
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Coordinates manual, offline-first two-way sync between Loop's SQLite DB
 * and Supabase without modifying Loop's uhabits.db schema.
 *
 * Sync runs after local edits, on app resume, via Wi-Fi JobScheduler, or on manual Sync now.
 */
class SyncManager(
    context: Context,
    private val habitList: HabitList,
    private val modelFactory: ModelFactory,
    private val commandRunner: CommandRunner
) : CommandRunner.Listener {

    data class SyncResult(
        val success: Boolean,
        val message: String,
        val uploadedHabits: Int = 0,
        val uploadedEntries: Int = 0,
        val downloadedHabits: Int = 0,
        val downloadedEntries: Int = 0
    )

    private val appContext = context.applicationContext
    private val stateDb = SyncStateDatabase(appContext)
    private val client = SupabaseClient()
    private val isSyncing = AtomicBoolean(false)
    private val digest = object : ThreadLocal<MessageDigest>() {
        override fun initialValue(): MessageDigest = MessageDigest.getInstance("SHA-256")
    }

    @Volatile
    var onSyncFinished: ((SyncResult) -> Unit)? = null

    @Volatile
    var onSyncStatusChanged: ((String) -> Unit)? = null

    private val foregroundHandler = Handler(Looper.getMainLooper())

    private val resyncNeeded = AtomicBoolean(false)
    private var foregroundSyncRunnable: Runnable? = null

    @Volatile
    private var isForeground = false

    fun startListening() {
        commandRunner.addListener(this)
    }

    fun stopListening() {
        commandRunner.removeListener(this)
    }

    override fun onCommandFinished(command: Command) {
        val editedAt = isoNow()
        var changed = false
        when (command) {
            is CreateHabitCommand -> {
                val uuid = command.model.uuid?.trim().orEmpty()
                if (uuid.isNotEmpty()) {
                    stateDb.recordHabitEdit(uuid, editedAt)
                    changed = true
                }
            }
            is EditHabitCommand -> {
                val uuid = habitList.getById(command.habitId)?.uuid?.trim().orEmpty()
                if (uuid.isNotEmpty()) {
                    stateDb.recordHabitEdit(uuid, editedAt)
                    changed = true
                }
            }
            is ArchiveHabitsCommand -> {
                for (h in command.selected) {
                    val uuid = h.uuid?.trim().orEmpty()
                    if (uuid.isNotEmpty()) {
                        stateDb.recordHabitEdit(uuid, editedAt)
                        changed = true
                    }
                }
            }
            is UnarchiveHabitsCommand -> {
                for (h in command.selected) {
                    val uuid = h.uuid?.trim().orEmpty()
                    if (uuid.isNotEmpty()) {
                        stateDb.recordHabitEdit(uuid, editedAt)
                        changed = true
                    }
                }
            }
            is ChangeHabitColorCommand -> {
                for (h in command.selected) {
                    val uuid = h.uuid?.trim().orEmpty()
                    if (uuid.isNotEmpty()) {
                        stateDb.recordHabitEdit(uuid, editedAt)
                        changed = true
                    }
                }
            }
            is CreateRepetitionCommand -> {
                val uuid = command.habit.uuid?.trim().orEmpty()
                if (uuid.isNotEmpty() && command.value != Entry.YES_AUTO) {
                    val dateStr = toIsoDate(command.timestamp.toLocalDate())
                    stateDb.recordEntryEdit(uuid, dateStr, editedAt)
                    changed = true
                }
            }
            is DeleteHabitsCommand -> {
                for (h in command.selected) {
                    val uuid = h.uuid?.trim().orEmpty()
                    if (uuid.isNotEmpty()) {
                        stateDb.removePendingHabitEdit(uuid)
                        stateDb.addPendingHabitDelete(uuid, editedAt)
                        changed = true
                    }
                }
            }
        }
        if (changed) {
            requestSyncSoon()
        }
    }

    fun onHabitsReordered() {
        val editedAt = isoNow()
        var changed = false
        for (habit in snapshotLocalHabits()) {
            val uuid = habit.uuid?.trim().orEmpty()
            if (uuid.isNotEmpty()) {
                stateDb.recordHabitEdit(uuid, editedAt)
                changed = true
            }
        }
        if (changed) {
            requestSyncSoon()
        }
    }

    fun setForeground(active: Boolean) {
        isForeground = active
        if (!active) {
            foregroundSyncRunnable?.let { foregroundHandler.removeCallbacks(it) }
            foregroundSyncRunnable = null
        }
    }

    fun syncOnResume() {
        if (!isConfigured() || currentEmail() == null) {
            notifyStatusChanged()
            return
        }
        if (isSyncing.get()) {
            resyncNeeded.set(true)
            notifyStatusChanged()
            return
        }
        Thread { syncNow() }.start()
    }

    fun requestSyncSoon(delayMs: Long = 3000L) {
        if (!isConfigured() || currentEmail() == null) {
            notifyStatusChanged()
            return
        }
        if (isSyncing.get()) {
            // A change arrived while a sync is running; run one follow-up after it finishes.
            resyncNeeded.set(true)
            notifyStatusChanged()
            return
        }
        if (isAutoSyncWifiEnabled()) {
            AutoSyncScheduler.scheduleSoon(appContext)
        } else if (isForeground) {
            // Foreground-only debounce when auto Wi-Fi sync is off.
            foregroundSyncRunnable?.let { foregroundHandler.removeCallbacks(it) }
            val runnable = Runnable {
                foregroundSyncRunnable = null
                Thread { syncNow() }.start()
            }
            foregroundSyncRunnable = runnable
            foregroundHandler.postDelayed(runnable, delayMs)
        }
        notifyStatusChanged()
    }

    fun markBackupRestored() {
        stateDb.setBackupRestored(true)
    }

    fun isConfigured(): Boolean = client.isConfigured()

    fun currentEmail(): String? = stateDb.loadSession()?.email

    fun lastSyncSummary(): String? = stateDb.getMeta(SyncStateDatabase.KEY_LAST_SYNC_SUMMARY)

    @Synchronized
    fun isSyncing(): Boolean = isSyncing.get()

    @Synchronized
    fun currentStatusText(): String {
        if (!client.isConfigured()) return "Not signed in"
        if (currentEmail() == null) return "Not signed in"
        if (isSyncing.get()) return "Syncing"
        val failure = stateDb.getMeta(SyncStateDatabase.KEY_LAST_SYNC_FAILED)
        if (!failure.isNullOrBlank()) return "Failed"
        if (stateDb.hasPendingChanges()) {
            if (!isAutoSyncWifiEnabled()) return "Auto sync off"
            if (!isOnUnmeteredNetwork()) return "Waiting for Wi-Fi"
        }
        val lastAtMs = stateDb.getMeta(SyncStateDatabase.KEY_LAST_SYNC_AT_MS)?.toLongOrNull()
        if (lastAtMs != null) {
            val time = SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date(lastAtMs))
            return "Synced at $time"
        }
        if (!isAutoSyncWifiEnabled()) return "Auto sync off"
        if (!isOnUnmeteredNetwork()) return "Waiting for Wi-Fi"
        return "Waiting for Wi-Fi"
    }

    fun notifyStatusChanged() {
        onSyncStatusChanged?.invoke(currentStatusText())
    }

    fun isAutoSyncWifiEnabled(): Boolean = stateDb.isAutoSyncWifiEnabled()

    fun setAutoSyncWifiEnabled(enabled: Boolean) {
        stateDb.setAutoSyncWifiEnabled(enabled)
        if (enabled && isConfigured() && currentEmail() != null) {
            AutoSyncScheduler.schedulePeriodic(appContext)
            AutoSyncScheduler.scheduleSoon(appContext)
        } else {
            AutoSyncScheduler.cancelAll(appContext)
        }
        notifyStatusChanged()
    }

    fun isOnUnmeteredNetwork(): Boolean {
        val cm = appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            ?: return false
        val network = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(network) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
    }

    fun syncIfAutoEnabled(): SyncResult? {
        if (!isAutoSyncWifiEnabled()) return null
        if (!isConfigured() || currentEmail() == null) return null
        if (!isOnUnmeteredNetwork()) return null
        return syncNow()
    }

    fun signIn(email: String, password: String): SyncStateDatabase.AuthSession {
        val session = client.signIn(email, password)
        stateDb.saveSession(session)
        if (isAutoSyncWifiEnabled()) {
            AutoSyncScheduler.schedulePeriodic(appContext)
        }
        notifyStatusChanged()
        return session
    }

    fun signOut() {
        stateDb.clearSession()
        AutoSyncScheduler.cancelAll(appContext)
        notifyStatusChanged()
    }

    fun syncNow(): SyncResult {
        if (!isSyncing.compareAndSet(false, true)) {
            resyncNeeded.set(true)
            return SyncResult(false, "Sync is already running.")
        }
        val result = try {
            notifyStatusChanged()
            performSync()
        } catch (e: IOException) {
            finishError(e.message ?: "Sync failed. Check your connection.")
        } catch (e: Exception) {
            finishError("Sync failed: ${e.javaClass.simpleName}")
        } finally {
            isSyncing.set(false)
            if (resyncNeeded.compareAndSet(true, false) &&
                isConfigured() && currentEmail() != null
            ) {
                requestSyncSoon()
            } else {
                notifyStatusChanged()
            }
        }
        onSyncFinished?.invoke(result)
        return result
    }

    private fun performSync(): SyncResult {
        val t0 = SystemClock.uptimeMillis()
        if (!client.isConfigured()) {
            return finishError("Supabase config missing in local.properties.")
        }
        val session = ensureValidSession()
            ?: return finishError("Please sign in under Settings → Cloud Sync.")

            val nowIso = isoNow()
            val backupRestored = stateDb.isBackupRestored()
            val dateCache = HashMap<Long, String>()

            var uploadedHabits = 0
            var uploadedEntries = 0
            var downloadedHabits = 0
            var downloadedEntries = 0

            if (backupRestored) {
                // After restoring a backup: pull ALL cloud rows FIRST so newer
                // cloud data is never overwritten and missing habits aren't deleted.
                val pullResult = pullFromCloud(
                    accessToken = session.accessToken,
                    habitsCursor = null,
                    entriesCursor = null
                )
                downloadedHabits += pullResult.downloadedHabits
                downloadedEntries += pullResult.downloadedEntries

                // Push ONLY rows that exist in the restored backup and do NOT exist in cloud yet.
                val syncedHabits = stateDb.getAllSyncedHabits()
                val syncedEntries = stateDb.getAllSyncedEntries()
                val pendingHabitEdits = stateDb.getPendingHabitEdits()
                val pendingEntryEdits = stateDb.getPendingEntryEdits()
                val newHabitRows = mutableListOf<JSONObject>()
                val newHabitMeta = mutableListOf<Triple<String, String, String>>()
                val newEntryRows = mutableListOf<JSONObject>()
                val newEntryMeta = mutableListOf<Quad>()

                val snapshot = snapshotLocalHabits()
                for (habit in snapshot) {
                    val uuid = habit.uuid?.trim().orEmpty()
                    if (uuid.isEmpty()) continue
                    if (!syncedHabits.containsKey(uuid)) {
                        val hash = hashHabit(habit)
                        val editedAt = pendingHabitEdits[uuid] ?: nowIso
                        newHabitRows.add(habitToJson(session.userId, habit, editedAt, null))
                        newHabitMeta.add(Triple(uuid, hash, editedAt))
                    }
                    for (entry in habit.originalEntries.getKnown()) {
                        if (entry.value == Entry.YES_AUTO) continue
                        val dateStr = isoDateFor(entry.timestamp, dateCache)
                        val key = uuid to dateStr
                        if (!syncedEntries.containsKey(key)) {
                            val hash = hashEntry(entry)
                            val editedAt = pendingEntryEdits[key] ?: nowIso
                            newEntryRows.add(entryToJson(session.userId, uuid, dateStr, entry, editedAt, null))
                            newEntryMeta.add(Quad(uuid, dateStr, hash, editedAt))
                        }
                    }
                }

                if (newHabitRows.isNotEmpty()) {
                    client.upsertHabits(session.accessToken, newHabitRows)
                    for ((uuid, hash, ts) in newHabitMeta) {
                        stateDb.putSyncedHabit(uuid, hash, ts)
                        stateDb.removePendingHabitEditIfOlderOrEqual(uuid, ts)
                    }
                    uploadedHabits = newHabitRows.size
                }
                if (newEntryRows.isNotEmpty()) {
                    client.upsertEntries(session.accessToken, newEntryRows)
                    for (m in newEntryMeta) {
                        stateDb.putSyncedEntry(m.uuid, m.dateStr, m.hash, m.ts)
                        stateDb.removePendingEntryEditIfOlderOrEqual(m.uuid, m.dateStr, m.ts)
                    }
                    uploadedEntries = newEntryRows.size
                }

                // Clear backup flag and advance cursors cleanly via a quick delta pull.
                stateDb.setBackupRestored(false)
                val postPull = pullFromCloud(
                    accessToken = session.accessToken,
                    habitsCursor = stateDb.getMeta(SyncStateDatabase.KEY_HABITS_CURSOR),
                    entriesCursor = stateDb.getMeta(SyncStateDatabase.KEY_ENTRIES_CURSOR)
                )
                downloadedHabits += postPull.downloadedHabits
                downloadedEntries += postPull.downloadedEntries
            } else {
                // Normal manual sync: Push pending deletes -> Push local changes -> Pull cloud changes.
                val pendingDeletes = stateDb.getPendingDeletes()
                val deleteHabitRows = mutableListOf<JSONObject>()
                val syncedHabits = stateDb.getAllSyncedHabits()
                val localByUuid = snapshotLocalHabits().associateBy { it.uuid?.trim().orEmpty() }

                for (del in pendingDeletes) {
                    if (del.kind != SyncStateDatabase.KIND_HABIT) continue
                    // Only push delete if the habit is not currently back in local DB.
                    if (localByUuid.containsKey(del.habitUuid)) {
                        stateDb.removePendingDelete(del)
                        continue
                    }
                    // Only push delete if cloud has seen this habit before.
                    if (syncedHabits.containsKey(del.habitUuid)) {
                        deleteHabitRows.add(
                            JSONObject()
                                .put("user_id", session.userId)
                                .put("habit_uuid", del.habitUuid)
                                .put("client_updated_at", del.deletedAt)
                                .put("deleted_at", del.deletedAt)
                        )
                    } else {
                        stateDb.removePendingDelete(del)
                    }
                }
                if (deleteHabitRows.isNotEmpty()) {
                    client.upsertHabits(session.accessToken, deleteHabitRows)
                    for (del in pendingDeletes) {
                        if (del.kind == SyncStateDatabase.KIND_HABIT && !localByUuid.containsKey(del.habitUuid)) {
                            stateDb.deleteSyncedHabit(del.habitUuid)
                            stateDb.removePendingDelete(del)
                        }
                    }
                    uploadedHabits += deleteHabitRows.size
                }

                // Push locally created/modified habits and manual entries using real edit times.
                val syncedEntries = stateDb.getAllSyncedEntries()
                val pendingHabitEdits = stateDb.getPendingHabitEdits()
                val pendingEntryEdits = stateDb.getPendingEntryEdits()
                val habitRows = mutableListOf<JSONObject>()
                val habitMeta = mutableListOf<Triple<String, String, String>>()
                val entryRows = mutableListOf<JSONObject>()
                val entryMeta = mutableListOf<Quad>()

                val snapshot = snapshotLocalHabits()
                for (habit in snapshot) {
                    val uuid = habit.uuid?.trim().orEmpty()
                    if (uuid.isEmpty()) continue
                    val prevHabit = syncedHabits[uuid]
                    val pendingHabitAt = pendingHabitEdits[uuid]
                    if (prevHabit == null || pendingHabitAt != null) {
                        val hHash = hashHabit(habit)
                        if (prevHabit == null || prevHabit.payloadHash != hHash) {
                            val editedAt = pendingHabitAt ?: nowIso
                            habitRows.add(habitToJson(session.userId, habit, editedAt, null))
                            habitMeta.add(Triple(uuid, hHash, editedAt))
                        } else if (pendingHabitAt != null) {
                            stateDb.removePendingHabitEditIfOlderOrEqual(uuid, pendingHabitAt)
                        }
                    }
                    for (entry in habit.originalEntries.getKnown()) {
                        // Never upload automatically calculated YES_AUTO entries.
                        if (entry.value == Entry.YES_AUTO) continue
                        val dateStr = isoDateFor(entry.timestamp, dateCache)
                        val key = uuid to dateStr
                        val prevEntry = syncedEntries[key]
                        val pendingEntryAt = pendingEntryEdits[key]
                        if (prevEntry == null || pendingEntryAt != null) {
                            val eHash = hashEntry(entry)
                            if (prevEntry == null || prevEntry.payloadHash != eHash) {
                                val editedAt = pendingEntryAt ?: nowIso
                                entryRows.add(entryToJson(session.userId, uuid, dateStr, entry, editedAt, null))
                                entryMeta.add(Quad(uuid, dateStr, eHash, editedAt))
                            } else if (pendingEntryAt != null) {
                                stateDb.removePendingEntryEditIfOlderOrEqual(
                                    uuid, dateStr, pendingEntryAt
                                )
                            }
                        }
                    }
                }

                if (habitRows.isNotEmpty()) {
                    client.upsertHabits(session.accessToken, habitRows)
                    for ((uuid, hash, ts) in habitMeta) {
                        stateDb.putSyncedHabit(uuid, hash, ts)
                        stateDb.removePendingHabitEditIfOlderOrEqual(uuid, ts)
                    }
                    uploadedHabits += habitRows.size
                }
                if (entryRows.isNotEmpty()) {
                    client.upsertEntries(session.accessToken, entryRows)
                    for (m in entryMeta) {
                        stateDb.putSyncedEntry(m.uuid, m.dateStr, m.hash, m.ts)
                        stateDb.removePendingEntryEditIfOlderOrEqual(m.uuid, m.dateStr, m.ts)
                    }
                    uploadedEntries += entryRows.size
                }

                // Pull changes made on other devices (or server-confirmed rows) since last sync.
                val pullResult = pullFromCloud(
                    accessToken = session.accessToken,
                    habitsCursor = stateDb.getMeta(SyncStateDatabase.KEY_HABITS_CURSOR),
                    entriesCursor = stateDb.getMeta(SyncStateDatabase.KEY_ENTRIES_CURSOR)
                )
                downloadedHabits = pullResult.downloadedHabits
                downloadedEntries = pullResult.downloadedEntries
            }

        val summary = "Synced: $uploadedHabits↑ habits, $uploadedEntries↑ entries, " +
            "$downloadedHabits↓ habits, $downloadedEntries↓ entries"
        stateDb.setMeta(SyncStateDatabase.KEY_LAST_SYNC_SUMMARY, summary)
        stateDb.setMeta(SyncStateDatabase.KEY_LAST_SYNC_FAILED, null)
        stateDb.setMeta(SyncStateDatabase.KEY_LAST_SYNC_AT_MS, System.currentTimeMillis().toString())
        return SyncResult(
            success = true,
            message = summary,
            uploadedHabits = uploadedHabits,
            uploadedEntries = uploadedEntries,
            downloadedHabits = downloadedHabits,
            downloadedEntries = downloadedEntries
        )
    }

    private fun ensureValidSession(): SyncStateDatabase.AuthSession? {
        val current = stateDb.loadSession() ?: return null
        val needsRefresh = System.currentTimeMillis() >= (current.expiresAtMs - 60_000L)
        if (!needsRefresh) return current
        val refreshed = client.refreshSession(current.refreshToken, current.email)
        stateDb.saveSession(refreshed)
        return refreshed
    }

    private data class PullCounts(
        val downloadedHabits: Int,
        val downloadedEntries: Int
    )

    private fun pullFromCloud(
        accessToken: String,
        habitsCursor: String?,
        entriesCursor: String?
    ): PullCounts {
        val tp = SystemClock.uptimeMillis()
        val cloudHabits = client.fetchHabitsSince(accessToken, habitsCursor)
        val syncedHabits = stateDb.getAllSyncedHabits().toMutableMap()
        val cloudEntries = client.fetchEntriesSince(accessToken, entriesCursor)

        var appliedHabits = 0
        var appliedEntries = 0
        var maxHabitCursor = habitsCursor
        var maxEntryCursor = entriesCursor
        val affectedHabits = mutableSetOf<Habit>()

        for (row in cloudHabits) {
            val uuid = row.optString("habit_uuid").trim()
            if (uuid.isEmpty()) continue
            val updatedAt = row.optString("updated_at")
            val clientUpdatedAt = row.optString("client_updated_at").ifBlank { updatedAt }
            val deletedAt = if (row.isNull("deleted_at")) null else row.optString("deleted_at")

            if (deletedAt != null && deletedAt.isNotBlank()) {
                val existing = habitList.getByUUID(uuid)
                if (existing != null) {
                    habitList.remove(existing)
                    appliedHabits++
                }
                stateDb.clearPendingHabitDelete(uuid)
                stateDb.deleteSyncedHabit(uuid)
            } else {
                val existing = habitList.getByUUID(uuid)
                val target = existing ?: modelFactory.buildHabit().also { it.uuid = uuid }
                applyJsonToHabit(row, target)
                val newHash = hashHabit(target)
                val prev = syncedHabits[uuid]
                if (existing == null) {
                    habitList.add(target)
                    affectedHabits.add(target)
                    appliedHabits++
                } else if (prev == null || prev.payloadHash != newHash) {
                    habitList.update(target)
                    affectedHabits.add(target)
                    appliedHabits++
                }
                stateDb.putSyncedHabit(uuid, newHash, clientUpdatedAt)
                syncedHabits[uuid] = SyncStateDatabase.SyncedRecord(newHash, clientUpdatedAt)
            }
            if (updatedAt.isNotBlank() && (maxHabitCursor == null || updatedAt > maxHabitCursor)) {
                maxHabitCursor = updatedAt
            }
        }

        for (row in cloudEntries) {
            val uuid = row.optString("habit_uuid").trim()
            val dateStr = row.optString("entry_date").trim()
            if (uuid.isEmpty() || dateStr.isEmpty()) continue
            val updatedAt = row.optString("updated_at")
            val clientUpdatedAt = row.optString("client_updated_at").ifBlank { updatedAt }
            val deletedAt = if (row.isNull("deleted_at")) null else row.optString("deleted_at")
            val value = row.optInt("value")
            if (value == Entry.YES_AUTO) {
                if (updatedAt.isNotBlank() && (maxEntryCursor == null || updatedAt > maxEntryCursor)) {
                    maxEntryCursor = updatedAt
                }
                continue
            }

            if (deletedAt != null && deletedAt.isNotBlank()) {
                stateDb.deleteSyncedEntry(uuid, dateStr)
            } else {
                val habit = habitList.getByUUID(uuid)
                if (habit != null) {
                    val notes = row.optString("notes", "")
                    val timestamp = Timestamp.fromLocalDate(parseIsoDate(dateStr))
                    val incoming = Entry(timestamp, value, notes)
                    val newHash = hashEntry(incoming)
                    val existing = habit.originalEntries.get(timestamp)
                    if (existing.value != incoming.value || existing.notes != incoming.notes) {
                        habit.originalEntries.add(incoming)
                        affectedHabits.add(habit)
                        appliedEntries++
                    }
                    stateDb.putSyncedEntry(uuid, dateStr, newHash, clientUpdatedAt)
                }
            }
            if (updatedAt.isNotBlank() && (maxEntryCursor == null || updatedAt > maxEntryCursor)) {
                maxEntryCursor = updatedAt
            }
        }

        for (h in affectedHabits) {
            h.recompute()
        }
        if (affectedHabits.isNotEmpty()) {
            habitList.resort()
        }
        if (maxHabitCursor != null) {
            stateDb.setMeta(SyncStateDatabase.KEY_HABITS_CURSOR, maxHabitCursor)
        }
        if (maxEntryCursor != null) {
            stateDb.setMeta(SyncStateDatabase.KEY_ENTRIES_CURSOR, maxEntryCursor)
        }
        return PullCounts(appliedHabits, appliedEntries)
    }

    private fun snapshotLocalHabits(): List<Habit> {
        val list = mutableListOf<Habit>()
        for (h in habitList) {
            list.add(h)
        }
        return list
    }

    private fun habitToJson(
        userId: String,
        habit: Habit,
        clientUpdatedAt: String,
        deletedAt: String?
    ): JSONObject {
        val obj = JSONObject()
            .put("user_id", userId)
            .put("habit_uuid", habit.uuid)
            .put("name", habit.name)
            .put("question", habit.question)
            .put("description", habit.description)
            .put("freq_num", habit.frequency.numerator)
            .put("freq_den", habit.frequency.denominator)
            .put("color", habit.color.paletteIndex)
            .put("position", habit.position)
            .put("archived", habit.isArchived)
            .put("type", habit.type.value)
            .put("target_type", habit.targetType.value)
            .put("target_value", habit.targetValue)
            .put("unit", habit.unit)
            .put("reminder_days", habit.reminder?.days?.toInteger() ?: 0)
            .put("client_updated_at", clientUpdatedAt)
        val reminder = habit.reminder
        if (reminder != null) {
            obj.put("reminder_hour", reminder.hour)
            obj.put("reminder_min", reminder.minute)
        } else {
            obj.put("reminder_hour", JSONObject.NULL)
            obj.put("reminder_min", JSONObject.NULL)
        }
        if (deletedAt != null) {
            obj.put("deleted_at", deletedAt)
        } else {
            obj.put("deleted_at", JSONObject.NULL)
        }
        return obj
    }

    private fun applyJsonToHabit(row: JSONObject, habit: Habit) {
        habit.name = row.optString("name", "")
        habit.question = row.optString("question", "")
        habit.description = row.optString("description", "")
        habit.frequency = Frequency(
            row.optInt("freq_num", 1).coerceAtLeast(1),
            row.optInt("freq_den", 1).coerceAtLeast(1)
        )
        habit.color = PaletteColor(row.optInt("color", 8).coerceIn(0, 19))
        habit.position = row.optInt("position", habit.position)
        habit.isArchived = row.optBoolean("archived", false)
        habit.type = HabitType.fromInt(row.optInt("type", 0).coerceIn(0, 1))
        habit.targetType = NumericalHabitType.fromInt(row.optInt("target_type", 0).coerceIn(0, 1))
        habit.targetValue = row.optDouble("target_value", 0.0)
        habit.unit = row.optString("unit", "")
        if (!row.isNull("reminder_hour") && !row.isNull("reminder_min")) {
            val hour = row.optInt("reminder_hour")
            val min = row.optInt("reminder_min")
            val days = row.optInt("reminder_days", 0)
            habit.reminder = Reminder(hour, min, WeekdayList(days))
        } else {
            habit.reminder = null
        }
    }

    private fun entryToJson(
        userId: String,
        habitUuid: String,
        dateStr: String,
        entry: Entry,
        clientUpdatedAt: String,
        deletedAt: String?
    ): JSONObject {
        val obj = JSONObject()
            .put("user_id", userId)
            .put("habit_uuid", habitUuid)
            .put("entry_date", dateStr)
            .put("value", entry.value)
            .put("notes", entry.notes)
            .put("client_updated_at", clientUpdatedAt)
        if (deletedAt != null) {
            obj.put("deleted_at", deletedAt)
        } else {
            obj.put("deleted_at", JSONObject.NULL)
        }
        return obj
    }

    private fun hashHabit(h: Habit): String {
        val raw = listOf(
            h.name,
            h.question,
            h.description,
            h.frequency.numerator,
            h.frequency.denominator,
            h.color.paletteIndex,
            h.position,
            h.isArchived,
            h.type.value,
            h.targetType.value,
            h.targetValue,
            h.unit,
            h.reminder?.hour ?: "null",
            h.reminder?.minute ?: "null",
            h.reminder?.days?.toInteger() ?: 0
        ).joinToString("|")
        return sha256(raw)
    }

    private fun hashEntry(e: Entry): String {
        return sha256("${e.value}|${e.notes}")
    }

    private fun sha256(input: String): String {
        val md = digest.get()!!
        md.reset()
        val bytes = md.digest(input.toByteArray(Charsets.UTF_8))
        val chars = CharArray(bytes.size * 2)
        for (i in bytes.indices) {
            val v = bytes[i].toInt() and 0xFF
            chars[i * 2] = HEX_CHARS[v ushr 4]
            chars[i * 2 + 1] = HEX_CHARS[v and 0x0F]
        }
        return String(chars)
    }

    private fun isoDateFor(timestamp: Timestamp, cache: MutableMap<Long, String>): String {
        return cache.getOrPut(timestamp.unixTime) { toIsoDate(timestamp.toLocalDate()) }
    }

    private fun toIsoDate(d: LocalDate): String {
        val y = d.year
        val m = d.month
        val day = d.day
        val chars = CharArray(10)
        chars[0] = '0' + (y / 1000) % 10
        chars[1] = '0' + (y / 100) % 10
        chars[2] = '0' + (y / 10) % 10
        chars[3] = '0' + y % 10
        chars[4] = '-'
        chars[5] = '0' + m / 10
        chars[6] = '0' + m % 10
        chars[7] = '-'
        chars[8] = '0' + day / 10
        chars[9] = '0' + day % 10
        return String(chars)
    }

    private fun parseIsoDate(iso: String): LocalDate {
        val parts = iso.split("-")
        return LocalDate(parts[0].toInt(), parts[1].toInt(), parts[2].toInt())
    }

    private fun isoNow(): String {
        val sdf = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US)
        sdf.timeZone = TimeZone.getTimeZone("UTC")
        return sdf.format(Date())
    }

    private fun finishError(msg: String): SyncResult {
        stateDb.setMeta(SyncStateDatabase.KEY_LAST_SYNC_SUMMARY, msg)
        stateDb.setMeta(SyncStateDatabase.KEY_LAST_SYNC_FAILED, msg)
        return SyncResult(false, msg)
    }

    private data class Quad(
        val uuid: String,
        val dateStr: String,
        val hash: String,
        val ts: String
    )

    companion object {
        private val HEX_CHARS = "0123456789abcdef".toCharArray()
    }
}
