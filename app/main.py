from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agents.approval_agent import present as present_approval
from app.audit import AuditStore
from app.dashboard import build_dashboard
from app.db import configured_database_path, initialize_database, is_mssql_configured
from app.exporters import ExportUnavailable, export_report
from app.llm import OllamaClient
from app.orchestrator import ChiefOrchestrator
from app.rbac import Role, load_api_keys, load_roles
from app.schemas import (
    AskRequest,
    AskResponse,
    AuditListResponse,
    DashboardResponse,
    HealthResponse,
    ReviewListResponse,
    WhoAmIResponse,
)

DATA_SOURCE_LABELS = {
    "sqlite": "Synthetic demo data (SQLite)",
    "mssql": "4S ERP & CRM (SQL Server)",
}


def create_app(
    database_path: str | Path | None = None,
    use_llm: bool | None = None,
    api_keys: dict[str, str] | None = None,
    docs_path: str | Path | None = None,
    llm_client: OllamaClient | None = None,
) -> FastAPI:
    if llm_client is not None:
        pass
    elif use_llm is None:
        # Enable local Ollama LLM by default for live application; keep isolated db unit tests deterministic unless requested
        llm_client = OllamaClient() if database_path is None else None
    else:
        llm_client = OllamaClient(enabled=True) if use_llm else None

    audit_store = (
        AuditStore(
            audit_path=Path(database_path).parent / "audit_log.jsonl",
            review_path=Path(database_path).parent / "review_queue.jsonl",
        )
        if database_path is not None
        else AuditStore()
    )

    if database_path is not None:
        db_path = Path(database_path)
        initialize_database(db_path)
        orchestrator = ChiefOrchestrator(
            database_target=str(db_path),
            backend_type="sqlite",
            llm_client=llm_client,
            docs_path=str(docs_path) if docs_path else None,
            audit_store=audit_store,
            approvals_path=str(Path(db_path).with_name("approvals.db")),
        )
    elif is_mssql_configured():
        orchestrator = ChiefOrchestrator(
            database_target=None,
            backend_type="mssql",
            llm_client=llm_client,
            docs_path=str(docs_path) if docs_path else None,
            audit_store=audit_store,
        )
    else:
        db_path = configured_database_path()
        initialize_database(db_path)
        orchestrator = ChiefOrchestrator(
            database_target=str(db_path),
            backend_type="sqlite",
            llm_client=llm_client,
            docs_path=str(docs_path) if docs_path else None,
            audit_store=audit_store,
            approvals_path=str(Path(db_path).with_name("approvals.db")),
        )

    roles = load_roles(orchestrator.backend_type)
    keys = api_keys if api_keys is not None else load_api_keys()

    def current_role(x_api_key: str | None = Header(default=None)) -> Role:
        """Resolve the caller's role from the server-side key map.

        With no API_KEYS configured the app runs in open demo mode as 'executive'.
        Once keys are configured, a missing or unknown key is rejected, and the
        role can never be chosen in the request body.
        """
        if not keys:
            return roles["executive"]
        role_name = keys.get(x_api_key or "")
        if role_name is None or role_name not in roles:
            raise HTTPException(status_code=401, detail="Missing or invalid API key")
        return roles[role_name]

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield

    application = FastAPI(
        title="Head Manager AI Assistant",
        description="Grounded company Q&A from 4S SQL Server or local data source.",
        version="0.2.0",
        lifespan=lifespan,
    )
    demo_dir = Path(__file__).resolve().parent.parent / "demo"
    application.mount("/demo", StaticFiles(directory=demo_dir, html=True), name="demo")

    @application.get("/", include_in_schema=False)
    def root() -> RedirectResponse:
        return RedirectResponse(url="/demo/")

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        llm_enabled = bool(llm_client and llm_client.enabled)
        llm_model = llm_client.resolve_model() if llm_enabled else None
        return HealthResponse(
            status="ok",
            service="head-manager-ai-assistant",
            backend=orchestrator.backend_type,
            data_source=DATA_SOURCE_LABELS.get(orchestrator.backend_type, orchestrator.backend_type),
            llm_enabled=llm_enabled,
            llm_model=llm_model,
        )

    def session_id(body_session: str | None, x_api_key: str | None) -> str:
        return body_session or x_api_key or "open-executive"

    @application.post("/api/v1/ask", response_model=AskResponse, tags=["assistant"])
    def ask(request: AskRequest, role: Role = Depends(current_role),
            x_api_key: str | None = Header(default=None)) -> AskResponse:
        return orchestrator.run(
            request.question.strip(),
            role,
            session_id=session_id(request.session_id, x_api_key),
        )

    @application.get("/api/v1/conversation", tags=["assistant"])
    def conversation(session: str | None = None, role: Role = Depends(current_role),
                     x_api_key: str | None = Header(default=None)):
        sid = session_id(session, x_api_key)
        turns = orchestrator.memory.get_turns(sid, role.name)
        return {"session": sid, "role": role.name,
                "turns": [{"question": t.question, "intent": t.intent, "answer": t.answer,
                           "sql": t.sql, "tables": list(t.tables)} for t in turns]}

    @application.delete("/api/v1/conversation", tags=["assistant"])
    def clear_conversation(session: str | None = None, role: Role = Depends(current_role),
                           x_api_key: str | None = Header(default=None)):
        orchestrator.memory.clear(session_id(session, x_api_key), role.name)
        return {"cleared": True}

    @application.get("/api/v1/approvals", tags=["approvals"])
    def list_approvals(status: str | None = None, role: Role = Depends(current_role),
                       x_api_key: str | None = Header(default=None)):
        requester = None if role.name in ("hr", "executive") else session_id(None, x_api_key)
        approvals = orchestrator.approval_agent.store.list(requester=requester, status=status)
        return {"count": len(approvals), "approvals": [present_approval(a) for a in approvals]}

    class ApprovalDecision(BaseModel):
        decision: Literal["approved", "rejected"]

    @application.post("/api/v1/approvals/{approval_id}/decision", tags=["approvals"])
    def decide_approval(approval_id: str, body: ApprovalDecision, role: Role = Depends(current_role),
                        x_api_key: str | None = Header(default=None)):
        if role.name not in ("hr", "executive"):
            raise HTTPException(status_code=403, detail="Only hr or executive roles decide approvals")
        approval = orchestrator.approval_agent.store.decide(approval_id, body.decision, role.name)
        if approval is None:
            raise HTTPException(status_code=404, detail="Approval request not found")
        return present_approval(approval)

    @application.get("/api/v1/alerts", tags=["alerts"])
    def alerts(role: Role = Depends(current_role), x_api_key: str | None = Header(default=None)):
        sid = session_id(None, x_api_key)
        fired = orchestrator.alerts.evaluate(role, sid)
        return {"count": len(fired), "alerts": [a.__dict__ for a in fired],
                "subscriptions": orchestrator.alerts.subscriptions(sid),
                "available_rules": orchestrator.alerts.catalog()}

    class SubscriptionUpdate(BaseModel):
        rule_id: str
        subscribed: bool = True

    @application.post("/api/v1/alerts/subscriptions", tags=["alerts"])
    def update_subscription(body: SubscriptionUpdate, role: Role = Depends(current_role),
                            x_api_key: str | None = Header(default=None)):
        if not orchestrator.alerts.subscribe(session_id(None, x_api_key), body.rule_id, body.subscribed):
            raise HTTPException(status_code=404, detail=f"Unknown alert rule: {body.rule_id}")
        return {"subscriptions": orchestrator.alerts.subscriptions(session_id(None, x_api_key))}

    class ExportRequest(BaseModel):
        question: str = Field(min_length=2, max_length=1000)
        format: Literal["csv", "xlsx", "pdf"] = "xlsx"

    @application.post("/api/v1/reports/export", tags=["assistant"])
    def export(body: ExportRequest, role: Role = Depends(current_role)):
        report = orchestrator.report_agent.build(body.question.strip(), role)
        if report is None or not report.found:
            raise HTTPException(status_code=400, detail="Name a department or ask for a company-wide report")
        try:
            content, media_type, filename = export_report(report, body.format)
        except ExportUnavailable as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        return Response(content=content, media_type=media_type,
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @application.get("/api/v1/dashboard", response_model=DashboardResponse, tags=["assistant"])
    def dashboard(role: Role = Depends(current_role)) -> DashboardResponse:
        """The caller's role panel: headline numbers + sections for their scope."""
        return DashboardResponse(**build_dashboard(
            orchestrator.data_agent.db, role, orchestrator.backend_type,
            approval_store=orchestrator.approval_agent.store,
        ))

    @application.get("/api/v1/whoami", response_model=WhoAmIResponse, tags=["system"])
    def whoami(role: Role = Depends(current_role)) -> WhoAmIResponse:
        return WhoAmIResponse(role=role.name, description=role.description,
                              tables=["*"] if role.all_access else role.table_names(),
                              all_access=role.all_access)

    @application.get("/api/v1/audit", response_model=AuditListResponse, tags=["system"])
    def list_audit(limit: int = 50, role: Role = Depends(current_role)) -> AuditListResponse:
        if not role.all_access:
            raise HTTPException(status_code=403, detail="Executive access required")
        entries = orchestrator.audit_store.list_audit(limit=max(1, min(limit, 200)))
        return AuditListResponse(entries=entries)

    @application.get("/api/v1/reviews", response_model=ReviewListResponse, tags=["system"])
    def list_reviews(limit: int = 50, role: Role = Depends(current_role)) -> ReviewListResponse:
        if not role.all_access:
            raise HTTPException(status_code=403, detail="Executive access required")
        reviews = orchestrator.audit_store.list_reviews(limit=max(1, min(limit, 200)))
        return ReviewListResponse(reviews=reviews)

    return application


app = create_app()
