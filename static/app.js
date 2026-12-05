const page = document.body.dataset.page;
const userSelect = document.querySelector("#user-select");
let currentUser = null;

async function api(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (currentUser) headers["X-User-Id"] = currentUser.id;
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(url, { ...options, headers });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "The request could not be completed.");
  return data;
}

function node(tag, className = "", text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function setMessage(target, message, isError = false) {
  target.textContent = message;
  target.classList.toggle("error-message", isError);
}

function localDate(offset = 0) {
  const day = new Date();
  day.setDate(day.getDate() + offset);
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
}

function formatDate(value) {
  return new Date(`${value}T00:00:00`).toLocaleDateString(undefined, {
    month: "short", day: "numeric", year: "numeric",
  });
}

function setupDateLimits() {
  const start = document.querySelector('[name="start_date"]');
  const end = document.querySelector('[name="end_date"]');
  if (start && end) {
    start.min = localDate(2);
    end.min = start.value || start.min;
    start.onchange = () => { end.min = start.value; };
  }
  const correctionDate = document.querySelector("#correction-date");
  if (correctionDate) {
    correctionDate.max = localDate();
    correctionDate.onchange = loadAttendanceRecord;
    loadAttendanceRecord();
  }
}

async function setupUsers() {
  const users = await api("/users");
  const allowedRole = page;
  const options = users.filter((user) => user.role === allowedRole);
  for (const user of options) {
    const option = document.createElement("option");
    option.value = user.id;
    option.textContent = user.name;
    userSelect.append(option);
  }
  userSelect.addEventListener("change", () => {
    currentUser = options.find((user) => user.id === Number(userSelect.value));
    document.querySelector("#leave-form")?.reset();
    document.querySelector("#correction-form")?.reset();
    document.querySelector("#leave-message")?.replaceChildren();
    document.querySelector("#correction-message")?.replaceChildren();
    setupDateLimits();
    refresh();
  });
  currentUser = options[0];
  if (!currentUser) throw new Error("No matching demo users found. Run the seed script.");
  setupDateLimits();
  await refresh();
}

async function refresh() {
  if (!currentUser) return;
  try {
    const [dashboard, calendar, activity] = await Promise.all([
      api(`/dashboard?user_id=${currentUser.id}`),
      api(`/team/calendar?user_id=${currentUser.id}`),
      api(`/activity?user_id=${currentUser.id}`),
    ]);
    renderSummary(dashboard);
    renderCalendar(calendar);
    renderActivity(activity);
    if (page === "employee") {
      await refreshEmployee();
    } else {
      await refreshManager();
      if (page === "admin") renderAdminUsers(await api("/admin/users"));
    }
    document.querySelector("#page-message").hidden = true;
  } catch (error) {
    const message = document.querySelector("#page-message");
    setMessage(message, error.message, true);
    message.hidden = false;
  }
}

function renderSummary(data) {
  const cards = document.querySelector("#summary-cards");
  cards.replaceChildren();
  const values = data.role === "employee"
    ? [
      ["◷", "Leave remaining", data.remaining_days, "days available"],
      ["↗", "Leave requests", data.pending_leave_requests, "awaiting a decision"],
      ["✓", "Attendance fixes", data.pending_attendance_corrections, "awaiting a decision"],
    ]
    : data.role === "manager"
      ? [
      ["↗", "Leave requests", data.pending_leave_requests, "need your review"],
      ["✓", "Attendance fixes", data.pending_attendance_corrections, "need your review"],
      ["◎", "Team out today", data.team_members_off_today, `of ${data.team_members} team members`],
      ]
      : [
        ["↗", "Leave requests", data.pending_leave_requests, "across all teams"],
        ["✓", "Attendance fixes", data.pending_attendance_corrections, "across all teams"],
        ["◎", "Active accounts", data.active_accounts, `${data.team_members_off_today} team member(s) out today`],
      ];
  for (const [icon, label, value, note] of values) {
    const card = node("article", "stat-card");
    card.append(node("span", "stat-icon", icon));
    const content = node("div", "stat-content");
    content.append(node("span", "stat-label", label));
    content.append(node("strong", "stat-value", value));
    content.append(node("span", "stat-note", note));
    card.append(content);
    cards.append(card);
  }
}

function renderCalendar(entries) {
  const list = document.querySelector("#team-calendar");
  list.replaceChildren();
  if (!entries.length) {
    list.append(node("p", "empty-state", "No upcoming approved leave."));
    return;
  }
  for (const entry of entries) {
    const item = node("div", "simple-list-item");
    const dateText = entry.start_date === entry.end_date
      ? formatDate(entry.start_date)
      : `${formatDate(entry.start_date)} – ${formatDate(entry.end_date)}`;
    item.append(node("span", "list-icon", "↗"));
    const details = node("div", "list-details");
    details.append(node("strong", "", entry.name));
    const team = page === "admin" ? `${entry.team} · ` : "";
    details.append(node("span", "", `${team}${dateText} · ${entry.days} day(s)`));
    item.append(details);
    list.append(item);
  }
}

function renderActivity(entries) {
  const list = document.querySelector("#activity-list");
  list.replaceChildren();
  if (!entries.length) {
    list.append(node("p", "empty-state", "New requests and decisions will appear here."));
    return;
  }
  for (const entry of entries) {
    const item = node("div", "activity-item");
    item.append(node("span", "activity-dot"));
    const details = node("div", "activity-details");
    details.append(node("p", "", entry.summary));
    details.append(node("span", "", `${entry.actor_name} · ${formatTimestamp(entry.created_at)}`));
    item.append(details);
    list.append(item);
  }
}

function formatTimestamp(value) {
  const parsed = new Date(`${value.replace(" ", "T")}Z`);
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

async function refreshEmployee() {
  const [leaves, corrections] = await Promise.all([
    api(`/leave-requests?user_id=${currentUser.id}`),
    api(`/attendance-corrections?user_id=${currentUser.id}`),
  ]);
  renderLeaveHistory(leaves, document.querySelector("#leave-list"));
  renderCorrectionHistory(corrections, document.querySelector("#correction-list"));
  await loadAttendanceRecord();
}

async function loadAttendanceRecord() {
  const dateInput = document.querySelector("#correction-date");
  if (!dateInput) return;
  const clockIn = document.querySelector("#current-clock-in");
  const clockOut = document.querySelector("#current-clock-out");
  const note = document.querySelector("#current-record-note");
  if (!dateInput.value || !currentUser) {
    clockIn.textContent = "Choose a date";
    clockOut.textContent = "Choose a date";
    note.textContent = "Choose a work date to load the recorded times.";
    note.classList.remove("error-message");
    return;
  }
  try {
    const record = await api(
      `/attendance-record?user_id=${currentUser.id}&work_date=${dateInput.value}`,
    );
    clockIn.textContent = record.recorded_clock_in || "No entry";
    clockOut.textContent = record.recorded_clock_out || "No entry";
    note.textContent = record.recorded_clock_in || record.recorded_clock_out
      ? "Only enter times that need correcting."
      : "No existing entry found; enter the missing time.";
    note.classList.remove("error-message");
  } catch (error) {
    note.textContent = error.message;
    note.classList.add("error-message");
  }
}

function renderLeaveHistory(requests, target) {
  target.replaceChildren();
  if (!requests.length) {
    target.append(node("p", "empty-state", "No leave requests yet. Your requests will show here."));
    return;
  }
  for (const request of requests) {
    const card = node("article", "history-card");
    const top = node("div", "card-topline");
    top.append(
      node("strong", "", `${formatDate(request.start_date)} – ${formatDate(request.end_date)}`),
      node("span", `status status-${request.status}`, request.status),
    );
    card.append(top);
    card.append(node("p", "card-subtitle", `${request.days} day(s) · ${request.reason}`));
    if (request.ai_recommendation) {
      card.append(node(
        "p", "ai-note",
        `AI recommends ${request.ai_recommendation}. ${request.ai_explanation}`,
      ));
    }
    if (request.manager_comment) {
      card.append(node("p", "manager-note", `Manager note: ${request.manager_comment}`));
    }
    target.append(card);
  }
}

function timeText(value) {
  return value || "Not recorded";
}

function requestedTimeText(value, recordedValue) {
  return value && value !== recordedValue ? value : "No change";
}

function renderCorrectionHistory(requests, target) {
  target.replaceChildren();
  if (!requests.length) {
    target.append(node("p", "empty-state", "No attendance corrections yet."));
    return;
  }
  for (const request of requests) {
    const card = node("article", "history-card");
    const top = node("div", "card-topline");
    top.append(
      node("strong", "", formatDate(request.correction_date)),
      node("span", `status status-${request.status}`, request.status),
    );
    card.append(top);
    card.append(node(
      "p", "card-subtitle",
      `Clock-in ${timeText(request.recorded_clock_in)} → ${requestedTimeText(request.requested_clock_in, request.recorded_clock_in)} · Clock-out ${timeText(request.recorded_clock_out)} → ${requestedTimeText(request.requested_clock_out, request.recorded_clock_out)}`,
    ));
    card.append(node("p", "card-subtitle", request.reason));
    if (request.manager_comment) {
      card.append(node("p", "manager-note", `Manager note: ${request.manager_comment}`));
    }
    target.append(card);
  }
}

function requestDecisionControls(id, kind) {
  const controls = node("div", "decision-controls");
  const comment = document.createElement("input");
  comment.className = "decision-comment";
  comment.maxLength = 300;
  comment.required = true;
  comment.placeholder = "Short decision reason";
  comment.setAttribute("aria-label", "Decision reason");
  const actions = node("div", "decision-actions");
  for (const decision of ["approve", "reject"]) {
    const button = node("button", decision === "reject" ? "button-danger" : "", decision);
    button.type = "button";
    button.addEventListener("click", () => decide(id, kind, decision, comment, button));
    actions.append(button);
  }
  controls.append(comment, actions);
  return controls;
}

async function refreshManager() {
  const [leaves, corrections] = await Promise.all([
    api(`/manager/requests?manager_id=${currentUser.id}`),
    api(`/manager/attendance-corrections?manager_id=${currentUser.id}`),
  ]);
  renderManagerLeaves(leaves);
  renderManagerCorrections(corrections);
}

function renderManagerLeaves(requests) {
  const target = document.querySelector("#manager-requests");
  target.replaceChildren();
  document.querySelector("#leave-count").textContent = requests.length;
  if (!requests.length) {
    target.append(node("p", "empty-state", "You’re all caught up. No leave requests need review."));
    return;
  }
  for (const request of requests) {
    const card = node("article", "review-card");
    const top = node("div", "card-topline");
    top.append(node("strong", "", request.employee_name));
    top.append(node("span", "request-days", `${request.days} day(s)`));
    card.append(top);
    card.append(node("p", "card-subtitle", `${formatDate(request.start_date)} – ${formatDate(request.end_date)} · ${request.remaining_days} days remaining`));
    card.append(node("p", "request-reason", request.reason));
    const rec = node("div", "recommendation-box");
    rec.append(node("span", `recommendation recommendation-${request.ai_recommendation}`, `AI: ${request.ai_recommendation}`));
    rec.append(node("p", "", request.ai_explanation));
    if (request.conflicts.length) {
      rec.append(node("p", "conflict-note", request.conflicts.join(" ")));
    } else {
      rec.append(node("p", "clear-note", "No approved-leave clashes found."));
    }
    const steps = node("button", "text-button", "View AI checks");
    steps.type = "button";
    steps.addEventListener("click", () => viewAgentSteps(request.id));
    rec.append(steps);
    card.append(rec, requestDecisionControls(request.id, "leave"));
    target.append(card);
  }
}

function renderManagerCorrections(requests) {
  const target = document.querySelector("#manager-corrections");
  target.replaceChildren();
  document.querySelector("#correction-count").textContent = requests.length;
  if (!requests.length) {
    target.append(node("p", "empty-state", "No attendance corrections need review."));
    return;
  }
  for (const request of requests) {
    const card = node("article", "review-card");
    const top = node("div", "card-topline");
    top.append(node("strong", "", request.employee_name));
    top.append(node("span", "request-days", formatDate(request.correction_date)));
    card.append(top);
    card.append(node("p", "request-reason", request.reason));
    card.append(node(
      "p", "time-comparison",
      `In: ${timeText(request.recorded_clock_in)} → ${requestedTimeText(request.requested_clock_in, request.recorded_clock_in)} · Out: ${timeText(request.recorded_clock_out)} → ${requestedTimeText(request.requested_clock_out, request.recorded_clock_out)}`,
    ));
    card.append(requestDecisionControls(request.id, "attendance"));
    target.append(card);
  }
}

function fillManagerSelect(select, managers, selectedId = null) {
  select.replaceChildren();
  for (const manager of managers) {
    if (!manager.is_active) continue;
    const option = document.createElement("option");
    option.value = manager.id;
    option.textContent = `${manager.name} · ${manager.team}`;
    select.append(option);
  }
  if (selectedId) select.value = String(selectedId);
}

function renderAdminUsers(users) {
  const list = document.querySelector("#admin-users");
  if (!list) return;
  list.replaceChildren();
  const managers = users.filter((user) => user.role === "manager" && user.is_active);
  const createRole = document.querySelector("#create-role");
  const createManagerField = document.querySelector("#create-manager-field");
  const createBalanceField = document.querySelector("#create-balance-field");
  const createManager = document.querySelector("#create-manager");
  fillManagerSelect(createManager, managers);
  function updateCreateFields() {
    const employee = createRole.value === "employee";
    createManagerField.hidden = !employee;
    createBalanceField.hidden = !employee;
    createManager.required = employee;
  }
  createRole.onchange = updateCreateFields;
  updateCreateFields();

  if (!users.length) {
    list.append(node("p", "empty-state", "No employee or manager accounts yet."));
    return;
  }
  for (const user of users) {
    const card = node("article", "account-card");
    const heading = node("div", "account-heading");
    const identity = node("div", "");
    identity.append(node("strong", "", user.name));
    identity.append(node("span", "role-label", `${user.role} · ${user.team}`));
    heading.append(identity);
    heading.append(node(
      "span",
      `status ${user.is_active ? "status-approved" : "status-rejected"}`,
      user.is_active ? "Active" : "Inactive",
    ));

    const form = node("form", "account-edit-form");
    form.dataset.userId = user.id;
    form.dataset.role = user.role;
    const nameLabel = node("label", "", "Name");
    const nameInput = document.createElement("input");
    nameInput.name = "name";
    nameInput.required = true;
    nameInput.maxLength = 100;
    nameInput.value = user.name;
    nameLabel.append(nameInput);
    const teamLabel = node("label", "", "Team");
    const teamInput = document.createElement("input");
    teamInput.name = "team";
    teamInput.required = true;
    teamInput.maxLength = 100;
    teamInput.value = user.team;
    teamLabel.append(teamInput);
    form.append(nameLabel, teamLabel);

    if (user.role === "employee") {
      const managerLabel = node("label", "", "Manager");
      const managerSelect = document.createElement("select");
      managerSelect.name = "manager_id";
      managerSelect.required = true;
      fillManagerSelect(managerSelect, managers, user.manager_id);
      managerLabel.append(managerSelect);
      const balanceLabel = node("label", "", "Total leave days");
      const balanceInput = document.createElement("input");
      balanceInput.name = "total_days";
      balanceInput.type = "number";
      balanceInput.min = "0";
      balanceInput.max = "365";
      balanceInput.value = user.total_days;
      balanceInput.required = true;
      balanceLabel.append(balanceInput);
      form.append(managerLabel, balanceLabel);
    }

    const save = node("button", "account-save", "Save changes");
    save.type = "submit";
    form.append(save);
    form.addEventListener("submit", saveAccount);

    const actions = node("div", "account-actions");
    const toggle = node(
      "button", "button-secondary",
      user.is_active ? "Deactivate" : "Reactivate",
    );
    toggle.type = "button";
    toggle.addEventListener("click", () => changeAccountStatus(user));
    const remove = node("button", "button-danger", "Delete");
    remove.type = "button";
    remove.addEventListener("click", () => removeAccount(user));
    actions.append(toggle, remove);
    card.append(heading, form, actions);
    list.append(card);
  }
}

async function saveAccount(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const role = form.dataset.role;
  try {
    await api(`/admin/users/${form.dataset.userId}`, {
      method: "PUT",
      body: JSON.stringify({
        name: data.get("name"),
        team: data.get("team"),
        manager_id: role === "employee" ? Number(data.get("manager_id")) : null,
        total_days: role === "employee" ? Number(data.get("total_days")) : null,
      }),
    });
    await refresh();
    setAccountMessage("Account updated.");
  } catch (error) {
    setAccountMessage(error.message, true);
  }
}

async function changeAccountStatus(user) {
  try {
    await api(`/admin/users/${user.id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ is_active: !user.is_active }),
    });
    await refresh();
    setAccountMessage(user.is_active ? "Account deactivated; its records are preserved." : "Account reactivated.");
  } catch (error) {
    setAccountMessage(error.message, true);
  }
}

async function removeAccount(user) {
  if (!window.confirm(`Permanently delete ${user.name}? Accounts with history can only be deactivated.`)) {
    return;
  }
  try {
    await api(`/admin/users/${user.id}`, { method: "DELETE" });
    await refresh();
    setAccountMessage("Account deleted.");
  } catch (error) {
    setAccountMessage(error.message, true);
  }
}

function setAccountMessage(message, isError = false) {
  const target = document.querySelector("#account-message");
  if (!target) return;
  setMessage(target, message, isError);
}

async function decide(id, kind, decision, comment, button) {
  if (!comment.value.trim()) {
    comment.setCustomValidity("Add a short reason for this decision.");
    comment.reportValidity();
    comment.addEventListener("input", () => comment.setCustomValidity(""), { once: true });
    return;
  }
  button.disabled = true;
  const path = kind === "leave"
    ? `/leave-requests/${id}/decision`
    : `/attendance-corrections/${id}/decision`;
  try {
    await api(path, {
      method: "POST",
      body: JSON.stringify({
        manager_id: currentUser.id,
        decision,
        comment: comment.value.trim(),
      }),
    });
    await refresh();
    setMessage(document.querySelector("#page-message"), "Decision saved and activity updated.");
    document.querySelector("#page-message").hidden = false;
  } catch (error) {
    button.disabled = false;
    const message = document.querySelector("#page-message");
    setMessage(message, error.message, true);
    message.hidden = false;
  }
}

async function viewAgentSteps(requestId) {
  const dialog = document.querySelector("#agent-dialog");
  const list = document.querySelector("#agent-logs");
  list.replaceChildren();
  try {
    const logs = await api(`/agent-logs/${requestId}`);
    for (const log of logs) {
      const item = node("li", "log-item");
      item.append(node("strong", "", log.tool_name));
      item.append(node("pre", "", JSON.stringify(JSON.parse(log.tool_result), null, 2)));
      list.append(item);
    }
    if (!logs.length) list.append(node("li", "empty-state", "No AI tool steps recorded."));
    dialog.showModal();
  } catch (error) {
    list.append(node("li", "error-message", error.message));
    dialog.showModal();
  }
}

document.querySelector("#close-agent-dialog")?.addEventListener("click", () => {
  document.querySelector("#agent-dialog").close();
});

document.querySelector("#leave-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  const message = document.querySelector("#leave-message");
  const data = new FormData(form);
  button.disabled = true;
  setMessage(message, "Checking balance, rules, and team calendar…");
  try {
    const result = await api("/leave-requests", {
      method: "POST",
      body: JSON.stringify({
        user_id: currentUser.id,
        start_date: data.get("start_date"),
        end_date: data.get("end_date"),
        reason: data.get("reason"),
      }),
    });
    setMessage(message, `Request sent. AI recommends ${result.recommendation}; your manager decides.`);
    form.reset();
    setupDateLimits();
    await refresh();
  } catch (error) {
    setMessage(message, error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#correction-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  const message = document.querySelector("#correction-message");
  const data = new FormData(form);
  const optionalTime = (name) => data.get(name) || null;
  button.disabled = true;
  setMessage(message, "Sending correction to your manager…");
  try {
    await api("/attendance-corrections", {
      method: "POST",
      body: JSON.stringify({
        user_id: currentUser.id,
        correction_date: data.get("correction_date"),
        requested_clock_in: optionalTime("requested_clock_in"),
        requested_clock_out: optionalTime("requested_clock_out"),
        reason: data.get("reason"),
      }),
    });
    setMessage(message, "Correction sent. Your manager will review it.");
    form.reset();
    setupDateLimits();
    await refresh();
  } catch (error) {
    setMessage(message, error.message, true);
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#create-user-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const role = data.get("role");
  const submitButton = form.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  try {
    await api("/admin/users", {
      method: "POST",
      body: JSON.stringify({
        name: data.get("name"),
        role,
        team: data.get("team"),
        manager_id: role === "employee" ? Number(data.get("manager_id")) : null,
        total_days: role === "employee" ? Number(data.get("total_days")) : null,
      }),
    });
    form.reset();
    document.querySelector("#create-role").dispatchEvent(new Event("change"));
    await refresh();
    setAccountMessage("Account created.");
  } catch (error) {
    setAccountMessage(error.message, true);
  } finally {
    submitButton.disabled = false;
  }
});

setupUsers().catch((error) => {
  const message = document.querySelector("#page-message");
  setMessage(message, error.message, true);
  message.hidden = false;
});
