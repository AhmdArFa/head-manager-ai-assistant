from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any
from uuid import uuid4

DEFAULT_AUDIT_LOG_PATH = Path("data/audit_log.jsonl")
DEFAULT_REVIEW_QUEUE_PATH = Path("data/review_queue.jsonl")


class AuditStore:
    """Thread-safe append-only JSONL persistence for executive audit logs and review items."""

    def __init__(
        self,
        audit_path: str | Path | None = None,
        review_path: str | Path | None = None,
    ):
        self.audit_path = Path(
            audit_path
            if audit_path is not None
            else os.getenv("AUDIT_LOG_PATH", str(DEFAULT_AUDIT_LOG_PATH))
        ).expanduser()
        self.review_path = Path(
            review_path
            if review_path is not None
            else os.getenv("REVIEW_QUEUE_PATH", str(DEFAULT_REVIEW_QUEUE_PATH))
        ).expanduser()
        self._lock = threading.Lock()

    def _append(self, path: Path, record: dict[str, Any]) -> None:
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def _read_recent(self, path: Path, limit: int = 50) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        items: list[dict[str, Any]] = []
        with self._lock:
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        items.append(json.loads(stripped))
                    except json.JSONDecodeError:
                        continue
        return list(reversed(items[-limit:]))

    def record_event(
        self,
        *,
        request_id: str,
        role: str,
        agent: str,
        intent: str,
        question: str,
        sql: str | None,
        row_count: int,
        duration_ms: float,
        status: str,
    ) -> None:
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id,
            "role": role,
            "agent": agent,
            "intent": intent,
            "question": question,
            "sql": sql,
            "row_count": row_count,
            "duration_ms": duration_ms,
            "status": status,
        }
        self._append(self.audit_path, record)

    def record_review(
        self,
        *,
        role: str,
        question: str,
        reason: str,
        generated_sql: str | None = None,
        backend_type: str = "sqlite",
    ) -> str:
        review_id = str(uuid4())[:8]
        record = {
            "review_id": review_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "role": role,
            "question": question,
            "generated_sql": generated_sql,
            "reason": reason,
            "backend_type": backend_type,
            "status": "pending_review",
        }
        self._append(self.review_path, record)
        return review_id

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._read_recent(self.audit_path, limit=limit)

    def list_reviews(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._read_recent(self.review_path, limit=limit)
