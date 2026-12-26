// Background service worker for Loop Custom Chrome extension.
// Schedules daily reminders using Chrome's built-in alarms + notifications APIs.

const DAILY_ALARM_NAME = "loop-daily-reminder";
const HABIT_ALARM_PREFIX = "loop-habit-reminder:";

chrome.runtime.onInstalled.addListener(() => {
  rescheduleAllAlarms();
});

chrome.runtime.onStartup.addListener(() => {
  rescheduleAllAlarms();
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "RESCHEDULE_ALARMS") {
    rescheduleAllAlarms().then(() => sendResponse({ ok: true }));
    return true;
  }
  if (msg && msg.type === "TEST_NOTIFICATION") {
    showNotification(
      "loop-test-notification",
      "Loop Custom reminder test",
      "Reminders are working! Click to open your habit list."
    );
    sendResponse({ ok: true });
    return false;
  }
  return false;
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (!alarm || !alarm.name) return;

  if (alarm.name === DAILY_ALARM_NAME) {
    showNotification(
      DAILY_ALARM_NAME,
      "Check your habits",
      "Open Loop Custom to log today's habits."
    );
    return;
  }

  if (alarm.name.startsWith(HABIT_ALARM_PREFIX)) {
    const habitUuid = alarm.name.slice(HABIT_ALARM_PREFIX.length);
    const data = await chrome.storage.local.get(["cachedHabits"]);
    const habits = Array.isArray(data.cachedHabits) ? data.cachedHabits : [];
    const habit = habits.find((h) => h.habit_uuid === habitUuid);

    if (!habit) {
      await chrome.alarms.clear(alarm.name);
      return;
    }

    // Check Loop's 7-bit weekday bitmask (Saturday=0, Sunday=1, ..., Friday=6).
    const jsDay = new Date().getDay(); // Sunday=0..Saturday=6
    const loopDayBit = (jsDay + 1) % 7;
    const mask = Number(habit.reminder_days || 0);
    if (mask === 0 || (mask & (1 << loopDayBit)) !== 0) {
      const title = habit.name || "Habit reminder";
      const body = habit.question || "Time to log this habit in Loop Custom.";
      showNotification(alarm.name, title, body);
    }
  }
});

chrome.notifications.onClicked.addListener((notificationId) => {
  chrome.notifications.clear(notificationId);
  chrome.windows.create({
    url: chrome.runtime.getURL("popup.html"),
    type: "popup",
    width: 400,
    height: 600
  });
});

function showNotification(id, title, message) {
  chrome.notifications.create(id, {
    type: "basic",
    iconUrl: "data:image/svg+xml;charset=utf-8," + encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
        <rect width="128" height="128" rx="28" fill="#00897B"/>
        <path d="M36 66l18 18 38-40" fill="none" stroke="#ffffff" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>`
    ),
    title,
    message,
    priority: 1
  });
}

async function rescheduleAllAlarms() {
  const existing = await chrome.alarms.getAll();
  for (const alarm of existing) {
    if (alarm.name === DAILY_ALARM_NAME || alarm.name.startsWith(HABIT_ALARM_PREFIX)) {
      await chrome.alarms.clear(alarm.name);
    }
  }

  const data = await chrome.storage.local.get(["dailyReminder", "cachedHabits"]);

  // Optional single daily reminder time set in the extension popup.
  const daily = data.dailyReminder;
  if (daily && daily.enabled && typeof daily.time === "string") {
    const [hStr, mStr] = daily.time.split(":");
    const hour = parseInt(hStr, 10);
    const minute = parseInt(mStr, 10);
    if (!Number.isNaN(hour) && !Number.isNaN(minute)) {
      chrome.alarms.create(DAILY_ALARM_NAME, {
        when: nextOccurrenceMs(hour, minute),
        periodInMinutes: 24 * 60
      });
    }
  }

  // Per-habit reminders synced from Loop.
  const habits = Array.isArray(data.cachedHabits) ? data.cachedHabits : [];
  for (const habit of habits) {
    if (habit.deleted_at || habit.archived) continue;
    if (habit.reminder_hour === null || habit.reminder_hour === undefined) continue;
    if (habit.reminder_min === null || habit.reminder_min === undefined) continue;
    const hour = Number(habit.reminder_hour);
    const minute = Number(habit.reminder_min);
    if (Number.isNaN(hour) || Number.isNaN(minute)) continue;
    chrome.alarms.create(`${HABIT_ALARM_PREFIX}${habit.habit_uuid}`, {
      when: nextOccurrenceMs(hour, minute),
      periodInMinutes: 24 * 60
    });
  }
}

function nextOccurrenceMs(hour, minute) {
  const now = new Date();
  const target = new Date();
  target.setHours(hour, minute, 0, 0);
  if (target.getTime() <= now.getTime()) {
    target.setDate(target.getDate() + 1);
  }
  return target.getTime();
}
