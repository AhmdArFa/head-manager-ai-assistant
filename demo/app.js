const apiIndicator = document.getElementById("apiIndicator");
const apiStatus = document.getElementById("apiStatus");
const welcomePanel = document.getElementById("welcomePanel");
const conversation = document.getElementById("conversation");
const questionForm = document.getElementById("questionForm");
const questionInput = document.getElementById("questionInput");
const askButton = document.getElementById("askButton");
const newQuestionButton = document.getElementById("newQuestion");

function createSessionId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `sess-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

let currentSessionId = createSessionId();

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}

function setApiState(online, health = null) {
  apiIndicator.classList.toggle("is-online", online);
  apiIndicator.classList.toggle("is-offline", !online);
  if (!online) {
    apiStatus.textContent = "API unavailable";
    return;
  }
  if (health && health.backend) {
    const dbLabel = health.backend === "mssql" ? "4S MSSQL" : "SQLite";
    const llmLabel = health.llm_model ? ` · ${health.llm_model}` : "";
    apiStatus.textContent = `API online · ${dbLabel}${llmLabel}`;
    const dsTitle = document.querySelector(".dataset-card strong");
    const dsSub = document.querySelector(".dataset-card small");
    if (dsTitle) dsTitle.textContent = health.backend === "mssql" ? "4S ERP & CRM" : "SQLite Demo DB";
    if (dsSub) dsSub.textContent = health.backend === "mssql" ? "Live SQL Server · read-only" : "Local sandbox · read-only";
  } else {
    apiStatus.textContent = "API online";
  }
}

// Labels must say where the answers actually come from. The API reports its
// real backend on /health; the page defaults to the synthetic SQLite demo and
// only shows 4S wording when the backend is a live SQL Server connection.
const DATA_SOURCE_LABELS = {
  sqlite: {
    datasetTitle: "Synthetic demo data",
    datasetSubtitle: "SQLite · read-only",
    dataSourceLabel: "Local demo database (SQLite)",
    capNote: "Synthetic demo data · Read-only",
    honestyNote: "استعلامات مفحوصة على قاعدة بيانات تجريبية (SQLite) بصلاحية قراءة فقط (Read-only).",
    composerDisclaimer: "هذا المساعد بيجاوب من بيانات تجريبية محلية (SQLite) بصلاحية قراءة فقط، ومفيش اتصال مباشر بأنظمة 4S في وضع العرض ده.",
    assistantSource: "بيانات تجريبية محلية (SQLite) - وضع العرض التجريبي",
  },
  mssql: {
    datasetTitle: "4S ERP & CRM",
    datasetSubtitle: "SQL Server · read-only",
    dataSourceLabel: "Connected to 4S SQL Server",
    capNote: "4S SQL Server · Read-only",
    honestyNote: "استعلامات مفحوصة ومباشرة على قاعدة بيانات 4S بصلاحية قراءة فقط (Read-only).",
    composerDisclaimer: "هذا المساعد متصل مباشرة بقاعدة بيانات 4S ERP & CRM بصلاحية قراءة آمنة فقط (Read-Only).",
    assistantSource: "بيانات مباشرة من نظام 4S ERP & CRM",
  },
};

let currentDataSourceLabels = DATA_SOURCE_LABELS.sqlite;

function applyDataSourceLabels(backend) {
  currentDataSourceLabels = DATA_SOURCE_LABELS[backend] || DATA_SOURCE_LABELS.sqlite;
  for (const [id, text] of Object.entries(currentDataSourceLabels)) {
    const element = document.getElementById(id);
    if (element) element.textContent = text;
  }
}

async function checkApi() {
  try {
    const response = await fetch("/health", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("health check failed");
    const body = await response.json();
    setApiState(body.status === "ok", body);
    applyDataSourceLabels(body.backend);
  } catch (_error) {
    setApiState(false);
  }
}

// --- Login session (primary) with the access key as a demo fallback ----------

function getToken() {
  return sessionStorage.getItem("hm_token") || "";
}

function authHeaders() {
  const token = getToken();
  if (token) return { Authorization: `Bearer ${token}` };
  return apiKeyHeader();
}

const loginOverlay = document.getElementById("loginOverlay");
const loginError = document.getElementById("loginError");
const userChip = document.getElementById("userChip");
const userName = document.getElementById("userName");

function showLogin(message) {
  if (!loginOverlay) return;
  loginOverlay.hidden = false;
  if (loginError) {
    loginError.hidden = !message;
    if (message) loginError.textContent = message;
  }
  const usernameInput = document.getElementById("loginUsername");
  if (usernameInput) usernameInput.focus();
}

function hideLogin() {
  if (loginOverlay) loginOverlay.hidden = true;
}

function applyIdentity(me) {
  if (!userChip) return;
  if (me.auth === "session" && me.display_name) {
    userChip.hidden = false;
    userName.textContent = `${me.display_name} · ${me.role_label || me.role}`;
  } else {
    userChip.hidden = true;
  }
}

async function checkAuth() {
  try {
    const response = await fetch("/api/v1/auth/me", { headers: { Accept: "application/json", ...authHeaders() } });
    if (response.ok) {
      applyIdentity(await response.json());
      hideLogin();
      return true;
    }
    if (response.status === 401) {
      let detail = "";
      try { detail = (await response.json()).detail || ""; } catch (_error) { /* keep empty */ }
      if (detail === "Login required") {
        showLogin();
      } else if (detail.startsWith("Session expired")) {
        sessionStorage.removeItem("hm_token");
        showLogin("الجلسة انتهت، سجّل دخولك تاني.");
      }
      // "Missing or invalid API key": key-based deployment, no overlay - the
      // dashboard note already asks for the access key.
      return false;
    }
  } catch (_error) { /* API down: never trap the page behind a login card */ }
  return true;
}

const loginForm = document.getElementById("loginForm");
if (loginForm) {
  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const username = document.getElementById("loginUsername").value.trim();
    const password = document.getElementById("loginPassword").value;
    const submit = loginForm.querySelector("button[type=submit]");
    submit.disabled = true;
    try {
      const response = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ username, password }),
      });
      if (!response.ok) {
        showLogin("اسم المستخدم أو كلمة السر غير صحيحة.");
        return;
      }
      const body = await response.json();
      sessionStorage.setItem("hm_token", body.token);
      document.getElementById("loginPassword").value = "";
      await checkAuth();
      loadDashboard();
    } catch (_error) {
      showLogin("مش قادر يوصل للـ API. جرّب تاني.");
    } finally {
      submit.disabled = false;
    }
  });
}

const logoutButton = document.getElementById("logoutButton");
if (logoutButton) {
  logoutButton.addEventListener("click", async () => {
    try {
      await fetch("/api/v1/auth/logout", { method: "POST", headers: authHeaders() });
    } catch (_error) { /* local logout is enough */ }
    sessionStorage.removeItem("hm_token");
    if (userChip) userChip.hidden = true;
    conversation.replaceChildren();
    welcomePanel.hidden = false;
    showLogin();
  });
}

const FIELD_LABELS = {
  name: "الاسم", department: "القسم", title: "المسمى الوظيفي", status: "الحالة",
  count: "العدد", total: "الإجمالي", month: "الشهر", amount: "المبلغ",
  category: "الفئة", expense_date: "التاريخ", assigned_to: "مسند إلى",
  owner_department: "القسم المالك", balance: "الرصيد", emp_count: "عدد الموظفين",
  ticket_count: "عدد التذاكر", id: "الرقم", project_id: "المشروع",
  project_count: "عدد المشاريع", employee_count: "عدد الموظفين", total_payroll: "إجمالي الرواتب",
  total_expenses: "إجمالي المصروفات",
  requester: "مقدم الطلب", decided_by: "قرر بواسطة", created_at: "تاريخ الطلب", kind: "نوع الطلب",
  summary: "الملخص", penalty_date: "التاريخ", salary: "المرتب",
};
const ROLE_LABELS = {
  executive: "الإدارة التنفيذية", hr: "الموارد البشرية",
  finance: "المالية", employee_affairs: "شؤون الموظفين",
};

function humanize(value) {
  const key = String(value);
  return FIELD_LABELS[key] || key.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatGeneratedAt(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString("ar-EG", { dateStyle: "short", timeStyle: "short" });
}

function formatCellValue(value) {
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(value)) {
    return formatGeneratedAt(value);
  }
  return value;
}

function renderQuestion(question) {
  const row = node("div", "question-row");
  row.append(node("div", "question-bubble", question));
  return row;
}

function renderAnswer(body) {
  const panel = node("article", "answer-panel");
  const header = node("div", "answer-header");
  const assistant = node("div", "assistant-id");
  const avatar = node("span", "assistant-avatar");
  avatar.setAttribute("aria-hidden", "true");
  avatar.innerHTML = '<svg viewBox="0 0 20 20" fill="none"><path d="M5 15V5l5 6 5-6v10M5 10h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><circle cx="5" cy="5" r="1.5" fill="currentColor"/><circle cx="15" cy="5" r="1.5" fill="currentColor"/></svg>';
  const identityCopy = node("span");
  identityCopy.append(node("strong", "", "المساعد التنفيذي للإدارة"));
  identityCopy.append(node("small", "", currentDataSourceLabels.assistantSource));
  assistant.append(avatar, identityCopy);
  header.append(assistant, node("span", "intent-badge", humanize(body.intent || "response")));

  const content = node("div", "answer-body");
  content.append(node("p", "answer-copy", body.answer || "لم يتم استلام نص للإجابة."));
  const responseMeta = node("div", "response-meta");
  responseMeta.append(node("span", "", `طلب #${String(body.request_id || "").slice(0, 8) || "—"}`));
  responseMeta.append(node("span", "meta-separator", "·"));
  responseMeta.append(node("span", "", "تفاصيل المصدر وسجل التنفيذ بالأسفل"));
  content.append(responseMeta);

  const source = Array.isArray(body.sources) ? body.sources[0] : null;
  const evidence = node("section", "evidence-section");
  evidence.setAttribute("aria-label", "Data evidence");
  const evidenceHead = node("div", "evidence-head");
  const title = node("div", "evidence-title");
  const tableIcon = node("span");
  tableIcon.innerHTML = '<svg viewBox="0 0 16 16" fill="none" aria-hidden="true"><rect x="2.3" y="2.7" width="11.4" height="10.6" rx="1.5" stroke="currentColor" stroke-width="1.25"/><path d="M2.8 6.2h10.4M6 6.4v6.4M9.5 6.4v6.4" stroke="currentColor" stroke-width="1.1"/></svg>';
  title.append(tableIcon, node("span", "", source ? "سجلات النظام ومصدر البيانات" : "حالة الاستعلام"));
  evidenceHead.append(title);
  if (source) {
    const actions = node("div", "evidence-actions");
    actions.append(node("span", "source-chip", `جدول: ${source.table} · ${source.row_count} سجل`));
    if (Array.isArray(body.data) && body.data.length) {
      const exportBtn = node("button", "export-btn", "Export CSV");
      exportBtn.type = "button";
      exportBtn.addEventListener("click", () => downloadCsv(body.data, `report-${String(body.request_id || "data").slice(0, 8)}.csv`));
      actions.append(exportBtn);
    }
    evidenceHead.append(actions);
  } else if (body.review_id) {
    evidenceHead.append(node("span", "source-chip", `مراجعة #${body.review_id}`));
  } else {
    evidenceHead.append(node("span", "source-chip", "لم يتم الاستعلام"));
  }
  evidence.append(evidenceHead);
  if (Array.isArray(body.data) && body.data.length) {
    const chart = renderChart(body.data);
    if (chart) evidence.append(chart);
    evidence.append(renderSectionedTables(body.data));
  } else {
    evidence.append(node("p", "empty-data", source ? "لم يُرجع الاستعلام أي سجلات." : "لم يتم تشغيل استعلام في قاعدة البيانات لهذا السؤال."));
  }
  if (source && source.sql) {
    const sqlBox = node("pre", "generated-sql", source.sql);
    sqlBox.setAttribute("dir", "ltr");
    evidence.append(sqlBox);
  }
  content.append(evidence);
  if (Array.isArray(body.citations) && body.citations.length) {
    const cites = node("section", "evidence-section");
    cites.append(node("div", "evidence-title", "المصادر (مستندات الشركة)"));
    body.citations.forEach((c) => {
      cites.append(node("p", "empty-data", `[${c.id}] ${c.document} / ${c.section}: ${c.excerpt}`));
    });
    content.append(cites);
  }

  if (Array.isArray(body.trace) && body.trace.length) {
    content.append(renderTrace(body.trace));
  }
  panel.append(header, content);
  return panel;
}

function renderChart(rows) {
  if (!Array.isArray(rows) || rows.length < 2 || rows.length > 15) return null;
  const cols = Object.keys(rows[0] || {});
  if (cols.length < 2) return null;

  const isNumericVal = (v) => {
    if (v === null || v === undefined || v === "") return false;
    const n = Number(v);
    return Number.isFinite(n);
  };

  let labelCol = null;
  let valueCol = null;
  for (const col of cols) {
    const lower = col.toLowerCase();
    const allNum = rows.every((r) => isNumericVal(r[col]));
    if (!valueCol && allNum && lower !== "id" && !lower.endsWith("_id") && lower !== "code") {
      valueCol = col;
    } else if (!labelCol && !allNum) {
      labelCol = col;
    }
  }
  if (!labelCol || !valueCol) return null;

  const items = rows.map((r) => ({
    label: String(r[labelCol] ?? "—"),
    value: Number(r[valueCol]),
  }));
  const maxVal = Math.max(...items.map((item) => Math.abs(item.value)));
  if (!Number.isFinite(maxVal) || maxVal <= 0) return null;

  const card = node("div", "chart-card");
  card.append(node("div", "chart-title", `${humanize(valueCol)} by ${humanize(labelCol)}`));
  items.forEach((item) => {
    const row = node("div", "chart-row");
    row.append(node("span", "chart-label", item.label));
    const track = node("div", "chart-bar-track");
    const fill = node("div", "chart-bar-fill");
    const pct = Math.max(2, Math.round((Math.abs(item.value) / maxVal) * 100));
    fill.style.width = `${pct}%`;
    track.append(fill);
    const formatted = Number.isInteger(item.value)
      ? item.value.toLocaleString("en-US")
      : item.value.toLocaleString("en-US", { maximumFractionDigits: 2 });
    row.append(track, node("span", "chart-value", formatted));
    card.append(row);
  });
  return card;
}

function downloadCsv(rows, filename) {
  if (!Array.isArray(rows) || !rows.length) return;
  const cols = Object.keys(rows[0]);
  const escapeCell = (val) => {
    const str = val === null || val === undefined ? "" : String(val);
    return /[",\r\n]/.test(str) ? `"${str.replaceAll('"', '""')}"` : str;
  };
  const lines = [
    cols.map(escapeCell).join(","),
    ...rows.map((row) => cols.map((c) => escapeCell(row[c])).join(",")),
  ];
  const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

function renderSectionedTables(rows) {
  const hasSections = rows.some((row) => row && row.section);
  if (!hasSections) return renderDataTable(rows);
  const container = node("div");
  const groups = new Map();
  rows.forEach((row) => {
    const key = row.section || "البيانات";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  });
  groups.forEach((groupRows, section) => {
    container.append(node("div", "evidence-title", section));
    container.append(renderDataTable(groupRows.map(({ section: _s, ...rest }) => rest)));
  });
  return container;
}

function renderDataTable(rows) {
  const wrap = node("div", "table-wrap");
  const table = node("table", "data-table");
  const columns = Object.keys(rows[0] || {});
  const head = node("thead");
  const headerRow = node("tr");
  columns.forEach((column) => headerRow.append(node("th", "", humanize(column))));
  head.append(headerRow);
  const body = node("tbody");
  rows.forEach((row) => {
    const tr = node("tr");
    columns.forEach((column) => {
      const value = row[column] === null || row[column] === undefined ? "—" : String(row[column]);
      const td = node("td");
      if (column === "status") {
        const statusClass = value.toLowerCase().replaceAll("_", "-");
        td.append(node("span", `value-status status-${statusClass}`, humanize(value)));
      } else {
        td.textContent = value;
      }
      tr.append(td);
    });
    body.append(tr);
  });
  table.append(head, body);
  wrap.append(table);
  return wrap;
}

function renderTrace(steps) {
  const section = node("section", "trace-section");
  const title = node("div", "trace-title");
  title.append(node("span", "", "Execution trace"));
  title.append(node("span", "", `${steps.length} steps · from API response`));
  const list = node("div", "trace-list");
  steps.forEach((step) => {
    const item = node("div", "trace-item");
    const track = node("span", "trace-track");
    const skipped = step.status === "skipped" || step.status === "rejected";
    track.append(node("span", skipped ? "trace-node skipped" : "trace-node", step.status === "rejected" ? "✕" : skipped ? "–" : "✓"));
    const copy = node("div", "trace-copy");
    const copyHead = node("div", "trace-copy-head");
    copyHead.append(node("strong", "", humanize(step.step || "step")));
    copyHead.append(node("code", "", step.component || "component"));
    copy.append(copyHead, node("p", "", step.detail || ""));
    item.append(track, copy);
    list.append(item);
  });
  section.append(title, list);
  return section;
}

function renderError(error) {
  const panel = node("article", "answer-panel");
  const content = node("div", "answer-body");
  const notice = node("div", "error-notice");
  const copy = node("div");
  copy.append(node("strong", "", "Couldn't reach the assistant API"));
  copy.append(document.createTextNode(`${error} Start the FastAPI app, then open this demo at /demo/.`));
  notice.append(copy);
  content.append(notice);
  panel.append(content);
  return panel;
}

async function askQuestion(question) {
  const trimmedQuestion = question.trim();
  if (trimmedQuestion.length < 2 || askButton.disabled) return;
  welcomePanel.hidden = true;
  const qNode = renderQuestion(trimmedQuestion);
  conversation.append(qNode);
  askButton.disabled = true;
  askButton.querySelector("span").textContent = "Working…";
  questionInput.value = "";
  try {
    const response = await fetch("/api/v1/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", ...authHeaders() },
      body: JSON.stringify({ question: trimmedQuestion, session_id: currentSessionId }),
    });
    if (!response.ok) {
      if (response.status === 401) checkAuth();
      let message = `Request failed (${response.status}).`;
      try {
        const details = await response.json();
        if (details.detail) message = Array.isArray(details.detail) ? "The question did not pass request validation." : String(details.detail);
      } catch (_error) { /* Keep the HTTP status as the visible explanation. */ }
      throw new Error(message);
    }
    const body = await response.json();
    setApiState(true);
    const ansNode = renderAnswer(body);
    conversation.append(ansNode);
    ansNode.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    setApiState(false);
    conversation.append(renderError(error instanceof Error ? error.message : "Unknown connection error."));
  } finally {
    askButton.disabled = false;
    askButton.querySelector("span").textContent = "Ask assistant";
    questionInput.focus({ preventScroll: true });
  }
}

questionForm.addEventListener("submit", (event) => {
  event.preventDefault();
  askQuestion(questionInput.value);
});

questionInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    questionForm.requestSubmit();
  }
});

document.querySelectorAll("[data-question]").forEach((button) => {
  button.addEventListener("click", () => {
    const question = button.getAttribute("data-question") || "";
    questionInput.value = question;
    askQuestion(question);
  });
});

newQuestionButton.addEventListener("click", () => {
  currentSessionId = createSessionId();
  conversation.replaceChildren();
  welcomePanel.hidden = false;
  questionInput.value = "";
  questionInput.focus();
});

const themeToggle = document.getElementById("themeToggle");
const themeLabel = document.getElementById("themeLabel");
const colorSchemeMeta = document.querySelector('meta[name="color-scheme"]');

function updateThemeUI(scheme) {
  const isSystemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const isDark = scheme === "dark" || (scheme === "light dark" && isSystemDark);
  document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");
  if (themeLabel) {
    themeLabel.textContent = isDark ? "Light mode" : "Dark mode";
  }
}

function initTheme() {
  let stored = null;
  try {
    stored = localStorage.getItem("color-scheme");
  } catch (_) {}

  if (stored === "dark" || stored === "light") {
    if (colorSchemeMeta) colorSchemeMeta.content = stored;
    updateThemeUI(stored);
  } else {
    updateThemeUI("light dark");
  }

  if (themeToggle) {
    themeToggle.addEventListener("click", () => {
      const isSystemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      const currentMeta = colorSchemeMeta ? colorSchemeMeta.content : "light dark";
      const isCurrentlyDark = currentMeta === "dark" || (currentMeta === "light dark" && isSystemDark);
      const target = isCurrentlyDark ? "light" : "dark";

      try {
        if ((target === "dark" && isSystemDark) || (target === "light" && !isSystemDark)) {
          localStorage.removeItem("color-scheme");
          if (colorSchemeMeta) colorSchemeMeta.content = "light dark";
          updateThemeUI("light dark");
        } else {
          localStorage.setItem("color-scheme", target);
          if (colorSchemeMeta) colorSchemeMeta.content = target;
          updateThemeUI(target);
        }
      } catch (_) {
        if (colorSchemeMeta) colorSchemeMeta.content = target;
        updateThemeUI(target);
      }
    });
  }

  window.addEventListener("storage", (e) => {
    if (e.key === "color-scheme") {
      const newScheme = e.newValue || "light dark";
      if (colorSchemeMeta) colorSchemeMeta.content = newScheme;
      updateThemeUI(newScheme);
    }
  });

  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    let currentStored = null;
    try {
      currentStored = localStorage.getItem("color-scheme");
    } catch (_) {}
    if (!currentStored) {
      updateThemeUI("light dark");
    }
  });
}

function formatStatValue(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  return Number.isInteger(num)
    ? num.toLocaleString("en-US")
    : num.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

function renderHeadlineStat(stat) {
  const card = node("div", "headline-stat");
  card.append(node("span", "headline-value", formatStatValue(stat.value)));
  card.append(node("span", "headline-label", stat.label));
  return card;
}

async function loadDashboard() {
  const grid = document.getElementById("dashboardGrid");
  const note = document.getElementById("dashboardNote");
  const headline = document.getElementById("dashboardHeadline");
  const title = document.getElementById("dashboardTitle");
  if (!grid) return;
  try {
    const response = await fetch("/api/v1/dashboard", { headers: { Accept: "application/json", ...authHeaders() } });
    if (!response.ok) {
      if (response.status === 401) checkAuth();
      note.textContent = response.status === 401
        ? "ادخل مفتاح الوصول (Access key) فوق عشان تشوف اللوحة الخاصة بصلاحيتك."
        : "الملخص اليومي مش متاح دلوقتي.";
      return;
    }
    const body = await response.json();
    const panel = body.panel || null;
    if (title && panel && panel.title) title.textContent = panel.title;
    note.textContent = `آخر تحديث: ${formatGeneratedAt(body.generated_at)} · الصلاحية: ${(panel && panel.role_label) || ROLE_LABELS[body.role] || body.role}`;
    if (headline) {
      headline.replaceChildren(...((panel && panel.headline) || []).map(renderHeadlineStat));
    }
    grid.replaceChildren(...body.sections.map(renderDashboardCard));
  } catch (_error) {
    note.textContent = "مش قادر يوصل للـ API عشان يحمّل الملخص اليومي.";
  }
}

function renderDashboardCard(section) {
  const card = node("article", "dash-card");
  const head = node("div", "dash-card-head");
  head.append(node("strong", "", section.title));
  if (section.note) head.append(node("small", "", section.note));
  card.append(head);
  if (Array.isArray(section.rows) && section.rows.length) {
    const list = node("ul", "dash-list");
    section.rows.slice(0, 6).forEach((row) => {
      const item = node("li");
      item.textContent = Object.entries(row).map(([k, v]) => `${humanize(k)}: ${formatCellValue(v)}`).join(" · ");
      list.append(item);
    });
    if (section.rows.length > 6) {
      list.append(node("li", "dash-more", `+${section.rows.length - 6} أكثر`));
    }
    card.append(list);
  }
  return card;
}

const dashboardRefresh = document.getElementById("dashboardRefresh");
if (dashboardRefresh) dashboardRefresh.addEventListener("click", loadDashboard);
const apiKeyInput = document.getElementById("apiKeyInput");
if (apiKeyInput) apiKeyInput.addEventListener("change", loadDashboard);

initTheme();
checkApi();
checkAuth().then(() => loadDashboard());

function apiKeyHeader() {
  const input = document.getElementById("apiKeyInput");
  const key = input ? input.value.trim() : "";
  if (key) sessionStorage.setItem("hm_api_key", key);
  return key ? { "X-API-Key": key } : {};
}

window.addEventListener("DOMContentLoaded", () => {
  const input = document.getElementById("apiKeyInput");
  if (input) input.value = sessionStorage.getItem("hm_api_key") || "";
});
