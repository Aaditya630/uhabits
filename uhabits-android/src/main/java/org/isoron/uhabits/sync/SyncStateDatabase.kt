package org.isoron.uhabits.sync

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper

/**
 * Separate local database (sync_state.db) for tracking Supabase sync state.
 * Keeps Loop's uhabits.db untouched at version 25 so backup/export never break.
 */
class SyncStateDatabase(context: Context) :
    SQLiteOpenHelper(context.applicationContext, DB_NAME, null, DB_VERSION) {

    data class SyncedRecord(
        val payloadHash: String,
        val clientUpdatedAt: String
    )

    data class PendingDelete(
        val kind: String,
        val habitUuid: String,
        val entryDate: String,
        val deletedAt: String
    )

    data class AuthSession(
        val email: String,
        val userId: String,
        val accessToken: String,
        val refreshToken: String,
        val expiresAtMs: Long
    )

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS synced_habits (
                habit_uuid TEXT PRIMARY KEY,
                payload_hash TEXT NOT NULL,
                client_updated_at TEXT NOT NULL
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS synced_entries (
                habit_uuid TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                client_updated_at TEXT NOT NULL,
                PRIMARY KEY (habit_uuid, entry_date)
            )
            """.trimIndent()
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS pending_deletes (
                kind TEXT NOT NULL,
                habit_uuid TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                deleted_at TEXT NOT NULL,
                PRIMARY KEY (kind, habit_uuid, entry_date)
            )
            """.trimIndent()
        )
        createPendingEditsTable(db)
    }

    private fun createPendingEditsTable(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS pending_edits (
                kind TEXT NOT NULL,
                habit_uuid TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                edited_at TEXT NOT NULL,
                PRIMARY KEY (kind, habit_uuid, entry_date)
            )
            """.trimIndent()
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) {
            createPendingEditsTable(db)
        }
    }

    @Synchronized
    fun getMeta(key: String): String? {
        readableDatabase.rawQuery(
            "SELECT value FROM meta WHERE key = ?",
            arrayOf(key)
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.getString(0) else null
        }
    }

    @Synchronized
    fun setMeta(key: String, value: String?) {
        if (value == null) {
            writableDatabase.delete("meta", "key = ?", arrayOf(key))
            return
        }
        val cv = ContentValues().apply {
            put("key", key)
            put("value", value)
        }
        writableDatabase.insertWithOnConflict("meta", null, cv, SQLiteDatabase.CONFLICT_REPLACE)
    }

    @Synchronized
    fun saveSession(session: AuthSession) {
        setMeta(KEY_AUTH_EMAIL, session.email)
        setMeta(KEY_AUTH_USER_ID, session.userId)
        setMeta(KEY_AUTH_ACCESS_TOKEN, session.accessToken)
        setMeta(KEY_AUTH_REFRESH_TOKEN, session.refreshToken)
        setMeta(KEY_AUTH_EXPIRES_AT_MS, session.expiresAtMs.toString())
    }

    @Synchronized
    fun loadSession(): AuthSession? {
        val email = getMeta(KEY_AUTH_EMAIL) ?: return null
        val userId = getMeta(KEY_AUTH_USER_ID) ?: return null
        val accessToken = getMeta(KEY_AUTH_ACCESS_TOKEN) ?: return null
        val refreshToken = getMeta(KEY_AUTH_REFRESH_TOKEN) ?: return null
        val expiresAtMs = getMeta(KEY_AUTH_EXPIRES_AT_MS)?.toLongOrNull() ?: 0L
        return AuthSession(email, userId, accessToken, refreshToken, expiresAtMs)
    }

    @Synchronized
    fun clearSession() {
        setMeta(KEY_AUTH_EMAIL, null)
        setMeta(KEY_AUTH_USER_ID, null)
        setMeta(KEY_AUTH_ACCESS_TOKEN, null)
        setMeta(KEY_AUTH_REFRESH_TOKEN, null)
        setMeta(KEY_AUTH_EXPIRES_AT_MS, null)
    }

    @Synchronized
    fun isBackupRestored(): Boolean = getMeta(KEY_BACKUP_RESTORED) == "1"

    @Synchronized
    fun setBackupRestored(value: Boolean) {
        setMeta(KEY_BACKUP_RESTORED, if (value) "1" else null)
    }

    @Synchronized
    fun getAllSyncedHabits(): Map<String, SyncedRecord> {
        val result = HashMap<String, SyncedRecord>()
        readableDatabase.rawQuery(
            "SELECT habit_uuid, payload_hash, client_updated_at FROM synced_habits",
            null
        ).use { c ->
            while (c.moveToNext()) {
                result[c.getString(0)] = SyncedRecord(c.getString(1), c.getString(2))
            }
        }
        return result
    }

    @Synchronized
    fun putSyncedHabit(habitUuid: String, payloadHash: String, clientUpdatedAt: String) {
        val cv = ContentValues().apply {
            put("habit_uuid", habitUuid)
            put("payload_hash", payloadHash)
            put("client_updated_at", clientUpdatedAt)
        }
        writableDatabase.insertWithOnConflict(
            "synced_habits",
            null,
            cv,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    @Synchronized
    fun deleteSyncedHabit(habitUuid: String) {
        writableDatabase.delete("synced_habits", "habit_uuid = ?", arrayOf(habitUuid))
        writableDatabase.delete("synced_entries", "habit_uuid = ?", arrayOf(habitUuid))
    }

    @Synchronized
    fun getAllSyncedEntries(): Map<Pair<String, String>, SyncedRecord> {
        val result = HashMap<Pair<String, String>, SyncedRecord>()
        readableDatabase.rawQuery(
            "SELECT habit_uuid, entry_date, payload_hash, client_updated_at FROM synced_entries",
            null
        ).use { c ->
            while (c.moveToNext()) {
                result[c.getString(0) to c.getString(1)] =
                    SyncedRecord(c.getString(2), c.getString(3))
            }
        }
        return result
    }

    @Synchronized
    fun putSyncedEntry(
        habitUuid: String,
        entryDate: String,
        payloadHash: String,
        clientUpdatedAt: String
    ) {
        val cv = ContentValues().apply {
            put("habit_uuid", habitUuid)
            put("entry_date", entryDate)
            put("payload_hash", payloadHash)
            put("client_updated_at", clientUpdatedAt)
        }
        writableDatabase.insertWithOnConflict(
            "synced_entries",
            null,
            cv,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    @Synchronized
    fun deleteSyncedEntry(habitUuid: String, entryDate: String) {
        writableDatabase.delete(
            "synced_entries",
            "habit_uuid = ? AND entry_date = ?",
            arrayOf(habitUuid, entryDate)
        )
    }

    @Synchronized
    fun addPendingHabitDelete(habitUuid: String, deletedAt: String) {
        val cv = ContentValues().apply {
            put("kind", KIND_HABIT)
            put("habit_uuid", habitUuid)
            put("entry_date", "")
            put("deleted_at", deletedAt)
        }
        writableDatabase.insertWithOnConflict(
            "pending_deletes",
            null,
            cv,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    @Synchronized
    fun getPendingDeletes(): List<PendingDelete> {
        val list = mutableListOf<PendingDelete>()
        readableDatabase.rawQuery(
            "SELECT kind, habit_uuid, entry_date, deleted_at FROM pending_deletes",
            null
        ).use { c ->
            while (c.moveToNext()) {
                list.add(
                    PendingDelete(
                        kind = c.getString(0),
                        habitUuid = c.getString(1),
                        entryDate = c.getString(2),
                        deletedAt = c.getString(3)
                    )
                )
            }
        }
        return list
    }

    @Synchronized
    fun removePendingDelete(delete: PendingDelete) {
        writableDatabase.delete(
            "pending_deletes",
            "kind = ? AND habit_uuid = ? AND entry_date = ?",
            arrayOf(delete.kind, delete.habitUuid, delete.entryDate)
        )
    }

    @Synchronized
    fun clearPendingHabitDelete(habitUuid: String) {
        writableDatabase.delete(
            "pending_deletes",
            "kind = ? AND habit_uuid = ?",
            arrayOf(KIND_HABIT, habitUuid)
        )
    }

    @Synchronized
    fun recordHabitEdit(habitUuid: String, editedAt: String) {
        val cv = ContentValues().apply {
            put("kind", KIND_HABIT)
            put("habit_uuid", habitUuid)
            put("entry_date", "")
            put("edited_at", editedAt)
        }
        writableDatabase.insertWithOnConflict(
            "pending_edits",
            null,
            cv,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    @Synchronized
    fun recordEntryEdit(habitUuid: String, entryDate: String, editedAt: String) {
        val cv = ContentValues().apply {
            put("kind", KIND_ENTRY)
            put("habit_uuid", habitUuid)
            put("entry_date", entryDate)
            put("edited_at", editedAt)
        }
        writableDatabase.insertWithOnConflict(
            "pending_edits",
            null,
            cv,
            SQLiteDatabase.CONFLICT_REPLACE
        )
    }

    @Synchronized
    fun getPendingHabitEdits(): Map<String, String> {
        val result = HashMap<String, String>()
        readableDatabase.rawQuery(
            "SELECT habit_uuid, edited_at FROM pending_edits WHERE kind = ?",
            arrayOf(KIND_HABIT)
        ).use { c ->
            while (c.moveToNext()) {
                result[c.getString(0)] = c.getString(1)
            }
        }
        return result
    }

    @Synchronized
    fun getPendingEntryEdits(): Map<Pair<String, String>, String> {
        val result = HashMap<Pair<String, String>, String>()
        readableDatabase.rawQuery(
            "SELECT habit_uuid, entry_date, edited_at FROM pending_edits WHERE kind = ?",
            arrayOf(KIND_ENTRY)
        ).use { c ->
            while (c.moveToNext()) {
                result[c.getString(0) to c.getString(1)] = c.getString(2)
            }
        }
        return result
    }

    @Synchronized
    fun removePendingHabitEditIfOlderOrEqual(habitUuid: String, uploadedAt: String) {
        writableDatabase.delete(
            "pending_edits",
            "kind = ? AND habit_uuid = ? AND edited_at <= ?",
            arrayOf(KIND_HABIT, habitUuid, uploadedAt)
        )
    }

    @Synchronized
    fun removePendingHabitEdit(habitUuid: String) {
        writableDatabase.delete(
            "pending_edits",
            "kind = ? AND habit_uuid = ?",
            arrayOf(KIND_HABIT, habitUuid)
        )
    }

    @Synchronized
    fun removePendingEntryEditIfOlderOrEqual(habitUuid: String, entryDate: String, uploadedAt: String) {
        writableDatabase.delete(
            "pending_edits",
            "kind = ? AND habit_uuid = ? AND entry_date = ? AND edited_at <= ?",
            arrayOf(KIND_ENTRY, habitUuid, entryDate, uploadedAt)
        )
    }

    @Synchronized
    fun removePendingEntryEdit(habitUuid: String, entryDate: String) {
        writableDatabase.delete(
            "pending_edits",
            "kind = ? AND habit_uuid = ? AND entry_date = ?",
            arrayOf(KIND_ENTRY, habitUuid, entryDate)
        )
    }

    @Synchronized
    fun hasPendingChanges(): Boolean {
        if (isBackupRestored()) return true
        readableDatabase.rawQuery("SELECT 1 FROM pending_edits LIMIT 1", null).use { c ->
            if (c.moveToFirst()) return true
        }
        readableDatabase.rawQuery("SELECT 1 FROM pending_deletes LIMIT 1", null).use { c ->
            if (c.moveToFirst()) return true
        }
        return false
    }

    @Synchronized
    fun isAutoSyncWifiEnabled(): Boolean {
        return getMeta(KEY_AUTO_SYNC_WIFI) != "0"
    }

    @Synchronized
    fun setAutoSyncWifiEnabled(enabled: Boolean) {
        setMeta(KEY_AUTO_SYNC_WIFI, if (enabled) "1" else "0")
    }

    companion object {
        private const val DB_NAME = "sync_state.db"
        private const val DB_VERSION = 2

        const val KIND_HABIT = "habit"
        const val KIND_ENTRY = "entry"
        const val KEY_AUTH_EMAIL = "auth_email"
        const val KEY_AUTH_USER_ID = "auth_user_id"
        const val KEY_AUTH_ACCESS_TOKEN = "auth_access_token"
        const val KEY_AUTH_REFRESH_TOKEN = "auth_refresh_token"
        const val KEY_AUTH_EXPIRES_AT_MS = "auth_expires_at_ms"
        const val KEY_HABITS_CURSOR = "last_habits_cursor"
        const val KEY_ENTRIES_CURSOR = "last_entries_cursor"
        const val KEY_LAST_SYNC_SUMMARY = "last_sync_summary"
        const val KEY_LAST_SYNC_FAILED = "last_sync_failed"
        const val KEY_LAST_SYNC_AT_MS = "last_sync_at_ms"
        const val KEY_BACKUP_RESTORED = "backup_restored"
        const val KEY_AUTO_SYNC_WIFI = "auto_sync_wifi"
    }
}
