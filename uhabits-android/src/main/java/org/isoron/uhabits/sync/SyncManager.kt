package org.isoron.uhabits.sync

import android.content.Context
import org.isoron.platform.time.LocalDate
import org.isoron.uhabits.core.commands.Command
import org.isoron.uhabits.core.commands.CommandRunner
import org.isoron.uhabits.core.commands.DeleteHabitsCommand
import org.isoron.uhabits.core.models.Entry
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
 * Nothing is uploaded until [syncNow] is explicitly called by the user.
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

    private val stateDb = SyncStateDatabase(context)
    private val client = SupabaseClient()
    private val isSyncing = AtomicBoolean(false)

    fun startListening() {
        commandRunner.addListener(this)
    }

    fun stopListening() {
        commandRunner.removeListener(this)
    }

    override fun onCommandFinished(command: Command) {
        if (command is DeleteHabitsCommand) {
            val deletedAt = isoNow()
            for (h in command.selected) {
                val uuid = h.uuid?.trim().orEmpty()
                if (uuid.isNotEmpty()) {
                    stateDb.addPendingHabitDelete(uuid, deletedAt)
                }
            }
        }
    }

    fun markBackupRestored() {
        stateDb.setBackupRestored(true)
    }

    fun isConfigured(): Boolean = client.isConfigured()

    fun currentEmail(): String? = stateDb.loadSession()?.email

    fun lastSyncSummary(): String? = stateDb.getMeta(SyncStateDatabase.KEY_LAST_SYNC_SUMMARY)

    fun signIn(email: String, password: String): SyncStateDatabase.AuthSession {
        val session = client.signIn(email, password)
        stateDb.saveSession(session)
        return session
    }

    fun signOut() {
        stateDb.clearSession()
    }

    fun syncNow(): SyncResult {
        if (!isSyncing.compareAndSet(false, true)) {
            return SyncResult(false, "Sync is already running.")
        }
        try {
            if (!client.isConfigured()) {
                return finishError("Supabase config missing in local.properties.")
            }
            val session = ensureValidSession()
                ?: return finishError("Please sign in under Settings → Cloud Sync.")

            val nowIso = isoNow()
            val backupRestored = stateDb.isBackupRestored()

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
                        newHabitRows.add(habitToJson(session.userId, habit, nowIso, null))
                        newHabitMeta.add(Triple(uuid, hash, nowIso))
                    }
                    for (entry in habit.originalEntries.getKnown()) {
                        if (entry.value == Entry.YES_AUTO) continue
                        val dateStr = toIsoDate(entry.timestamp.toLocalDate())
                        val key = uuid to dateStr
                        if (!syncedEntries.containsKey(key)) {
                            val hash = hashEntry(entry)
                            newEntryRows.add(entryToJson(session.userId, uuid, dateStr, entry, nowIso, null))
                            newEntryMeta.add(Quad(uuid, dateStr, hash, nowIso))
                        }
                    }
                }

                if (newHabitRows.isNotEmpty()) {
                    client.upsertHabits(session.accessToken, newHabitRows)
                    for ((uuid, hash, ts) in newHabitMeta) {
                        stateDb.putSyncedHabit(uuid, hash, ts)
                    }
                    uploadedHabits = newHabitRows.size
                }
                if (newEntryRows.isNotEmpty()) {
                    client.upsertEntries(session.accessToken, newEntryRows)
                    for (m in newEntryMeta) {
                        stateDb.putSyncedEntry(m.uuid, m.dateStr, m.hash, m.ts)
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

                // Push locally created/modified habits and manual entries.
                val syncedEntries = stateDb.getAllSyncedEntries()
                val habitRows = mutableListOf<JSONObject>()
                val habitMeta = mutableListOf<Triple<String, String, String>>()
                val entryRows = mutableListOf<JSONObject>()
                val entryMeta = mutableListOf<Quad>()

                val snapshot = snapshotLocalHabits()
                for (habit in snapshot) {
                    val uuid = habit.uuid?.trim().orEmpty()
                    if (uuid.isEmpty()) continue
                    val hHash = hashHabit(habit)
                    val prevHabit = syncedHabits[uuid]
                    if (prevHabit == null || prevHabit.payloadHash != hHash) {
                        habitRows.add(habitToJson(session.userId, habit, nowIso, null))
                        habitMeta.add(Triple(uuid, hHash, nowIso))
                    }
                    for (entry in habit.originalEntries.getKnown()) {
                        // Never upload automatically calculated YES_AUTO entries.
                        if (entry.value == Entry.YES_AUTO) continue
                        val dateStr = toIsoDate(entry.timestamp.toLocalDate())
                        val eHash = hashEntry(entry)
                        val prevEntry = syncedEntries[uuid to dateStr]
                        if (prevEntry == null || prevEntry.payloadHash != eHash) {
                            entryRows.add(entryToJson(session.userId, uuid, dateStr, entry, nowIso, null))
                            entryMeta.add(Quad(uuid, dateStr, eHash, nowIso))
                        }
                    }
                }

                if (habitRows.isNotEmpty()) {
                    client.upsertHabits(session.accessToken, habitRows)
                    for ((uuid, hash, ts) in habitMeta) {
                        stateDb.putSyncedHabit(uuid, hash, ts)
                    }
                    uploadedHabits += habitRows.size
                }
                if (entryRows.isNotEmpty()) {
                    client.upsertEntries(session.accessToken, entryRows)
                    for (m in entryMeta) {
                        stateDb.putSyncedEntry(m.uuid, m.dateStr, m.hash, m.ts)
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
            stateDb.setMeta(SyncStateDatabase.KEY_LAST_SYNC_AT_MS, System.currentTimeMillis().toString())
            return SyncResult(
                success = true,
                message = summary,
                uploadedHabits = uploadedHabits,
                uploadedEntries = uploadedEntries,
                downloadedHabits = downloadedHabits,
                downloadedEntries = downloadedEntries
            )
        } catch (e: IOException) {
            return finishError(e.message ?: "Sync failed. Check your connection.")
        } catch (e: Exception) {
            return finishError("Sync failed: ${e.javaClass.simpleName}")
        } finally {
            isSyncing.set(false)
        }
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
        val cloudHabits = client.fetchHabitsSince(accessToken, habitsCursor)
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
                val prev = stateDb.getAllSyncedHabits()[uuid]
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
        val bytes = MessageDigest.getInstance("SHA-256").digest(input.toByteArray(Charsets.UTF_8))
        return bytes.joinToString("") { "%02x".format(it) }
    }

    private fun toIsoDate(d: LocalDate): String {
        return String.format(Locale.US, "%04d-%02d-%02d", d.year, d.month, d.day)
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
        return SyncResult(false, msg)
    }

    private data class Quad(
        val uuid: String,
        val dateStr: String,
        val hash: String,
        val ts: String
    )
}
