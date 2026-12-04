from __future__ import annotations

import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class ConversationTurn:
    question: str
    intent: str
    answer: str
    sql: str | None = None
    tables: tuple[str, ...] = ()


class ConversationStore:
    """Thread-safe, role-isolated in-memory conversation history for follow-up questions."""

    def __init__(
        self,
        max_sessions: int = 200,
        max_turns: int = 5,
        ttl_seconds: float = 3600.0,
    ):
        self.max_sessions = max_sessions
        self.max_turns = max_turns
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._sessions: dict[tuple[str, str], tuple[float, list[ConversationTurn]]] = {}

    def _evict_expired(self, now: float) -> None:
        expired = [k for k, (ts, _) in self._sessions.items() if (now - ts) >= self.ttl_seconds]
        for k in expired:
            del self._sessions[k]

    def get_turns(self, session_id: str | None, role_name: str) -> list[ConversationTurn]:
        if not session_id:
            return []
        now = time.monotonic()
        with self._lock:
            self._evict_expired(now)
            entry = self._sessions.get((session_id, role_name))
            if entry is None:
                return []
            return list(entry[1])

    def append(self, session_id: str | None, role_name: str, turn: ConversationTurn) -> None:
        if not session_id:
            return
        now = time.monotonic()
        key = (session_id, role_name)
        with self._lock:
            self._evict_expired(now)
            _, turns = self._sessions.get(key, (now, []))
            updated = (turns + [turn])[-self.max_turns :]
            self._sessions[key] = (now, updated)
            if len(self._sessions) > self.max_sessions:
                oldest_key = min(self._sessions, key=lambda k: self._sessions[k][0])
                del self._sessions[oldest_key]

    def clear(self, session_id: str | None, role_name: str) -> None:
        if not session_id:
            return
        with self._lock:
            self._sessions.pop((session_id, role_name), None)

    def format_history(self, session_id: str | None, role_name: str, limit: int = 3) -> str:
        turns = self.get_turns(session_id, role_name)[-limit:]
        if not turns:
            return ""
        parts: list[str] = []
        for idx, t in enumerate(turns, 1):
            line = f"Turn {idx} Q: {t.question}\nTurn {idx} A: {t.answer}"
            if t.sql:
                line += f"\nTurn {idx} SQL: {t.sql}"
            parts.append(line)
        return "\n".join(parts)
