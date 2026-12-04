from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agents.approval_agent import ROLE_LABELS
from app.agents.approval_agent import present as present_approval
from app.audit import AuditStore
from app.auth import UserStore, seed_demo_users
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
    users_path: str | Path | None = None,
    with_demo_users: bool = False,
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

    if users_path is not None:
        user_store = UserStore(users_path)
    elif database_path is not None:
        user_store = UserStore(Path(database_path).parent / "users.db")
    else:
        user_store = UserStore(configured_database_path().parent / "users.db")
    if with_demo_users:
        seed_demo_users(user_store)

    @dataclass
    class Principal:
        role: Role
        actor: str
        auth: str  # "session" | "api_key" | "open"
        user: dict | None = None

    def _bearer_token(authorization: str | None) -> str | None:
        if authorization and authorization.lower().startswith("bearer "):
            return authorization[7:].strip() or None
        return None

    def current_principal(
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> Principal:
        """Resolve the caller: a login session first, then an API key, then open demo mode.

        The role always comes from the server-side user/key records, never from
        the request body. With neither users nor API_KEYS configured the app
        runs in open demo mode as 'executive'.
        """
        token = _bearer_token(authorization)
        if token is not None:
            user = user_store.resolve_session(token)
            if user is None or user["role"] not in roles:
                raise HTTPException(status_code=401, detail="Session expired or invalid; log in again")
            return Principal(role=roles[user["role"]], actor=f"user:{user['username']}", auth="session", user=user)
        if keys:
            role_name = keys.get(x_api_key or "")
            if role_name is None or role_name not in roles:
                raise HTTPException(status_code=401, detail="Missing or invalid API key")
            return Principal(role=roles[role_name], actor=x_api_key or "", auth="api_key")
        if user_store.has_users():
            raise HTTPException(status_code=401, detail="Login required")
        return Principal(role=roles["executive"], actor="open-executive", auth="open")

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

    class LoginRequest(BaseModel):
        username: str = Field(min_length=1, max_length=128)
        password: str = Field(min_length=1, max_length=256)

    def present_user(user: dict) -> dict:
        return {
            "username": user["username"],
            "display_name": user.get("display_name") or user["username"],
            "role": user["role"],
            "role_label": ROLE_LABELS.get(user["role"], user["role"]),
        }

    @application.post("/api/v1/auth/login", tags=["auth"])
    def login(body: LoginRequest):
        """Log in with username + password; returns a bearer token for a server-side session."""
        user = user_store.verify(body.username, body.password)
        if user is None or user["role"] not in roles:
            raise HTTPException(status_code=401, detail="اسم المستخدم أو كلمة السر غير صحيحة")
        session = user_store.create_session(user["username"])
        return {"token": session["token"], "expires_at": session["expires_at"], "user": present_user(user)}

    @application.post("/api/v1/auth/logout", tags=["auth"])
    def logout(authorization: str | None = Header(default=None)):
        token = _bearer_token(authorization)
        if token:
            user_store.end_session(token)
        return {"logged_out": True}

    @application.get("/api/v1/auth/me", tags=["auth"])
    def me(principal: Principal = Depends(current_principal)):
        """Who the caller is: session user, API key role, or open demo mode."""
        body = {
            "auth": principal.auth,
            "role": principal.role.name,
            "role_label": ROLE_LABELS.get(principal.role.name, principal.role.name),
        }
        if principal.user:
            body.update(present_user(principal.user))
        return body

    def session_id(body_session: str | None, actor: str) -> str:
        return body_session or actor or "open-executive"

    @application.post("/api/v1/ask", response_model=AskResponse, tags=["assistant"])
    def ask(request: AskRequest, principal: Principal = Depends(current_principal)) -> AskResponse:
        return orchestrator.run(
            request.question.strip(),
            principal.role,
            session_id=session_id(request.session_id, principal.actor),
        )

    @application.get("/api/v1/conversation", tags=["assistant"])
    def conversation(session: str | None = None, principal: Principal = Depends(current_principal)):
        sid = session_id(session, principal.actor)
        turns = orchestrator.memory.get_turns(sid, principal.role.name)
        return {"session": sid, "role": principal.role.name,
                "turns": [{"question": t.question, "intent": t.intent, "answer": t.answer,
                           "sql": t.sql, "tables": list(t.tables)} for t in turns]}

    @application.delete("/api/v1/conversation", tags=["assistant"])
    def clear_conversation(session: str | None = None, principal: Principal = Depends(current_principal)):
        orchestrator.memory.clear(session_id(session, principal.actor), principal.role.name)
        return {"cleared": True}

    @application.get("/api/v1/approvals", tags=["approvals"])
    def list_approvals(status: str | None = None, principal: Principal = Depends(current_principal)):
        requester = None if principal.role.name in ("hr", "executive") else session_id(None, principal.actor)
        approvals = orchestrator.approval_agent.store.list(requester=requester, status=status)
        return {"count": len(approvals), "approvals": [present_approval(a) for a in approvals]}

    class ApprovalDecision(BaseModel):
        decision: Literal["approved", "rejected"]

    @application.post("/api/v1/approvals/{approval_id}/decision", tags=["approvals"])
    def decide_approval(approval_id: str, body: ApprovalDecision, principal: Principal = Depends(current_principal)):
        if principal.role.name not in ("hr", "executive"):
            raise HTTPException(status_code=403, detail="Only hr or executive roles decide approvals")
        approval = orchestrator.approval_agent.store.decide(approval_id, body.decision, principal.role.name)
        if approval is None:
            raise HTTPException(status_code=404, detail="Approval request not found")
        return present_approval(approval)

    @application.get("/api/v1/alerts", tags=["alerts"])
    def alerts(principal: Principal = Depends(current_principal)):
        sid = session_id(None, principal.actor)
        fired = orchestrator.alerts.evaluate(principal.role, sid)
        return {"count": len(fired), "alerts": [a.__dict__ for a in fired],
                "subscriptions": orchestrator.alerts.subscriptions(sid),
                "available_rules": orchestrator.alerts.catalog()}

    class SubscriptionUpdate(BaseModel):
        rule_id: str
        subscribed: bool = True

    @application.post("/api/v1/alerts/subscriptions", tags=["alerts"])
    def update_subscription(body: SubscriptionUpdate, principal: Principal = Depends(current_principal)):
        if not orchestrator.alerts.subscribe(session_id(None, principal.actor), body.rule_id, body.subscribed):
            raise HTTPException(status_code=404, detail=f"Unknown alert rule: {body.rule_id}")
        return {"subscriptions": orchestrator.alerts.subscriptions(session_id(None, principal.actor))}

    class ExportRequest(BaseModel):
        question: str = Field(min_length=2, max_length=1000)
        format: Literal["csv", "xlsx", "pdf"] = "xlsx"

    @application.post("/api/v1/reports/export", tags=["assistant"])
    def export(body: ExportRequest, principal: Principal = Depends(current_principal)):
        report = orchestrator.report_agent.build(body.question.strip(), principal.role)
        if report is None or not report.found:
            raise HTTPException(status_code=400, detail="Name a department or ask for a company-wide report")
        try:
            content, media_type, filename = export_report(report, body.format)
        except ExportUnavailable as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        return Response(content=content, media_type=media_type,
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @application.get("/api/v1/dashboard", response_model=DashboardResponse, tags=["assistant"])
    def dashboard(principal: Principal = Depends(current_principal)) -> DashboardResponse:
        """The caller's role panel: headline numbers + sections for their scope."""
        return DashboardResponse(**build_dashboard(
            orchestrator.data_agent.db, principal.role, orchestrator.backend_type,
            approval_store=orchestrator.approval_agent.store,
        ))

    @application.get("/api/v1/whoami", response_model=WhoAmIResponse, tags=["system"])
    def whoami(principal: Principal = Depends(current_principal)) -> WhoAmIResponse:
        return WhoAmIResponse(role=principal.role.name, description=principal.role.description,
                              tables=["*"] if principal.role.all_access else principal.role.table_names(),
                              all_access=principal.role.all_access)

    @application.get("/api/v1/audit", response_model=AuditListResponse, tags=["system"])
    def list_audit(limit: int = 50, principal: Principal = Depends(current_principal)) -> AuditListResponse:
        if not principal.role.all_access:
            raise HTTPException(status_code=403, detail="Executive access required")
        entries = orchestrator.audit_store.list_audit(limit=max(1, min(limit, 200)))
        return AuditListResponse(entries=entries)

    @application.get("/api/v1/reviews", response_model=ReviewListResponse, tags=["system"])
    def list_reviews(limit: int = 50, principal: Principal = Depends(current_principal)) -> ReviewListResponse:
        if not principal.role.all_access:
            raise HTTPException(status_code=403, detail="Executive access required")
        reviews = orchestrator.audit_store.list_reviews(limit=max(1, min(limit, 200)))
        return ReviewListResponse(reviews=reviews)

    return application


app = create_app(with_demo_users=True)
