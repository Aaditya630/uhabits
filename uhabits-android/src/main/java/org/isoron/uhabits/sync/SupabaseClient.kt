package org.isoron.uhabits.sync

import org.isoron.uhabits.BuildConfig
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * Lightweight Supabase Auth + PostgREST client using only the public publishable key.
 * Never logs or prints keys, passwords, or tokens.
 */
class SupabaseClient(
    private val baseUrl: String = BuildConfig.SUPABASE_URL.trimEnd('/'),
    private val publishableKey: String = BuildConfig.SUPABASE_PUBLISHABLE_KEY
) {
    fun isConfigured(): Boolean = baseUrl.isNotBlank() && publishableKey.isNotBlank()

    fun signIn(email: String, password: String): SyncStateDatabase.AuthSession {
        requireConfigured()
        val body = JSONObject()
            .put("email", email.trim())
            .put("password", password)
            .toString()
        val response = request(
            method = "POST",
            path = "/auth/v1/token?grant_type=password",
            bearerToken = null,
            body = body
        )
        return parseAuthSession(response, fallbackEmail = email.trim())
    }

    fun refreshSession(refreshToken: String, fallbackEmail: String): SyncStateDatabase.AuthSession {
        requireConfigured()
        val body = JSONObject()
            .put("refresh_token", refreshToken)
            .toString()
        val response = request(
            method = "POST",
            path = "/auth/v1/token?grant_type=refresh_token",
            bearerToken = null,
            body = body
        )
        return parseAuthSession(response, fallbackEmail = fallbackEmail)
    }

    fun upsertHabits(accessToken: String, rows: List<JSONObject>) {
        if (rows.isEmpty()) return
        requireConfigured()
        rows.chunked(UPSERT_BATCH_SIZE).forEach { chunk ->
            val arr = JSONArray()
            chunk.forEach { arr.put(it) }
            request(
                method = "POST",
                path = "/rest/v1/habits?on_conflict=user_id,habit_uuid",
                bearerToken = accessToken,
                body = arr.toString(),
                extraHeaders = mapOf("Prefer" to "resolution=merge-duplicates,return=minimal")
            )
        }
    }

    fun upsertEntries(accessToken: String, rows: List<JSONObject>) {
        if (rows.isEmpty()) return
        requireConfigured()
        rows.chunked(UPSERT_BATCH_SIZE).forEach { chunk ->
            val arr = JSONArray()
            chunk.forEach { arr.put(it) }
            request(
                method = "POST",
                path = "/rest/v1/entries?on_conflict=user_id,habit_uuid,entry_date",
                bearerToken = accessToken,
                body = arr.toString(),
                extraHeaders = mapOf("Prefer" to "resolution=merge-duplicates,return=minimal")
            )
        }
    }

    fun fetchHabitsSince(accessToken: String, cursor: String?): List<JSONObject> {
        return fetchPaged(accessToken, "habits", cursor)
    }

    fun fetchEntriesSince(accessToken: String, cursor: String?): List<JSONObject> {
        return fetchPaged(accessToken, "entries", cursor)
    }

    private fun fetchPaged(
        accessToken: String,
        table: String,
        cursor: String?
    ): List<JSONObject> {
        requireConfigured()
        val allRows = mutableListOf<JSONObject>()
        var offset = 0
        val filter = if (cursor.isNullOrBlank()) {
            ""
        } else {
            "&updated_at=gt.${URLEncoder.encode(cursor, "UTF-8")}"
        }
        while (true) {
            val path = "/rest/v1/$table?select=*&order=updated_at.asc" +
                "$filter&limit=$PAGE_SIZE&offset=$offset"
            val raw = request(
                method = "GET",
                path = path,
                bearerToken = accessToken,
                body = null
            )
            val arr = JSONArray(raw)
            for (i in 0 until arr.length()) {
                allRows.add(arr.getJSONObject(i))
            }
            if (arr.length() < PAGE_SIZE) break
            offset += PAGE_SIZE
        }
        return allRows
    }

    private fun parseAuthSession(raw: String, fallbackEmail: String): SyncStateDatabase.AuthSession {
        val json = JSONObject(raw)
        val accessToken = json.optString("access_token")
        val refreshToken = json.optString("refresh_token")
        val expiresInSec = json.optLong("expires_in", 3600L)
        val user = json.optJSONObject("user")
        val userId = user?.optString("id").orEmpty()
        val email = user?.optString("email").takeUnless { it.isNullOrBlank() } ?: fallbackEmail
        if (accessToken.isBlank() || refreshToken.isBlank() || userId.isBlank()) {
            throw IOException("Sign-in succeeded but response was missing session details.")
        }
        return SyncStateDatabase.AuthSession(
            email = email,
            userId = userId,
            accessToken = accessToken,
            refreshToken = refreshToken,
            expiresAtMs = System.currentTimeMillis() + (expiresInSec * 1000L)
        )
    }

    private fun requireConfigured() {
        if (!isConfigured()) {
            throw IOException("Supabase URL or publishable key is missing in local.properties.")
        }
    }

    private fun request(
        method: String,
        path: String,
        bearerToken: String?,
        body: String?,
        extraHeaders: Map<String, String> = emptyMap()
    ): String {
        val conn = (URL("$baseUrl$path").openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 15_000
            readTimeout = 20_000
            setRequestProperty("apikey", publishableKey)
            setRequestProperty("Accept", "application/json")
            if (bearerToken != null) {
                setRequestProperty("Authorization", "Bearer $bearerToken")
            }
            extraHeaders.forEach { (k, v) -> setRequestProperty(k, v) }
            if (body != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                outputStream.use { os ->
                    os.write(body.toByteArray(Charsets.UTF_8))
                }
            }
        }
        try {
            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            if (code !in 200..299) {
                val friendly = extractErrorMessage(text, code)
                throw IOException(friendly)
            }
            return text
        } finally {
            conn.disconnect()
        }
    }

    private fun extractErrorMessage(raw: String, code: Int): String {
        return try {
            val json = JSONObject(raw)
            val msg = json.optString("msg")
                .ifBlank { json.optString("message") }
                .ifBlank { json.optString("error_description") }
                .ifBlank { json.optString("error") }
            if (msg.isNotBlank()) "Server error ($code): $msg" else "Server error ($code)"
        } catch (_: Exception) {
            "Server error ($code)"
        }
    }

    companion object {
        private const val PAGE_SIZE = 500
        private const val UPSERT_BATCH_SIZE = 100
    }
}
