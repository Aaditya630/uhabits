package org.isoron.uhabits.sync

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import org.isoron.uhabits.HabitsApplication

/**
 * Built-in Android JobService for background Wi-Fi auto sync.
 * Uses zero extra libraries and automatically retries with backoff on failure.
 */
class AutoSyncJobService : JobService() {
    override fun onStartJob(params: JobParameters?): Boolean {
        val app = applicationContext as? HabitsApplication ?: return false
        val syncManager = app.syncManager
        Thread {
            val result = syncManager.syncIfAutoEnabled()
            // Retry later if sync failed while auto-sync is enabled and signed in.
            val shouldRetry = result != null &&
                !result.success &&
                result.message != "Sync is already running." &&
                syncManager.isAutoSyncWifiEnabled() &&
                syncManager.currentEmail() != null
            jobFinished(params, shouldRetry)
        }.start()
        return true
    }

    override fun onStopJob(params: JobParameters?): Boolean {
        // Reschedule if Android interrupted the job before it finished.
        return true
    }
}

object AutoSyncScheduler {
    private const val JOB_ID_SOON = 4101
    private const val JOB_ID_PERIODIC = 4102
    private const val PERIODIC_INTERVAL_MS = 15L * 60L * 1000L
    private const val DEBOUNCE_DELAY_MS = 3_000L

    fun scheduleSoon(context: Context) {
        val scheduler = context.getSystemService(Context.JOB_SCHEDULER_SERVICE) as? JobScheduler
            ?: return
        val component = ComponentName(context, AutoSyncJobService::class.java)
        val info = JobInfo.Builder(JOB_ID_SOON, component)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED)
            .setMinimumLatency(DEBOUNCE_DELAY_MS)
            .setBackoffCriteria(30_000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
            .build()
        scheduler.schedule(info)
    }

    fun schedulePeriodic(context: Context) {
        val scheduler = context.getSystemService(Context.JOB_SCHEDULER_SERVICE) as? JobScheduler
            ?: return
        val component = ComponentName(context, AutoSyncJobService::class.java)
        val info = JobInfo.Builder(JOB_ID_PERIODIC, component)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_UNMETERED)
            .setPeriodic(PERIODIC_INTERVAL_MS)
            .setBackoffCriteria(60_000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
            .build()
        scheduler.schedule(info)
    }

    fun cancelAll(context: Context) {
        val scheduler = context.getSystemService(Context.JOB_SCHEDULER_SERVICE) as? JobScheduler
            ?: return
        scheduler.cancel(JOB_ID_SOON)
        scheduler.cancel(JOB_ID_PERIODIC)
    }
}
