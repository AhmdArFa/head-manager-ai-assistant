from typing import Any, Literal

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=1000, description="Company question")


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


class DashboardSection(BaseModel):
    key: str
    title: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    note: str = ""
    source: SourceEvidence | None = None


class DashboardResponse(BaseModel):
    role: str
    generated_at: str
    backend: str
    sections: list[DashboardSection] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    backend: str = "sqlite"
    data_source: str = "Synthetic demo data (SQLite)"


class WhoAmIResponse(BaseModel):
    role: str
    description: str
    tables: list[str]
    all_access: bool
