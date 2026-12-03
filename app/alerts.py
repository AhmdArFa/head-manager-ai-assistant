"""Alerts and subscriptions: threshold rules over role-scoped queries.

Each rule is a reviewed read-only SELECT evaluated through the role's
restricted access, exactly like the dashboard. A session subscribes to the
rules it cares about; unsubscribed sessions see the rules that currently
trigger. No LLM is involved: numbers come from executed queries only.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from app.db import DatabaseBackend
from app.rbac import Role


@dataclass(frozen=True)
class AlertRule:
    id: str
    title: str
    description: str
    sql: str
    # triggered when the row count exceeds min_rows, or (for single-row count
    # queries) when the first numeric cell compares true against threshold
    threshold: float | None = None
    compare: str = "rows>0"  # rows>0 | value> | value==


RULES: list[AlertRule] = [
    AlertRule(
        id="large_expense",
        title="مصروف كبير",
        description="أي مصروف واحد يتعدى 10,000 جنيه",
        sql="SELECT department, category, amount, expense_date FROM expenses WHERE amount > 10000 ORDER BY amount DESC",
        compare="rows>0",
    ),
    AlertRule(
        id="open_tasks",
        title="مهام مفتوحة كثيرة",
        description="عدد المهام المفتوحة/الجارية يتعدى 5",
        sql="SELECT COUNT(*) AS n FROM tasks WHERE status IN ('open', 'in_progress')",
        threshold=5,
        compare="value>",
    ),
    AlertRule(
        id="stalled_projects",
        title="مشاريع متوقفة",
        description="مشاريع بحالة on_hold",
        sql="SELECT name, owner_department FROM projects WHERE status = 'on_hold' ORDER BY name",
        compare="rows>0",
    ),
]

_RULE_MAP = {rule.id: rule for rule in RULES}


@dataclass
class Alert:
    rule_id: str
    title: str
    detail: str
    rows: list[dict] = field(default_factory=list)


class AlertManager:
    def __init__(self, db: DatabaseBackend):
        self.db = db
        self._subscriptions: dict[str, set[str]] = {}
        self._lock = threading.Lock()

    def subscribe(self, session: str, rule_id: str, subscribed: bool = True) -> bool:
        if rule_id not in _RULE_MAP:
            return False
        with self._lock:
            subs = self._subscriptions.setdefault(session, set())
            if subscribed:
                subs.add(rule_id)
            else:
                subs.discard(rule_id)
        return True

    def subscriptions(self, session: str) -> list[str]:
        with self._lock:
            return sorted(self._subscriptions.get(session, set()))

    def _evaluate(self, rule: AlertRule, role: Role) -> Alert | None:
        try:
            rows, _ = self.db.execute_scoped(rule.sql, role)
        except Exception:
            return None  # the role cannot read the rule's tables
        if rule.compare == "rows>0":
            triggered = len(rows) > 0
        else:
            value = float(next(iter(rows[0].values()))) if rows else 0.0
            triggered = value > (rule.threshold or 0) if rule.compare == "value>" else value == (rule.threshold or 0)
        if not triggered:
            return None
        if rule.compare == "rows>0":
            preview = "؛ ".join(
                "، ".join(f"{k}: {v}" for k, v in row.items()) for row in rows[:3]
            )
            detail = f"{rule.description}. ({len(rows)} نتيجة: {preview})"
        else:
            detail = f"{rule.description}. القيمة الحالية: {next(iter(rows[0].values()))}"
        return Alert(rule_id=rule.id, title=rule.title, detail=detail, rows=rows[:10])

    def evaluate(self, role: Role, session: str) -> list[Alert]:
        subs = self.subscriptions(session)
        rules = [_RULE_MAP[rid] for rid in subs] if subs else RULES
        alerts = []
        for rule in rules:
            alert = self._evaluate(rule, role)
            if alert is not None:
                alerts.append(alert)
        return alerts

    def catalog(self) -> list[dict]:
        return [{"id": r.id, "title": r.title, "description": r.description} for r in RULES]
