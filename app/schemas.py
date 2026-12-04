from typing import Any, Literal

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000, description="Company question")
    session_id: str | None = Field(default=None, max_length=128, description="Conversation session ID")


class SourceEvidence(BaseModel):
    table: str
    query_id: str
    row_count: int
    sql: str | None = None
    truncated: bool = False


class Citation(BaseModel):
    id: int
    document: str
    section: str
    score: float
    excerpt: str


class TraceStep(BaseModel):
    step: str
    component: str
    status: Literal["completed", "skipped", "rejected"]
    detail: str


class AskResponse(BaseModel):
    request_id: str
    question: str
    role: str = "executive"
    agent: str = "data_agent"
    intent: str
    answer: str
    data: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[SourceEvidence] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    session_id: str | None = None
    review_id: str | None = None


class DashboardSection(BaseModel):
    key: str
    title: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    note: str = ""
    source: SourceEvidence | None = None


class HeadlineStat(BaseModel):
    key: str
    label: str
    value: float | int | str


class PanelChart(BaseModel):
    """A chart on a role panel: labels and values from one role-scoped query."""
    key: str
    title: str
    kind: Literal["bar"] = "bar"
    labels: list[str] = Field(default_factory=list)
    values: list[float] = Field(default_factory=list)
    unit: str = ""
    source: SourceEvidence | None = None


class RolePanel(BaseModel):
    """The per-role panel: title, role label, headline numbers and charts for its owner."""
    key: str
    title: str
    role_label: str
    headline: list[HeadlineStat] = Field(default_factory=list)
    charts: list[PanelChart] = Field(default_factory=list)


class DashboardResponse(BaseModel):
    role: str
    generated_at: str
    backend: str
    panel: RolePanel | None = None
    sections: list[DashboardSection] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    backend: str = "sqlite"
    data_source: str = "Synthetic demo data (SQLite)"
    llm_enabled: bool = False
    llm_model: str | None = None


class WhoAmIResponse(BaseModel):
    role: str
    description: str
    tables: list[str]
    all_access: bool


class AuditEntry(BaseModel):
    timestamp: str
    request_id: str
    role: str
    agent: str
    intent: str
    question: str
    sql: str | None = None
    row_count: int
    duration_ms: float
    status: str


class AuditListResponse(BaseModel):
    entries: list[AuditEntry] = Field(default_factory=list)


class ReviewEntry(BaseModel):
    review_id: str
    created_at: str
    role: str
    question: str
    generated_sql: str | None = None
    reason: str
    backend_type: str
    status: str


class ReviewListResponse(BaseModel):
    reviews: list[ReviewEntry] = Field(default_factory=list)
