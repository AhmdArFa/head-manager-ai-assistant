# Head Manager AI Assistant

[![CI](https://github.com/AhmdArFa/head-manager-ai-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/AhmdArFa/head-manager-ai-assistant/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

A role-aware, multi-agent company assistant. A department head asks any question in English or Egyptian Arabic. A Chief Orchestrator routes it to a specialist agent, and every answer comes back with its evidence: the SQL that ran, the rows, or the cited document passages.

- **Data agent, open text-to-SQL.** A local LLM (Ollama) writes its own `SELECT` for questions no one planned for. A validator and a restricted database connection make sure it can only read what the caller's role allows.
- **Document agent (RAG).** Answers policy questions from company documents (English and Arabic) with numbered citations. Documents are filtered by role before retrieval.
- **Report agent.** Ask for a report about a department (or the whole company) and it compiles one from real read-only queries: people, projects, tasks, expenses, payroll - only what the caller's role may read.
- **Role panels.** `GET /api/v1/dashboard` returns a panel per role - a title, headline stats and ordered sections for what that role cares about (finance: expenses, payroll, pending financial approvals; HR: headcount, open tasks, pending requests to decide; employee affairs: headcount only; executive: everything) - each with the query behind it.
- **Role-based access control at the data level.** The finance head sees finance data, employee affairs sees only the employee directory, HR sees what HR needs. This is enforced in the database layer, not in the UI.
- **Honest failure.** Unclear, unanswerable or unsafe requests are refused and traced. Nothing is guessed.

> **Data notice:** the included database and documents are clearly synthetic demo data. This project does not connect to any real company system unless you configure one.

## Architecture

```text
Client (X-API-Key) -> FastAPI -> role resolved from the key
                              -> Chief Orchestrator
                                   |-- policy question -> Document agent (BM25 retrieval + citations, role-filtered)
                                   '-- everything else -> Data agent
                                          1. LLM writes a SELECT from the role's visible schema
                                          2. sql_guard validates it (SELECT only, allowlisted tables, no schema prefixes)
                                          3. runs read-only through the role's restricted views, row limit applied
                                          4. answer composed only from the returned rows
                                          fallback (no model, or refused): reviewed query catalog
```

## How access control works

The role comes from a server-side key (`API_KEYS=key:role,...`), never from the request body.

| Role | Can read |
| --- | --- |
| `executive` | everything |
| `hr` | employees (all columns), payroll, projects, tasks, HR policy documents |
| `employee_affairs` | employees: `id, name, department, title` only. HR policy documents |
| `finance` | expenses, payroll, employees (`id, name, department` only), projects owned by Finance, finance policy documents |

Layers, from outside in:

1. **Schema shown to the model** lists only the tables and columns of the role.
2. **`app/sql_guard.py`** accepts exactly one `SELECT`/`WITH`, rejects writes, `PRAGMA`, `ATTACH`, multiple statements, system tables and schema-qualified names, and any table outside the role.
3. **Restricted views.** On SQLite, each permitted table is shadowed by a temp view with only the allowed columns and rows (`row_filter`), on a read-only connection with an authorizer that denies everything except `SELECT`. `SELECT *` still cannot return a hidden column or row.
4. **Row limit** (default 100) with a `truncated` flag.
5. **Documents** carry a `<!-- scope: hr -->` header and are filtered per role before ranking, so a role never sees a citation it should not.

Roles live in `app/rbac.py`, or in your own JSON file via `ROLES_FILE` (tables, columns, row filters, document scopes). With SQL Server the table allowlist is enforced by the validator; use per-role database accounts or views for column and row limits there.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate              # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env                   # then edit
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/> for the demo UI or `/docs` for the API. Without Ollama the app still runs and answers a fixed set of reviewed questions. With Ollama (`ollama pull qwen2.5:3b`) it answers open questions.

### Login (demo users)

The served app seeds four demo logins, one per role (set `SEED_DEMO_USERS` handling in `app/main.py`; tests never seed them):

| username | password | role panel |
| --- | --- | --- |
| `exec` | `demo1234` | الإدارة التنفيذية |
| `hr` | `demo1234` | الموارد البشرية |
| `finance` | `demo1234` | المالية |
| `affairs` | `demo1234` | شؤون الموظفين |

`POST /api/v1/auth/login` returns a bearer token (server-side session, 12h); send it as `Authorization: Bearer <token>`. `GET /api/v1/auth/me` identifies the caller, `POST /api/v1/auth/logout` ends the session. Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes. API keys (`X-API-Key`) still work as a fallback; with neither users nor `API_KEYS` the app runs in open demo mode as `executive`.

### Choosing the LLM model

`OLLAMA_MODEL` picks the local model (default `qwen2.5:3b`).

- **Recommended for demos: `qwen2.5:3b`** (`ollama pull qwen2.5:3b`). Noticeably better Arabic phrasing and fewer useless JOINs in text-to-SQL than the 1.5b. Needs ~3 GB RAM free.
- `qwen2.5:1.5b` works on weak machines but produces awkward Arabic prose and the occasional needless JOIN; the grounding guard keeps its numbers honest either way.
- Generation settings are fixed inside the app (intent classification at temperature 0, answer composition at 0.2, SQL at 0) and need no per-model tuning between these two.

Every model answer passes the response-crafting guard: a composed reply is kept only when every number in it exists in the executed rows or cited passages.

Call the API with a role key:

```bash
export API_KEYS=fin-key:finance,hr-key:hr,aff-key:employee_affairs
uvicorn app.main:app &
curl -X POST http://127.0.0.1:8000/api/v1/ask \
  -H 'Content-Type: application/json' -H 'X-API-Key: fin-key' \
  -d '{"question":"What is our total payroll for October 2026?"}'
```

The response includes `answer`, `data`, `sources[].sql`, `citations`, the `role` used and a step-by-step `trace`. `GET /api/v1/whoami` shows what a key can reach. If `API_KEYS` is empty the app runs in open demo mode as `executive`.

### Docker

```bash
docker compose up --build
docker compose exec ollama ollama pull qwen2.5:3b
```

### SQL Server (optional)

```bash
pip install -r requirements-mssql.txt   # needs the Microsoft ODBC driver
export DB_TYPE=mssql SQL_SERVER=servers.vo.technology SQL_PORT=4321 SQL_DATABASE=... SQL_USER=... SQL_PASSWORD=...
```

Use a read-only database account.

## Tests and linting

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

The suite runs offline with a scripted fake LLM: validator attacks, role isolation at the database layer, the repair loop, row limits, document filtering and the HTTP API.

## Project layout

```text
app/
  main.py                FastAPI app, API-key to role resolution
  orchestrator.py        Routes to the document or data agent, builds the trace and audit log
  rbac.py                Roles, table/column/row policies, API key loading
  sql_guard.py           Validator for model-written SQL
  db.py                  Schema/seed, role-scoped read-only execution, SQL Server client
  llm.py                 Ollama client: intent routing, SQL generation, grounded answers
  agents/
    sql_agent.py         Open text-to-SQL with validation and one repair attempt
    data_agent.py        Text-to-SQL first, reviewed query catalog as fallback
    rag_agent.py         Role-filtered retrieval with citations
knowledge/               Synthetic policy documents with scope headers (English and Arabic)
demo/                    Static UI (shows SQL, citations, role)
docs/                    PRD and roadmap
tests/                   pytest suite
```

## Limits

- Small local models write imperfect SQL. Failed queries get one repair attempt, then the request falls back to the reviewed catalog or is refused. Accuracy depends on the model you run.
- Retrieval is keyword based (BM25). Embeddings are a natural next step.
- The demo key map is for development. Use a real identity provider before exposing it.

See [docs/roadmap.md](docs/roadmap.md) for what is next.


## New capabilities

- **Approval workflow agent**: employees file requests in plain Arabic ("عايز أقدم طلب إجازة 3 أيام"). Requests are stored and stay pending until an hr/executive key decides them: `GET /api/v1/approvals`, `POST /api/v1/approvals/{id}/decision` (`{"decision": "approved"|"rejected"}`).
- **Alerts & subscriptions**: threshold rules over role-scoped read-only queries (large expenses, many open tasks, stalled projects). `GET /api/v1/alerts` lists triggered rules; `POST /api/v1/alerts/subscriptions` (`{"rule_id", "subscribed"}`) subscribes a session.
- **Report export**: `POST /api/v1/reports/export` (`{"question": "تقرير قسم الهندسة", "format": "csv|xlsx|pdf"}`) downloads the role-scoped report. CSV always works; xlsx needs openpyxl; PDF needs reportlab + arabic-reshaper + python-bidi.
- **Conversation memory**: each API key (or `session_id` in the ask body) has its own short history; follow-up questions resolve against earlier turns. `GET/DELETE /api/v1/conversation`.
- **Daily dashboard / role panels**: `GET /api/v1/dashboard` powers the role panel in the demo UI (headline stats + sections), role-scoped and deterministic. Pending approvals from the approval store appear on the hr/executive and finance panels under the same rules as the approvals API.
- **Response-crafting agent**: one style layer inside the orchestrator polishes phrasing for data and document answers. It never adds content: every number in a composed answer must exist in the executed rows or retrieved passages (citation markers included), otherwise the answer falls back to the exact grounded template.
- **Audit & review logs** (executive only): `GET /api/v1/audit`, `GET /api/v1/reviews`.
- **Scheduled reports**: say "ابعتلي تقرير المالية كل جمعة" in chat (or `POST /api/v1/schedules` with `{"question": ...}`) and the report agent builds that report under your role every due time (daily / weekly on a named weekday / monthly, Arabic and English cadences). `GET /api/v1/schedules` lists your schedules and the generated reports; `DELETE /api/v1/schedules/{id}` cancels. Firing is evaluated lazily on the endpoints and by a background thread in the live app; each fired report also creates a notification.
- **Document upload to RAG**: `POST /api/v1/documents` (multipart: `file` + `scope`) indexes an uploaded policy document (.txt/.md/.pdf, up to 2 MB, UTF-8 text) into the same scoped corpus as the built-in policies, so it is answerable with citations immediately. Scope choices follow the uploader's role (hr publishes hr/all, finance finance/all, executive anything); `GET /api/v1/documents` lists what your role may read. Every upload is recorded in the audit log.
- **Notification center**: approval decisions, fired alert rules and finished scheduled reports create stored notifications for the right user/role: `GET /api/v1/notifications`, `POST /api/v1/notifications/{id}/read`, `POST /api/v1/notifications/read-all`. The demo UI shows a bell with an unread badge and a dropdown. Email sits behind an `EmailNotifier` interface; without SMTP credentials the demo uses a stub that records outgoing mail instead of sending it.
- **Panel charts**: each role panel carries at least one bar chart built from the same role-scoped queries (expenses over months for executive/finance, headcount by department for executive/hr/employee_affairs), rendered in the demo UI.
- **Arabic/English interface toggle**: the demo UI switches fully between Arabic RTL and English LTR (persisted in the browser); `GET /api/v1/dashboard?lang=en` localizes the panel itself (titles, notes, headline labels, chart titles). Data content stays as stored.
