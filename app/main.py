from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.audit import AuditStore
from app.db import configured_database_path, initialize_database, is_mssql_configured
from app.llm import OllamaClient
from app.orchestrator import ChiefOrchestrator
from app.rbac import Role, load_api_keys, load_roles
from app.schemas import (
    AskRequest,
    AskResponse,
    AuditListResponse,
    HealthResponse,
    ReviewListResponse,
    WhoAmIResponse,
)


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
            llm_enabled=llm_enabled,
            llm_model=llm_model,
        )

    @application.post("/api/v1/ask", response_model=AskResponse, tags=["assistant"])
    def ask(request: AskRequest, role: Role = Depends(current_role)) -> AskResponse:
        return orchestrator.run(
            request.question.strip(),
            role,
            session_id=request.session_id,
        )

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
