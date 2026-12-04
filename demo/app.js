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
    apiStatus.textContent = t("api_offline");
    return;
  }
  if (health && health.backend) {
    const dbLabel = health.backend === "mssql" ? "4S MSSQL" : "SQLite";
    const llmLabel = health.llm_model ? ` · ${health.llm_model}` : "";
    apiStatus.textContent = `${t("api_online")} · ${dbLabel}${llmLabel}`;
    const dsTitle = document.querySelector(".dataset-card strong");
    const dsSub = document.querySelector(".dataset-card small");
    if (dsTitle) dsTitle.textContent = health.backend === "mssql" ? "4S ERP & CRM" : "SQLite Demo DB";
    if (dsSub) dsSub.textContent = health.backend === "mssql" ? "Live SQL Server · read-only" : "Local sandbox · read-only";
  } else {
    apiStatus.textContent = t("api_online");
  }
}

// Labels must say where the answers actually come from. The API reports its
// real backend on /health; the page defaults to the synthetic SQLite demo and
// only shows 4S wording when the backend is a live SQL Server connection.
// --- Interface language (Arabic RTL default / English LTR) -------------------

const I18N = {
  ar: {
    workspace: "Workspace", data_assistant: "Data assistant", logout: "خروج",
    access_key_ph: "Access key (role)", new_question: "سؤال جديد", sidebar_label: "DEEP EXECUTIVE Q&A",
    dataset_title: "Synthetic demo data", dataset_subtitle: "SQLite · read-only",
    theme_dark: "الوضع النهاري", theme_light: "الوضع الليلي", read_only: "للقراءة فقط",
    eyebrow: "GROUNDED COMPANY Q&A",
    hero_title: "اسأل عن بيانات<br class=\"desktop-break\" /> شركتك.",
    hero_sub: "إجابة واضحة مدعومة بقاعدة البيانات التجريبية، مع مصدر البيانات وأثر التنفيذ أمامك.",
    badge_title: "Orchestrator → Data Agent", badge_sub: "Reviewed query catalog",
    cap_reviewed: "استعلامات مفحوصة", cap_readonly: "قاعدة بيانات للقراءة فقط", cap_trace: "الأدلة + أثر التنفيذ",
    role_panel_kicker: "ROLE PANEL", refresh: "تحديث",
    welcome_kicker: "EXECUTIVE DASHBOARD Q&A", welcome_title: "أسئلة Head Manager",
    honesty_note: "استعلامات مفحوصة على قاعدة بيانات تجريبية (SQLite) بصلاحية قراءة فقط (Read-only).",
    question_ph: "اسأل عن الموظفين، الأقسام، المهام، أو سياسات الشركة…",
    composer_hint: "<kbd>Enter</kbd> للسؤال <span>·</span> <kbd>Shift + Enter</kbd> لسطر جديد",
    ask_button: "اسأل المساعد", ask_working: "بيشتغل…", 
    user_exec: "المدير التنفيذي", user_hr: "مدير الموارد البشرية", user_finance: "مدير المالية", user_affairs: "مدير شؤون الموظفين",
    role_executive: "الإدارة التنفيذية", role_hr: "الموارد البشرية", role_finance: "المالية", role_employee_affairs: "شؤون الموظفين",
    disclaimer: "هذا المساعد بيجاوب من بيانات تجريبية محلية (SQLite) بصلاحية قراءة فقط، ومفيش اتصال مباشر بأنظمة 4S في وضع العرض ده.",
    login_title: "تسجيل الدخول", login_sub: "سجّل دخولك عشان تشوف اللوحة والبيانات الخاصة بصلاحيتك.",
    login_username: "اسم المستخدم", login_password: "كلمة السر", login_submit: "دخول",
    login_hint: "حسابات الديمو: exec · hr · finance · affairs — كلمة السر: demo1234",
    notif_aria: "الإشعارات", notif_title: "الإشعارات", notif_read_all: "قراءة الكل",
    notif_empty: "مفيش إشعارات لسه.", notif_failed: "مش قادر يحمّل الإشعارات دلوقتي.",
    upload: "رفع مستند", upload_title: "رفع مستند سياسة (PDF/TXT/MD)",
    upload_done: "تم فهرسة المستند وبقى متاح للأسئلة.", upload_failed: "رفع المستند فشل.",
    dash_updated: "آخر تحديث", dash_role: "الصلاحية",
    dash_need_key: "سجّل دخولك أو ادخل مفتاح الوصول فوق عشان تشوف اللوحة الخاصة بصلاحيتك.",
    dash_unavailable: "الملخص اليومي مش متاح دلوقتي.", dash_error: "مش قادر يوصل للـ API عشان يحمّل الملخص اليومي.",
    dash_more: "أكثر", api_online: "API متصل", api_offline: "API غير متاح",
    "prompt.debts_total": "إجمالي المديونيات المستحقة", "prompt.top_debtors": "أعلى العملاء مديونية",
    "prompt.headcount_dist": "توزيع القوة العاملة للأقسام", "prompt.penalties": "الجزاءات والمخالفات الإدارية",
    "prompt.tickets_by_dept": "شكاوى وتذاكر الأقسام", "prompt.sales_orders": "أحدث أوامر البيع (Sales)",
    "prompt.headcount": "إجمالي الموظفين (Headcount)", "prompt.customers": "قاعدة العملاء (Customers)",
    "prompt.leads": "العملاء المحتملين (Leads)", "prompt.open_tickets": "التذاكر المفتوحة (Tickets)",
    "prompt.dept_report": "تقرير عن قسم (Report)",
    "starter.debts.t": "إجمالي مديونيات العملاء", "starter.debts.s": "إجمالي مديونيات العملاء كام؟",
    "starter.top_debtors.t": "كبار العملاء المدينين", "starter.top_debtors.s": "مين أعلى العملاء مديونية للشركة؟",
    "starter.headcount.t": "توزيع القوة العاملة", "starter.headcount.s": "توزيع الموظفين على الأقسام إيه؟",
    "starter.penalties.t": "الجزاءات والمخالفات الإدارية", "starter.penalties.s": "سجل الجزاءات والمخالفات الإدارية",
    "starter.tickets.t": "شكاوى وتذاكر الأقسام", "starter.tickets.s": "توزيع الشكاوى والتذاكر على الأقسام",
    "starter.sales.t": "حركة أوامر البيع", "starter.sales.s": "آخر أوامر البيع المسجلة إيه؟",
    "starter.leads.t": "الفرص والعملاء المحتملين", "starter.leads.s": "مين العملاء المحتملين الجدد (Leads)؟",
    "starter.open_tickets.t": "التذاكر المفتوحة", "starter.open_tickets.s": "ما هي التذاكر والشكاوى المفتوحة؟",
  },
  en: {
    workspace: "Workspace", data_assistant: "Data assistant", logout: "Log out",
    access_key_ph: "Access key (role)", new_question: "New question", sidebar_label: "DEEP EXECUTIVE Q&A",
    dataset_title: "Synthetic demo data", dataset_subtitle: "SQLite · read-only",
    theme_dark: "Light mode", theme_light: "Dark mode", read_only: "Read only",
    eyebrow: "GROUNDED COMPANY Q&A",
    hero_title: "Ask about your<br class=\"desktop-break\" /> company data.",
    hero_sub: "Get a clear answer backed by the demo database, with the data source and execution trace in view.",
    badge_title: "Orchestrator → Data Agent", badge_sub: "Reviewed query catalog",
    cap_reviewed: "Reviewed queries", cap_readonly: "Read-only database", cap_trace: "Evidence + execution trace",
    role_panel_kicker: "ROLE PANEL", refresh: "Refresh",
    welcome_kicker: "EXECUTIVE DASHBOARD Q&A", welcome_title: "Head Manager Questions",
    honesty_note: "Reviewed queries on a synthetic demo database (SQLite), read-only.",
    question_ph: "Ask about employees, departments, tasks, or company policies…",
    composer_hint: "<kbd>Enter</kbd> to ask <span>·</span> <kbd>Shift + Enter</kbd> for a new line",
    ask_button: "Ask assistant", ask_working: "Working…",
    user_exec: "Executive Manager", user_hr: "HR Manager", user_finance: "Finance Manager", user_affairs: "Employee Affairs Manager",
    role_executive: "Executive Management", role_hr: "Human Resources", role_finance: "Finance", role_employee_affairs: "Employee Affairs",
    disclaimer: "This assistant answers from a local demo database (SQLite) with read-only access; no live connection to 4S systems in demo mode.",
    login_title: "Sign in", login_sub: "Sign in to see the dashboard and the data for your role.",
    login_username: "Username", login_password: "Password", login_submit: "Sign in",
    login_hint: "Demo accounts: exec · hr · finance · affairs — password: demo1234",
    notif_aria: "Notifications", notif_title: "Notifications", notif_read_all: "Mark all read",
    notif_empty: "No notifications yet.", notif_failed: "Could not load notifications right now.",
    upload: "Upload doc", upload_title: "Upload a policy document (PDF/TXT/MD)",
    upload_done: "Document indexed; it is now answerable.", upload_failed: "Document upload failed.",
    dash_updated: "Last updated", dash_role: "Role",
    dash_need_key: "Sign in or enter an access key above to see your role panel.",
    dash_unavailable: "The daily brief is unavailable right now.", dash_error: "Could not reach the API to load the daily brief.",
    dash_more: "more", api_online: "API online", api_offline: "API unavailable",
    "prompt.debts_total": "Total outstanding receivables", "prompt.top_debtors": "Top debtors",
    "prompt.headcount_dist": "Workforce by department", "prompt.penalties": "Penalties & violations",
    "prompt.tickets_by_dept": "Tickets by department", "prompt.sales_orders": "Latest sales orders",
    "prompt.headcount": "Total headcount", "prompt.customers": "Customers base",
    "prompt.leads": "New leads", "prompt.open_tickets": "Open tickets",
    "prompt.dept_report": "Department report",
    "starter.debts.t": "Total receivables", "starter.debts.s": "What is the total customer debt?",
    "starter.top_debtors.t": "Top debtors", "starter.top_debtors.s": "Who owes the company the most?",
    "starter.headcount.t": "Workforce distribution", "starter.headcount.s": "How are employees split by department?",
    "starter.penalties.t": "Penalties & violations", "starter.penalties.s": "Administrative penalties record",
    "starter.tickets.t": "Tickets by department", "starter.tickets.s": "Tickets and complaints by department",
    "starter.sales.t": "Sales orders", "starter.sales.s": "What are the latest sales orders?",
    "starter.leads.t": "Leads", "starter.leads.s": "Who are the new leads?",
    "starter.open_tickets.t": "Open tickets", "starter.open_tickets.s": "What tickets are still open?",
  },
};

let currentLang = "ar";
try { currentLang = localStorage.getItem("hm_lang") === "en" ? "en" : "ar"; } catch (_) {}

function t(key) {
  return (I18N[currentLang] && I18N[currentLang][key]) || I18N.ar[key] || key;
}

const DATA_SOURCE_LABELS = {
  sqlite: {
    ar: {
      datasetTitle: "Synthetic demo data",
      datasetSubtitle: "SQLite · read-only",
      dataSourceLabel: "Local demo database (SQLite)",
      capNote: "Synthetic demo data · Read-only",
      honestyNote: "استعلامات مفحوصة على قاعدة بيانات تجريبية (SQLite) بصلاحية قراءة فقط (Read-only).",
      composerDisclaimer: "هذا المساعد بيجاوب من بيانات تجريبية محلية (SQLite) بصلاحية قراءة فقط، ومفيش اتصال مباشر بأنظمة 4S في وضع العرض ده.",
      assistantSource: "بيانات تجريبية محلية (SQLite) - وضع العرض التجريبي",
    },
    en: {
      datasetTitle: "Synthetic demo data",
      datasetSubtitle: "SQLite · read-only",
      dataSourceLabel: "Local demo database (SQLite)",
      capNote: "Synthetic demo data · Read-only",
      honestyNote: "Reviewed queries on a synthetic demo database (SQLite), read-only.",
      composerDisclaimer: "This assistant answers from a local demo database (SQLite) with read-only access; no live connection to 4S systems in demo mode.",
      assistantSource: "Local demo data (SQLite) - demo mode",
    },
  },
  mssql: {
    ar: {
      datasetTitle: "4S ERP & CRM",
      datasetSubtitle: "SQL Server · read-only",
      dataSourceLabel: "Connected to 4S SQL Server",
      capNote: "4S SQL Server · Read-only",
      honestyNote: "استعلامات مفحوصة ومباشرة على قاعدة بيانات 4S بصلاحية قراءة فقط (Read-only).",
      composerDisclaimer: "هذا المساعد متصل مباشرة بقاعدة بيانات 4S ERP & CRM بصلاحية قراءة آمنة فقط (Read-Only).",
      assistantSource: "بيانات مباشرة من نظام 4S ERP & CRM",
    },
    en: {
      datasetTitle: "4S ERP & CRM",
      datasetSubtitle: "SQL Server · read-only",
      dataSourceLabel: "Connected to 4S SQL Server",
      capNote: "4S SQL Server · Read-only",
      honestyNote: "Reviewed live queries on the 4S database, read-only.",
      composerDisclaimer: "This assistant is connected live to the 4S ERP & CRM database with safe read-only access.",
      assistantSource: "Live data from 4S ERP & CRM",
    },
  },
};

let currentBackend = "sqlite";
let currentDataSourceLabels = DATA_SOURCE_LABELS.sqlite[currentLang] || DATA_SOURCE_LABELS.sqlite.ar;

function applyDataSourceLabels() {
  const backendLabels = DATA_SOURCE_LABELS[currentBackend] || DATA_SOURCE_LABELS.sqlite;
  currentDataSourceLabels = backendLabels[currentLang] || backendLabels.ar;
  for (const [id, text] of Object.entries(currentDataSourceLabels)) {
    const element = document.getElementById(id);
    if (element) element.textContent = text;
  }
}

function applyLanguage(lang, { persist = true, reload = true } = {}) {
  currentLang = lang === "en" ? "en" : "ar";
  if (persist) {
    try { localStorage.setItem("hm_lang", currentLang); } catch (_) {}
  }
  document.documentElement.setAttribute("lang", currentLang);
  document.documentElement.setAttribute("dir", currentLang === "ar" ? "rtl" : "ltr");
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll("[data-i18n-html]").forEach((el) => { el.innerHTML = t(el.dataset.i18nHtml); });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => { el.title = t(el.dataset.i18nTitle); });
  document.querySelectorAll("[data-i18n-aria]").forEach((el) => { el.setAttribute("aria-label", t(el.dataset.i18nAria)); });
  const langToggle = document.getElementById("langToggle");
  if (langToggle) langToggle.textContent = currentLang === "ar" ? "EN" : "ع";
  applyDataSourceLabels();
  renderChip();
  checkApi();
  const scheme = colorSchemeMeta ? colorSchemeMeta.content : "light dark";
  updateThemeUI(scheme);
  if (reload) loadDashboard();
}

async function checkApi() {
  try {
    const response = await fetch("/health", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("health check failed");
    const body = await response.json();
    setApiState(body.status === "ok", body);
    currentBackend = body.backend;
    applyDataSourceLabels();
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

let currentRole = null;
let currentMe = null;

function renderChip() {
  if (!userChip || !currentMe) return;
  if (currentMe.auth === "session" && currentMe.display_name) {
    const nameKey = `user_${currentMe.username || ""}`;
    const localizedName = I18N[currentLang][nameKey] || currentMe.display_name;
    const roleKey = `role_${currentMe.role || ""}`;
    const localizedRole = I18N[currentLang][roleKey] || currentMe.role_label || currentMe.role;
    userChip.hidden = false;
    userName.textContent = `${localizedName} · ${localizedRole}`;
  } else {
    userChip.hidden = true;
  }
}

function applyIdentity(me) {
  currentRole = me.role || null;
  currentMe = me;
  renderChip();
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
  if (Number.isNaN(date.getTime())) return iso;
  const locale = (typeof currentLang !== "undefined" && currentLang === "en") ? "en-GB" : "ar-EG";
  return date.toLocaleString(locale, { dateStyle: "short", timeStyle: "short" });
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
  askButton.querySelector("span").textContent = t("ask_working");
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
    askButton.querySelector("span").textContent = t("ask_button");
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
    themeLabel.textContent = isDark ? t("theme_dark") : t("theme_light");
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
  const chartsRow = document.getElementById("dashboardCharts");
  const title = document.getElementById("dashboardTitle");
  if (!grid) return;
  try {
    const response = await fetch(`/api/v1/dashboard?lang=${currentLang}`, { headers: { Accept: "application/json", ...authHeaders() } });
    if (!response.ok) {
      if (response.status === 401) checkAuth();
      note.textContent = response.status === 401 ? t("dash_need_key") : t("dash_unavailable");
      return;
    }
    const body = await response.json();
    const panel = body.panel || null;
    if (title && panel && panel.title) title.textContent = panel.title;
    note.textContent = `${t("dash_updated")}: ${formatGeneratedAt(body.generated_at)} · ${t("dash_role")}: ${(panel && panel.role_label) || ROLE_LABELS[body.role] || body.role}`;
    if (headline) {
      headline.replaceChildren(...((panel && panel.headline) || []).map(renderHeadlineStat));
    }
    if (chartsRow) {
      chartsRow.replaceChildren(...((panel && panel.charts) || []).map(renderPanelChart));
    }
    grid.replaceChildren(...body.sections.map(renderDashboardCard));
  } catch (_error) {
    note.textContent = t("dash_error");
  }
}

function renderPanelChart(chart) {
  const card = node("div", "chart-card");
  card.append(node("div", "chart-title", chart.title));
  const max = Math.max(...chart.values.map((v) => Number(v) || 0), 1);
  chart.labels.forEach((label, i) => {
    const value = Number(chart.values[i]) || 0;
    const row = node("div", "chart-row");
    row.append(node("span", "chart-label", label));
    const track = node("span", "chart-bar-track");
    const fill = node("span", "chart-bar-fill");
    fill.style.width = `${Math.max(3, Math.round((value / max) * 100))}%`;
    track.append(fill);
    row.append(track);
    row.append(node("span", "chart-value", `${formatStatValue(value)}${chart.unit ? " " + chart.unit : ""}`));
    card.append(row);
  });
  return card;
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
      list.append(node("li", "dash-more", `+${section.rows.length - 6} ${t("dash_more")}`));
    }
    card.append(list);
  }
  return card;
}

const dashboardRefresh = document.getElementById("dashboardRefresh");
if (dashboardRefresh) dashboardRefresh.addEventListener("click", loadDashboard);
const apiKeyInput = document.getElementById("apiKeyInput");
if (apiKeyInput) apiKeyInput.addEventListener("change", loadDashboard);

// --- Notifications bell ------------------------------------------------------

const bellButton = document.getElementById("bellButton");
const bellBadge = document.getElementById("bellBadge");
const notifDropdown = document.getElementById("notifDropdown");
const notifList = document.getElementById("notifList");
const notifReadAll = document.getElementById("notifReadAll");

function updateBellBadge(unread) {
  if (!bellBadge) return;
  bellBadge.hidden = !unread;
  bellBadge.textContent = unread > 99 ? "99+" : String(unread);
}

async function loadNotifications() {
  if (!bellButton) return;
  try {
    const response = await fetch("/api/v1/notifications", { headers: { Accept: "application/json", ...authHeaders() } });
    if (!response.ok) return; // logged out or key mode without session - stay quiet
    const body = await response.json();
    updateBellBadge(body.unread || 0);
    renderNotifications(body.notifications || []);
  } catch (_) { /* badge stays as-is */ }
}

function renderNotifications(items) {
  if (!notifList) return;
  if (!items.length) {
    notifList.replaceChildren(node("p", "notif-empty", t("notif_empty")));
    return;
  }
  notifList.replaceChildren(...items.map((item) => {
    const row = node("button", `notif-item${item.read ? "" : " is-unread"}`);
    row.type = "button";
    row.append(node("strong", "", item.title));
    row.append(node("small", "", item.body));
    row.append(node("time", "", formatGeneratedAt(item.created_at)));
    row.addEventListener("click", async () => {
      try {
        await fetch(`/api/v1/notifications/${item.id}/read`, { method: "POST", headers: authHeaders() });
      } catch (_) {}
      loadNotifications();
    });
    return row;
  }));
}

if (bellButton && notifDropdown) {
  bellButton.addEventListener("click", () => {
    notifDropdown.hidden = !notifDropdown.hidden;
    if (!notifDropdown.hidden) loadNotifications();
  });
  document.addEventListener("click", (event) => {
    if (!notifDropdown.hidden && !event.target.closest(".bell-wrap")) notifDropdown.hidden = true;
  });
}
if (notifReadAll) {
  notifReadAll.addEventListener("click", async () => {
    try {
      await fetch("/api/v1/notifications/read-all", { method: "POST", headers: authHeaders() });
    } catch (_) {}
    loadNotifications();
  });
}

// --- Document upload ---------------------------------------------------------

const uploadButton = document.getElementById("uploadButton");
const uploadInput = document.getElementById("uploadInput");

function showToast(message, ok = true) {
  const toast = node("div", `toast${ok ? "" : " toast-error"}`, message);
  document.body.append(toast);
  setTimeout(() => toast.classList.add("is-visible"), 10);
  setTimeout(() => { toast.classList.remove("is-visible"); setTimeout(() => toast.remove(), 300); }, 3500);
}

if (uploadButton && uploadInput) {
  uploadButton.addEventListener("click", () => uploadInput.click());
  uploadInput.addEventListener("change", async () => {
    const file = uploadInput.files && uploadInput.files[0];
    uploadInput.value = "";
    if (!file) return;
    const roleScopes = { finance: "finance", hr: "hr", employee_affairs: "hr", executive: "all" };
    const scope = roleScopes[currentRole] || "all";
    const form = new FormData();
    form.append("file", file);
    form.append("scope", scope);
    try {
      const response = await fetch("/api/v1/documents", { method: "POST", headers: authHeaders(), body: form });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        showToast(body.detail || t("upload_failed"), false);
        return;
      }
      showToast(t("upload_done"));
    } catch (_) {
      showToast(t("upload_failed"), false);
    }
  });
}

// --- Language toggle -----------------------------------------------------------

const langToggle = document.getElementById("langToggle");
if (langToggle) {
  langToggle.addEventListener("click", () => {
    applyLanguage(currentLang === "ar" ? "en" : "ar");
  });
}

initTheme();
applyLanguage(currentLang, { persist: false, reload: false });
checkApi();
checkAuth().then(() => {
  loadDashboard();
  loadNotifications();
});
setInterval(loadNotifications, 60000);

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
