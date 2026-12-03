"""Approval workflow agent: employees file requests, managers decide them.

Requests (leave, expense sign-off, generic approvals) are recorded in a small
append-only store. Any role may file a request and check their own; HR and
executive roles list all pending requests and approve or reject them. No LLM
involved: the agent extracts the request text, stores it, and answers with
the real status from the store.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.rbac import Role

REQUEST_TERMS = ("طلب", "أطلب", "اطلب", "عايز أقدم", "أقدم", "اقدم", "بقدم")
STATUS_TERMS = ("طلباتي", "حالة طلبي", "حالة الطلب", "طلبات قدمتها", "قدمتها")
PENDING_TERMS = ("المعلقة", "المعلّقة", "المنتظرة", "قيد الانتظار", "pending")

KIND_KEYWORDS = (
    ("leave_request", ("إجازة", "اجازة", "إجازات")),
    ("expense_approval", ("مصروف", "مصاريف", "دفع", "مبلغ", "فاتورة", "سداد")),
    ("purchase_approval", ("شراء", "مشتريات", "أمر شراء", "توريد")),
)

DECISION_ROLES = {"hr", "executive"}


@dataclass
class Approval:
    id: str
    kind: str
    summary: str
    requester: str
    requester_role: str
    status: str
    created_at: str
    decided_by: str | None = None
    decided_at: str | None = None


class ApprovalStore:
    """SQLite-backed store; a request once written is never edited except its decision."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    requester TEXT NOT NULL,
                    requester_role TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL,
                    decided_by TEXT,
                    decided_at TEXT
                )"""
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> Approval:
        return Approval(**dict(row))

    def create(self, kind: str, summary: str, requester: str, requester_role: str) -> Approval:
        approval = Approval(
            id=f"APR-{uuid4().hex[:8]}",
            kind=kind,
            summary=summary,
            requester=requester,
            requester_role=requester_role,
            status="pending",
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO approvals (id, kind, summary, requester, requester_role, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (approval.id, approval.kind, approval.summary, approval.requester,
                 approval.requester_role, approval.status, approval.created_at),
            )
        return approval

    def list(self, requester: str | None = None, status: str | None = None) -> list[Approval]:
        clauses, params = [], []
        if requester is not None:
            clauses.append("requester = ?")
            params.append(requester)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM approvals{where} ORDER BY created_at DESC", params).fetchall()
        return [self._row_to_approval(r) for r in rows]

    def get(self, approval_id: str) -> Approval | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return self._row_to_approval(row) if row else None

    def decide(self, approval_id: str, decision: str, decided_by: str) -> Approval | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if row is None or row["status"] != "pending":
                return self._row_to_approval(row) if row else None
            conn.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
                (decision, decided_by, datetime.now(timezone.utc).isoformat(timespec="seconds"), approval_id),
            )
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return self._row_to_approval(row)


STATUS_LABELS = {"pending": "قيد الانتظار", "approved": "مقبول", "rejected": "مرفوض"}
ROLE_LABELS = {"hr": "الموارد البشرية", "executive": "الإدارة التنفيذية",
               "finance": "المالية", "employee_affairs": "شؤون الموظفين"}


def present(approval: Approval) -> dict:
    """Display shape: role labels, never the raw access key or session id."""
    return {
        "id": approval.id,
        "kind": KIND_LABELS.get(approval.kind, approval.kind),
        "summary": approval.summary,
        "requester": ROLE_LABELS.get(approval.requester_role, approval.requester_role),
        "status": STATUS_LABELS.get(approval.status, approval.status),
        "created_at": approval.created_at,
        "decided_by": ROLE_LABELS.get(approval.decided_by or "", approval.decided_by) if approval.decided_by else None,
        "decided_at": approval.decided_at,
    }
KIND_LABELS = {"leave_request": "طلب إجازة", "expense_approval": "اعتماد مصروف",
               "purchase_approval": "اعتماد شراء", "general_request": "طلب عام"}


class ApprovalAgent:
    def __init__(self, store: ApprovalStore):
        self.store = store

    @staticmethod
    def looks_like_approval(question: str) -> bool:
        lowered = question.casefold()
        if any(t in lowered for t in STATUS_TERMS + PENDING_TERMS):
            return True
        has_request_word = any(t in lowered for t in REQUEST_TERMS)
        has_kind = any(kw in lowered for _, kws in KIND_KEYWORDS for kw in kws)
        return has_request_word and has_kind

    @staticmethod
    def _detect_kind(question: str) -> str:
        lowered = question.casefold()
        for kind, keywords in KIND_KEYWORDS:
            if any(kw in lowered for kw in keywords):
                return kind
        return "general_request"

    @staticmethod
    def _describe(approval: Approval) -> str:
        line = (f"{approval.id}: {KIND_LABELS.get(approval.kind, approval.kind)} - "
                f"{approval.summary} ({STATUS_LABELS.get(approval.status, approval.status)})")
        if approval.decided_by:
            line += f" بواسطة {ROLE_LABELS.get(approval.decided_by, approval.decided_by)}"
        return line

    @staticmethod
    def _clean_summary(question: str) -> str:
        summary = re.sub(r"\s+", " ", question.strip().rstrip("؟?")).strip()
        for lead in ("عايز أقدم", "أقدم", "اقدم", "بقدم", "أطلب", "اطلب", "طلب"):
            if summary.startswith(lead):
                summary = summary[len(lead):].strip(" ،,:")
                break
        return summary or question.strip()

    def handle(self, question: str, role: Role, session: str) -> dict:
        """File a request or answer a status query. Returns answer/data/notes."""
        lowered = question.casefold()
        notes = [{"step": "route_approval", "component": "approval_agent", "status": "completed",
                  "detail": "Question is an approval workflow request; handled by the approval agent, no model involved."}]

        if any(t in lowered for t in STATUS_TERMS + PENDING_TERMS):
            mine_only = role.name not in DECISION_ROLES
            approvals = self.store.list(requester=session if mine_only else None,
                                        status="pending" if any(t in lowered for t in PENDING_TERMS) else None)
            if not approvals:
                answer = "مفيش طلبات " + ("معلقة حالياً." if "pending" in lowered or "معلقة" in lowered or "المنتظرة" in lowered else "مسجلة ليك.")
            else:
                listing = "\n".join(f"- {self._describe(a)}" for a in approvals[:10])
                scope = "كل" if not mine_only else "طلباتك"
                answer = f"{scope} الطلبات ({len(approvals)}):\n{listing}"
            return {"answer": answer,
                    "data": [present(a) for a in approvals],
                    "intent": "approval_status", "notes": notes}

        kind = self._detect_kind(question)
        summary = self._clean_summary(question)
        approval = self.store.create(kind=kind, summary=summary, requester=session, requester_role=role.name)
        answer = (f"تم تسجيل {KIND_LABELS.get(kind, 'الطلب')} برقم {approval.id}: {summary}.\n"
                  f"الحالة: {STATUS_LABELS['pending']} - هيوصل للموارد البشرية/الإدارة للاعتماد. "
                  f"تقدر تتابع حالته بسؤالك عن 'طلباتي'.")
        notes.append({"step": "create_approval", "component": "approval_agent", "status": "completed",
                      "detail": f"Stored request {approval.id} as pending for session '{session}'."})
        return {"answer": answer, "data": [present(approval)], "intent": "approval_created", "notes": notes}
