import json
import os
import re
from typing import Any

import httpx

_ARABIC_INDIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def numbers_in_text(text: str) -> set[float]:
    text = text.translate(_ARABIC_INDIC_DIGITS).replace(",", "")
    out: set[float] = set()
    for match in re.findall(r"\d+(?:\.\d+)?", text):
        try:
            out.add(float(match))
        except ValueError:
            pass
    return out


def numbers_in_rows(rows: list[dict[str, Any]]) -> set[float]:
    """Numbers a composed answer may mention: every value in the rows, plus the row count."""
    numbers: set[float] = {float(len(rows))}
    for row in rows[:15]:
        for value in row.values():
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                numbers.add(float(value))
            elif isinstance(value, str):
                numbers |= numbers_in_text(value)
    return numbers

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OLLAMA_MODEL = "qwen2.5:3b"

INTENT_DESCRIPTIONS = {
    "employee_count": "Total number/count of employees in the company (عدد الموظفين الإجمالي)",
    "employee_directory": "List or names of all employees and their titles/departments (دليل وأسماء الموظفين)",
    "department_employees": "Employees working in a specific department like Engineering, Sales, Finance, Operations, etc. (موظفين قسم معين)",
    "department_distribution": "Distribution/breakdown of employee headcount across departments (توزيع الموظفين وحجم الأقسام)",
    "project_status": "Projects list, project statuses, active/planned/completed projects (حالة المشاريع)",
    "open_tasks": "Open tasks, tickets, issues, or complaints needing attention (المهام المفتوحة والتذاكر والشكاوى)",
    "tickets_by_department": "Distribution of CRM tickets or complaints by department (توزيع الشكاوى والتذاكر على الأقسام)",
    "customer_count": "Total number of customers/clients (عدد العملاء)",
    "crm_leads": "CRM leads, potential customers, sales opportunities (العملاء المحتملين والفرص البيعية)",
    "receivables_summary": "Total receivables, customer debts, money owed to the company (إجمالي المديونيات والأرصدة المدينة والمستحقات)",
    "top_debtors": "Top debtors, customers who owe the largest amounts/balances (أعلى وأكبر العملاء مديونية)",
    "employee_penalties": "Employee penalties, deductions, disciplinary actions, violations (الجزاءات والخصومات والمخالفات الإدارية)",
    "recent_sales_orders": "Recent sales orders, latest sales transactions (أحدث أوامر البيع والمبيعات)",
    "company_overview": "General executive summary, broad overview of the company status, or open greeting/status check (ملخص عام عن وضع الشركة أو سؤال عام عن حالة الشغل)",
    "unsupported": "Unrelated question or data not in HR, projects, tasks, CRM, sales, or finance receivables",
}


class OllamaClient:
    """Local Ollama client for open-question intent routing and grounded Egyptian Arabic answer generation."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        enabled: bool | None = None,
        timeout: float | None = None,
    ):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL)).rstrip("/")
        self.preferred_model = model or os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL)
        if enabled is None:
            env_enabled = os.getenv("OLLAMA_ENABLED", "true").strip().lower()
            self.enabled = env_enabled not in ("0", "false", "no", "off")
        else:
            self.enabled = enabled
        self.timeout = timeout or float(os.getenv("OLLAMA_TIMEOUT", "25.0"))

    def resolve_model(self) -> str | None:
        """Returns the active Ollama model name if Ollama is reachable and has a model installed."""
        if not self.enabled:
            return None
        try:
            with httpx.Client(timeout=2.5) as client:
                resp = client.get(f"{self.base_url}/api/tags")
                if resp.status_code != 200:
                    return None
                models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
                if not models:
                    return None
                if self.preferred_model in models:
                    return self.preferred_model
                for m in models:
                    if m.startswith(self.preferred_model.split(":")[0]):
                        return m
                return models[0]
        except Exception:
            return None

    def classify_intent(self, question: str, department_keys: list[str]) -> tuple[str, str | None, str | None]:
        """
        Uses Ollama to classify an open/free-form question into a catalog intent and optional department.
        Returns (intent, department_key, model_used).
        """
        model = self.resolve_model()
        if not model:
            return "unsupported", None, None

        intents_block = "\n".join(f'- "{k}": {v}' for k, v in INTENT_DESCRIPTIONS.items())
        depts_block = ", ".join(sorted(set(department_keys)))

        system_prompt = (
            "You are an intent classifier for a company executive AI assistant.\n"
            "Classify the user's question into EXACTLY ONE of the following intents:\n"
            f"{intents_block}\n\n"
            "If the intent is 'department_employees', also extract 'department' matching one of: "
            f"[{depts_block}] (or null if none matches).\n"
            "Respond ONLY with valid JSON in this exact schema:\n"
            '{"intent": "<intent_name>", "department": "<department_or_null>"}'
        )

        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": model,
                        "stream": False,
                        "format": "json",
                        "options": {"temperature": 0.0},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": question},
                        ],
                    },
                )
                if resp.status_code != 200:
                    return "unsupported", None, None
                content = resp.json().get("message", {}).get("content", "{}")
                parsed = json.loads(content)
                intent = str(parsed.get("intent") or "unsupported").strip()
                if intent not in INTENT_DESCRIPTIONS:
                    intent = "unsupported"
                dept = parsed.get("department")
                dept_str = str(dept).strip().casefold() if isinstance(dept, str) and dept.strip() else None
                return intent, dept_str, model
        except Exception:
            return "unsupported", None, None

    def compose_answer(
        self,
        question: str,
        intent: str,
        rows: list[dict[str, Any]],
        fallback_answer: str,
    ) -> tuple[str, str | None]:
        """
        Uses Ollama to formulate a natural Egyptian Arabic executive answer grounded strictly in `rows`.
        Returns (answer_text, model_used). Falls back to `fallback_answer` on error.
        """
        model = self.resolve_model()
        if not model:
            return fallback_answer, None

        data_preview = json.dumps(rows[:15], ensure_ascii=False, default=str)
        system_prompt = (
            "أنت 'المساعد التنفيذي للإدارة' (Head Manager AI Assistant).\n"
            "مهمتك الرد على سؤال المدير باللهجة المصرية الاحترافية والطبيعية (Colloquial Egyptian Arabic) بناءً فقط على البيانات المرفقة من قاعدة البيانات.\n"
            "قواعد صارمة:\n"
            "1. اعتمد 100% على الأرقام والأسماء الموجودة في (بيانات قاعدة البيانات) و(الملخص المرجعي) فقط. لا تخترع أو تخمن أي أرقام أو أسماء من عندك نهائياً.\n"
            "2. احتفظ بأسماء الموظفين والأقسام والمشاريع والحالات كما هي في البيانات.\n"
            "3. اجعل الرد مباشراً، واضحاً، ومختصراً (من جملة إلى 3 جمل) ومناسباً لمدير تنفيذي، وجاوب على زاوية السؤال المطروح بالضبط.\n"
            "4. إذا كان السؤال خارج نطاق البيانات المتاحة (intent = unsupported)، اعتذر بلطف باللهجة المصرية ووضح أنك تقدر تساعده في بيانات الموظفين، الأقسام، المشاريع، المهام والتذاكر، العملاء، المبيعات، والمديونيات.\n"
            "5. لو النتيجة فيها أكتر من صف (زي تجميعة لكل قسم)، اذكر كل الصفوف بقيمها، متلخصهاش في رقم واحد."
        )

        user_prompt = (
            f"سؤال المدير: {question}\n"
            f"نوع الاستعلام (Intent): {intent}\n"
            f"عدد السجلات المستخرجة: {len(rows)}\n"
            f"الملخص المرجعي الدقيق للبيانات: {fallback_answer}\n"
            f"بيانات قاعدة البيانات (JSON): {data_preview}\n\n"
            "اكتب الرد النهائي للمدير باللهجة المصرية الاحترافية مباشرة بدون مقدمات:"
        )

        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(
                    f"{self.base_url}/api/chat",
                    json={
                        "model": model,
                        "stream": False,
                        "options": {"temperature": 0.2},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                if resp.status_code != 200:
                    return fallback_answer, None
                answer = resp.json().get("message", {}).get("content", "").strip()
                if not answer:
                    return fallback_answer, None
                return answer, model
        except Exception:
            return fallback_answer, None


SQL_SYSTEM_PROMPT = (
    "You translate a manager's question (English or Arabic) into ONE read-only SQL SELECT statement.\n"
    "Dialect: {dialect}.\n"
    "Use ONLY these tables and columns:\n{schema}\n\n"
    "Rules:\n"
    "- Output a single SELECT (or WITH ... SELECT). Never modify data, never use PRAGMA, never reference other tables.\n"
    "- Do not use schema prefixes. Add a LIMIT (or TOP for sql server) of at most {max_rows}.\n"
    "- Filter values must use the STORED formats listed after the schema, not the words the user said "
    "(month and day names, Arabic month names, Arabic digits, translated department names).\n"
    "- For 'per department' / 'لكل قسم' questions, GROUP BY the department column and return one row per department, not a single total.\n"
    "- Use only the tables the question needs. Never JOIN a table whose columns the question does not ask for.\n"
    "- If the question cannot be answered with these tables and columns, set sql to null.\n"
    'Respond ONLY with JSON: {{"sql": "<statement or null>"}}'
)


def _generate_sql(
    self: "OllamaClient",
    question: str,
    schema_text: str,
    dialect: str,
    max_rows: int,
    previous_sql: str | None = None,
    error: str | None = None,
    context: str | None = None,
) -> tuple[str | None, str | None]:
    """Ask the local model for a SELECT statement. Returns (sql_or_None, model_used).

    The output is untrusted text; app.sql_guard validates it before any execution.
    """
    model = self.resolve_model()
    if not model:
        return None, None
    user = question
    if context:
        user = (f"Earlier in this conversation, a related question was answered with this SQL:\n{context}\n\n"
                f"Current question (a follow-up may refer to the earlier query): {question}")
    if previous_sql and error:
        user = f"{question}\n\nYour previous SQL failed.\nSQL: {previous_sql}\nError: {error}\nReturn a corrected statement."
    try:
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                f"{self.base_url}/api/chat",
                json={
                    "model": model,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0.0},
                    "messages": [
                        {
                            "role": "system",
                            "content": SQL_SYSTEM_PROMPT.format(
                                dialect=dialect, schema=schema_text, max_rows=max_rows
                            ),
                        },
                        {"role": "user", "content": user},
                    ],
                },
            )
            if resp.status_code != 200:
                return None, None
            parsed = json.loads(resp.json().get("message", {}).get("content", "{}"))
            sql = parsed.get("sql")
            if not isinstance(sql, str) or not sql.strip() or sql.strip().lower() == "null":
                return None, model
            return sql.strip(), model
    except Exception:
        return None, None


OllamaClient.generate_sql = _generate_sql
