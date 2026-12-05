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

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function showError(target, error) {
  target.replaceChildren(node("p", "muted", error.message));
}

async function setupUsers() {
  const users = await api("/users");
  const allowedRole = page === "employee" ? "employee" : "manager";
  for (const user of users.filter((item) => item.role === allowedRole)) {
    const option = document.createElement("option");
    option.value = user.id;
    option.textContent = user.name;
    userSelect.append(option);
  }
  userSelect.addEventListener("change", () => {
    currentUser = users.find((item) => item.id === Number(userSelect.value));
    refresh();
  });
  currentUser = users.find((item) => item.id === Number(userSelect.value));
  await refresh();
}

async function refresh() {
  if (!currentUser) return;
  if (page === "employee") await refreshEmployee();
  else await refreshManager();
}

async function refreshEmployee() {
  try {
    const [balance, requests] = await Promise.all([
      api(`/balance/${currentUser.id}`),
      api(`/leave-requests?user_id=${currentUser.id}`),
    ]);
    document.querySelector("#remaining").textContent = balance.remaining_days;
    document.querySelector("#used").textContent = `${balance.used_days} used`;
    document.querySelector("#total").textContent = `${balance.total_days} total`;
    renderEmployeeRequests(requests);
  } catch (error) {
    showError(document.querySelector("#request-list"), error);
  }
}

function renderEmployeeRequests(requests) {
  const list = document.querySelector("#request-list");
  list.replaceChildren();
  if (requests.length === 0) {
    list.append(node("p", "muted", "No leave requests yet."));
    return;
  }
  for (const request of requests) {
    const card = node("article", "request-card");
    const top = node("div", "request-top");
    top.append(
      node("span", "request-date", `${request.start_date} – ${request.end_date} · ${request.days} day(s)`),
      node("span", `status ${request.status}`, request.status),
    );
    card.append(top);
    card.append(node("p", "", request.reason));
    if (request.ai_recommendation) {
      card.append(node("p", "explanation", `AI recommends ${request.ai_recommendation}: ${request.ai_explanation}`));
    }
    if (request.manager_comment) card.append(node("p", "explanation", `Manager: ${request.manager_comment}`));
    list.append(card);
  }
}

document.querySelector("#leave-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector("button");
  const message = document.querySelector("#form-message");
  const formData = new FormData(form);
  button.disabled = true;
  message.textContent = "Checking the rules and team calendar…";
  try {
    const result = await api("/leave-requests", {
      method: "POST",
      body: JSON.stringify({
        user_id: currentUser.id,
        start_date: formData.get("start_date"),
        end_date: formData.get("end_date"),
        reason: formData.get("reason"),
      }),
    });
    message.textContent = `Request sent. AI recommends ${result.recommendation}. Your manager will make the final decision.`;
    form.reset();
    await refreshEmployee();
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

async function refreshManager() {
  const tableWrap = document.querySelector("#manager-requests");
  try {
    const requests = await api(`/manager/requests?manager_id=${currentUser.id}`);
    renderManagerRequests(requests);
  } catch (error) {
    showError(tableWrap, error);
  }
}

function renderManagerRequests(requests) {
  const wrap = document.querySelector("#manager-requests");
  wrap.replaceChildren();
  if (requests.length === 0) {
    wrap.append(node("p", "muted", "There are no pending requests."));
    return;
  }
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const headerRow = document.createElement("tr");
  for (const title of ["Employee", "Dates", "Reason", "Balance", "Team conflicts", "AI recommendation", "Decision"]) {
    headerRow.append(node("th", "", title));
  }
  head.append(headerRow);
  table.append(head);
  const body = document.createElement("tbody");
  for (const request of requests) {
    const row = document.createElement("tr");
    row.append(node("td", "", request.employee_name));
    row.append(node("td", "", `${request.start_date} – ${request.end_date} (${request.days}d)`));
    row.append(node("td", "", request.reason));
    row.append(node("td", "", `${request.remaining_days} days remaining`));
    row.append(node("td", "", request.conflicts.length ? request.conflicts.join(" ") : "No clashes"));
    const recommendationCell = document.createElement("td");
    recommendationCell.append(
      node("span", `recommendation ${request.ai_recommendation}`, request.ai_recommendation),
      node("p", "", request.ai_explanation),
    );
    const stepsButton = node("button", "steps-button", "View AI steps");
    stepsButton.type = "button";
    stepsButton.addEventListener("click", () => viewAgentSteps(request.id));
    recommendationCell.append(stepsButton);
    row.append(recommendationCell);

    const decisionCell = document.createElement("td");
    const comment = document.createElement("input");
    comment.className = "comment-input";
    comment.maxLength = 300;
    comment.placeholder = "Short decision reason";
    comment.setAttribute("aria-label", `Decision reason for ${request.employee_name}`);
    const buttons = node("div", "decision-buttons");
    for (const decision of ["approve", "reject"]) {
      const button = node("button", decision === "reject" ? "reject-button" : "", decision);
      button.type = "button";
      button.addEventListener("click", () => decide(request.id, decision, comment, button));
      buttons.append(button);
    }
    decisionCell.append(comment, buttons);
    row.append(decisionCell);
    body.append(row);
  }
  table.append(body);
  wrap.append(table);
}

async function decide(requestId, decision, comment, button) {
  if (!comment.value.trim()) {
    comment.focus();
    comment.setCustomValidity("Add a short reason for this decision.");
    comment.reportValidity();
    comment.addEventListener("input", () => comment.setCustomValidity(""), { once: true });
    return;
  }
  button.disabled = true;
  try {
    await api(`/leave-requests/${requestId}/decision`, {
      method: "POST",
      body: JSON.stringify({
        manager_id: currentUser.id,
        decision,
        comment: comment.value.trim(),
      }),
    });
    await refreshManager();
  } catch (error) {
    button.disabled = false;
    alert(error.message);
  }
}

async function viewAgentSteps(requestId) {
  const panel = document.querySelector("#log-panel");
  const list = document.querySelector("#agent-logs");
  list.replaceChildren();
  try {
    const logs = await api(`/agent-logs/${requestId}`);
    for (const log of logs) {
      const item = node("li", "");
      item.append(node("strong", "", log.tool_name));
      item.append(node("pre", "", JSON.stringify(JSON.parse(log.tool_result), null, 2)));
      list.append(item);
    }
    if (logs.length === 0) list.append(node("li", "muted", "No AI tool steps recorded."));
    panel.hidden = false;
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    list.append(node("li", "muted", error.message));
    panel.hidden = false;
  }
}

document.querySelector("#close-logs")?.addEventListener("click", () => {
  document.querySelector("#log-panel").hidden = true;
});

setupUsers().catch((error) => {
  const target = page === "employee"
    ? document.querySelector("#request-list")
    : document.querySelector("#manager-requests");
  showError(target, error);
});
