// Loop Custom Chrome Extension — talks directly to Supabase using the public publishable key.
// Never uses a service_role/secret key and never uploads YES_AUTO (value = 1).

const ENTRY_UNKNOWN = -1;
const ENTRY_NO = 0;
const ENTRY_YES_AUTO = 1;
const ENTRY_YES_MANUAL = 2;
const ENTRY_SKIP = 3;

const PALETTE_COLORS = [
  "#D32F2F", "#E64A19", "#F57C00", "#FF8F00", "#F9A825",
  "#AFB42B", "#7CB342", "#388E3C", "#00897B", "#00ACC1",
  "#039BE5", "#1976D2", "#303F9F", "#5E35B1", "#8E24AA",
  "#D81B60", "#5D4037", "#303030", "#757575", "#aaaaaa"
];

let state = {
  config: null,
  session: null,
  selectedDate: todayIsoDate(),
  habits: [],
  entriesByHabit: new Map()
};

const el = {
  loginView: document.getElementById("login-view"),
  habitsView: document.getElementById("habits-view"),
  topbarActions: document.getElementById("topbar-actions"),
  statusBar: document.getElementById("status-bar"),
  inputUrl: document.getElementById("input-url"),
  inputKey: document.getElementById("input-key"),
  inputEmail: document.getElementById("input-email"),
  inputPassword: document.getElementById("input-password"),
  btnSignin: document.getElementById("btn-signin"),
  btnRefresh: document.getElementById("btn-refresh"),
  btnReminders: document.getElementById("btn-reminders"),
  btnSignout: document.getElementById("btn-signout"),
  inputDate: document.getElementById("input-date"),
  btnPrevDay: document.getElementById("btn-prev-day"),
  btnNextDay: document.getElementById("btn-next-day"),
  btnToday: document.getElementById("btn-today"),
  remindersPanel: document.getElementById("reminders-panel"),
  chkDailyReminder: document.getElementById("chk-daily-reminder"),
  inputReminderTime: document.getElementById("input-reminder-time"),
  btnSaveReminder: document.getElementById("btn-save-reminder"),
  btnTestNotification: document.getElementById("btn-test-notification"),
  habitsList: document.getElementById("habits-list")
};

init();

async function init() {
  el.inputDate.value = state.selectedDate;
  wireEvents();

  const stored = await chrome.storage.local.get(["config", "session", "dailyReminder"]);
  if (stored.config) {
    state.config = stored.config;
    el.inputUrl.value = stored.config.url || "";
    el.inputKey.value = stored.config.key || "";
  }
  if (stored.dailyReminder) {
    el.chkDailyReminder.checked = Boolean(stored.dailyReminder.enabled);
    if (stored.dailyReminder.time) {
      el.inputReminderTime.value = stored.dailyReminder.time;
    }
  }
  if (stored.session && state.config) {
    state.session = stored.session;
    el.inputEmail.value = stored.session.email || "";
    showHabitsView();
    await loadHabitsAndEntries();
  } else {
    showLoginView();
  }
}

function wireEvents() {
  el.btnSignin.addEventListener("click", handleSignIn);
  el.btnSignout.addEventListener("click", handleSignOut);
  el.btnRefresh.addEventListener("click", () => loadHabitsAndEntries());
  el.btnReminders.addEventListener("click", () => {
    el.remindersPanel.classList.toggle("hidden");
  });
  el.btnSaveReminder.addEventListener("click", handleSaveReminder);
  el.btnTestNotification.addEventListener("click", () => {
    chrome.runtime.sendMessage({ type: "TEST_NOTIFICATION" });
    setStatus("Test notification sent.");
  });
  el.inputDate.addEventListener("change", () => {
    if (el.inputDate.value) {
      state.selectedDate = el.inputDate.value;
      loadEntriesForDate();
    }
  });
  el.btnPrevDay.addEventListener("click", () => shiftDate(-1));
  el.btnNextDay.addEventListener("click", () => shiftDate(1));
  el.btnToday.addEventListener("click", () => {
    state.selectedDate = todayIsoDate();
    el.inputDate.value = state.selectedDate;
    loadEntriesForDate();
  });
}

function showLoginView() {
  el.loginView.classList.remove("hidden");
  el.habitsView.classList.add("hidden");
  el.topbarActions.classList.add("hidden");
}

function showHabitsView() {
  el.loginView.classList.add("hidden");
  el.habitsView.classList.remove("hidden");
  el.topbarActions.classList.remove("hidden");
}

function setStatus(msg, isError = false) {
  if (!msg) {
    el.statusBar.classList.add("hidden");
    return;
  }
  el.statusBar.textContent = msg;
  el.statusBar.classList.toggle("error", isError);
  el.statusBar.classList.remove("hidden");
}

async function handleSignIn() {
  const url = el.inputUrl.value.trim().replace(/\/+$/, "");
  const key = el.inputKey.value.trim();
  const email = el.inputEmail.value.trim();
  const password = el.inputPassword.value;

  if (!url || !key || !email || !password) {
    setStatus("Fill in URL, publishable key, email, and password.", true);
    return;
  }

  el.btnSignin.disabled = true;
  setStatus("Signing in...");
  try {
    const res = await fetch(`${url}/auth/v1/token?grant_type=password`, {
      method: "POST",
      headers: {
        apikey: key,
        "Content-Type": "application/json"
      },
      body: JSON.stringify({ email, password })
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.msg || data.error_description || data.message || `Error ${res.status}`);
    }
    state.config = { url, key };
    state.session = {
      email: (data.user && data.user.email) || email,
      userId: data.user && data.user.id,
      accessToken: data.access_token,
      refreshToken: data.refresh_token,
      expiresAtMs: Date.now() + (Number(data.expires_in || 3600) * 1000)
    };
    el.inputPassword.value = "";
    await chrome.storage.local.set({ config: state.config, session: state.session });
    showHabitsView();
    await loadHabitsAndEntries();
  } catch (err) {
    setStatus(err.message || "Sign-in failed.", true);
  } finally {
    el.btnSignin.disabled = false;
  }
}

async function handleSignOut() {
  await chrome.storage.local.remove(["session", "cachedHabits"]);
  state.session = null;
  state.habits = [];
  state.entriesByHabit.clear();
  chrome.runtime.sendMessage({ type: "RESCHEDULE_ALARMS" });
  setStatus("Signed out.");
  showLoginView();
}

async function handleSaveReminder() {
  const dailyReminder = {
    enabled: el.chkDailyReminder.checked,
    time: el.inputReminderTime.value || "20:00"
  };
  await chrome.storage.local.set({ dailyReminder });
  chrome.runtime.sendMessage({ type: "RESCHEDULE_ALARMS" });
  setStatus(dailyReminder.enabled ? `Daily reminder set for ${dailyReminder.time}.` : "Daily reminder turned off.");
}

async function ensureAccessToken() {
  if (!state.session || !state.config) {
    throw new Error("Please sign in.");
  }
  if (Date.now() < state.session.expiresAtMs - 60_000) {
    return state.session.accessToken;
  }
  const res = await fetch(`${state.config.url}/auth/v1/token?grant_type=refresh_token`, {
    method: "POST",
    headers: {
      apikey: state.config.key,
      "Content-Type": "application/json"
    },
    body: JSON.stringify({ refresh_token: state.session.refreshToken })
  });
  const data = await res.json();
  if (!res.ok) {
    await handleSignOut();
    throw new Error("Session expired. Please sign in again.");
  }
  state.session = {
    ...state.session,
    accessToken: data.access_token,
    refreshToken: data.refresh_token,
    expiresAtMs: Date.now() + (Number(data.expires_in || 3600) * 1000)
  };
  await chrome.storage.local.set({ session: state.session });
  return state.session.accessToken;
}

async function apiFetch(path, options = {}) {
  const token = await ensureAccessToken();
  const res = await fetch(`${state.config.url}${path}`, {
    ...options,
    headers: {
      apikey: state.config.key,
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  });
  if (!res.ok) {
    let msg = `Server error (${res.status})`;
    try {
      const err = await res.json();
      msg = err.message || err.msg || msg;
    } catch (_) {}
    throw new Error(msg);
  }
  const text = await res.text();
  return text ? JSON.parse(text) : null;
}

async function loadHabitsAndEntries() {
  setStatus("Loading habits...");
  try {
    const habits = await apiFetch(
      "/rest/v1/habits?select=*&deleted_at=is.null&archived=is.false&order=position.asc"
    );
    state.habits = Array.isArray(habits) ? habits : [];
    await chrome.storage.local.set({ cachedHabits: state.habits });
    chrome.runtime.sendMessage({ type: "RESCHEDULE_ALARMS" });
    await loadEntriesForDate();
  } catch (err) {
    setStatus(err.message || "Could not load habits.", true);
  }
}

async function loadEntriesForDate() {
  try {
    const rows = await apiFetch(
      `/rest/v1/entries?select=*&entry_date=eq.${encodeURIComponent(state.selectedDate)}&deleted_at=is.null`
    );
    state.entriesByHabit.clear();
    if (Array.isArray(rows)) {
      for (const r of rows) {
        if (r.value === ENTRY_YES_AUTO) continue;
        state.entriesByHabit.set(r.habit_uuid, r);
      }
    }
    renderHabits();
    setStatus(`${state.habits.length} habits • ${state.selectedDate}`);
  } catch (err) {
    setStatus(err.message || "Could not load entries.", true);
  }
}

async function saveEntry(habitUuid, value, notes) {
  if (value === ENTRY_YES_AUTO) {
    setStatus("Auto-calculated YES_AUTO entries are not allowed.", true);
    return;
  }
  const editedAt = new Date().toISOString();
  const payload = {
    user_id: state.session.userId,
    habit_uuid: habitUuid,
    entry_date: state.selectedDate,
    value,
    notes: notes || "",
    client_updated_at: editedAt,
    deleted_at: null
  };
  try {
    setStatus("Saving...");
    await apiFetch("/rest/v1/entries?on_conflict=user_id,habit_uuid,entry_date", {
      method: "POST",
      headers: { Prefer: "resolution=merge-duplicates,return=minimal" },
      body: JSON.stringify(payload)
    });
    state.entriesByHabit.set(habitUuid, payload);
    renderHabits();
    setStatus(`Saved at ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`);
  } catch (err) {
    setStatus(err.message || "Failed to save.", true);
  }
}

function renderHabits() {
  el.habitsList.innerHTML = "";
  if (state.habits.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No active habits yet. Sync from Loop Custom or unarchive a habit.";
    el.habitsList.appendChild(empty);
    return;
  }

  for (const habit of state.habits) {
    const entry = state.entriesByHabit.get(habit.habit_uuid);
    const currentValue = entry ? Number(entry.value) : ENTRY_UNKNOWN;
    const currentNotes = entry ? (entry.notes || "") : "";
    const colorHex = PALETTE_COLORS[Math.max(0, Math.min(19, Number(habit.color ?? 8)))];

    const card = document.createElement("div");
    card.className = "habit-card";
    card.style.borderLeftColor = colorHex;

    const titleRow = document.createElement("div");
    titleRow.className = "habit-title";
    const nameEl = document.createElement("span");
    nameEl.className = "habit-name";
    nameEl.textContent = habit.name || "(Untitled)";
    const metaEl = document.createElement("span");
    metaEl.className = "habit-meta";
    metaEl.textContent = formatMeta(habit);
    titleRow.appendChild(nameEl);
    titleRow.appendChild(metaEl);
    card.appendChild(titleRow);

    const noteInput = document.createElement("input");
    noteInput.type = "text";
    noteInput.placeholder = "Note (optional)";
    noteInput.value = currentNotes;

    if (Number(habit.type) === 1) {
      // Numerical habit: Loop stores value * 1000.
      const numRow = document.createElement("div");
      numRow.className = "num-row";

      const numInput = document.createElement("input");
      numInput.type = "number";
      numInput.step = "any";
      numInput.placeholder = habit.unit ? `Value (${habit.unit})` : "Value";
      if (currentValue !== ENTRY_UNKNOWN && currentValue !== ENTRY_SKIP) {
        numInput.value = String(currentValue / 1000);
      }

      const saveNumBtn = document.createElement("button");
      saveNumBtn.className = "chip-btn";
      saveNumBtn.textContent = "Save";
      saveNumBtn.addEventListener("click", () => {
        const parsed = parseFloat(numInput.value);
        if (Number.isNaN(parsed)) {
          saveEntry(habit.habit_uuid, ENTRY_UNKNOWN, noteInput.value);
        } else {
          saveEntry(habit.habit_uuid, Math.round(parsed * 1000), noteInput.value);
        }
      });

      const skipBtn = document.createElement("button");
      skipBtn.className = `state-btn skip${currentValue === ENTRY_SKIP ? " active" : ""}`;
      skipBtn.style.flex = "0 0 auto";
      skipBtn.textContent = "Skip";
      skipBtn.addEventListener("click", () => {
        saveEntry(habit.habit_uuid, ENTRY_SKIP, noteInput.value);
      });

      numRow.appendChild(numInput);
      numRow.appendChild(saveNumBtn);
      numRow.appendChild(skipBtn);
      card.appendChild(numRow);
    } else {
      // Yes/No habit
      const group = document.createElement("div");
      group.className = "btn-group";
      const options = [
        { label: "Yes", val: ENTRY_YES_MANUAL, cls: "yes" },
        { label: "Skip", val: ENTRY_SKIP, cls: "skip" },
        { label: "No", val: ENTRY_NO, cls: "no" },
        { label: "Clear", val: ENTRY_UNKNOWN, cls: "unmarked" }
      ];
      for (const opt of options) {
        const btn = document.createElement("button");
        btn.className = `state-btn ${opt.cls}${currentValue === opt.val ? " active" : ""}`;
        btn.textContent = opt.label;
        btn.addEventListener("click", () => {
          saveEntry(habit.habit_uuid, opt.val, noteInput.value);
        });
        group.appendChild(btn);
      }
      card.appendChild(group);
    }

    const noteRow = document.createElement("div");
    noteRow.className = "note-row";
    const saveNoteBtn = document.createElement("button");
    saveNoteBtn.className = "chip-btn";
    saveNoteBtn.textContent = "Save note";
    saveNoteBtn.addEventListener("click", () => {
      saveEntry(habit.habit_uuid, currentValue, noteInput.value);
    });
    noteRow.appendChild(noteInput);
    noteRow.appendChild(saveNoteBtn);
    card.appendChild(noteRow);

    el.habitsList.appendChild(card);
  }
}

function formatMeta(habit) {
  if (Number(habit.type) === 1) {
    const unit = habit.unit ? ` ${habit.unit}` : "";
    const prefix = Number(habit.target_type) === 1 ? "≤" : "≥";
    return `${prefix} ${habit.target_value}${unit}`;
  }
  if (habit.freq_num === 1 && habit.freq_den === 1) return "Daily";
  return `${habit.freq_num}/${habit.freq_den} days`;
}

function todayIsoDate() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function shiftDate(deltaDays) {
  const [y, m, d] = state.selectedDate.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  dt.setDate(dt.getDate() + deltaDays);
  state.selectedDate = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
  el.inputDate.value = state.selectedDate;
  loadEntriesForDate();
}
