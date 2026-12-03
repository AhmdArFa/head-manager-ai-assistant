import logging
from uuid import uuid4

from app.agents.approval_agent import ApprovalAgent, ApprovalStore
from app.agents.data_agent import DataAgent
from app.agents.rag_agent import RagAgent
from app.agents.report_agent import ReportAgent
from app.alerts import AlertManager
from app.llm import OllamaClient
from app.memory import ConversationMemory
from app.rbac import SQLITE_ROLES, Role
from app.schemas import AskResponse, TraceStep

audit_log = logging.getLogger("head_manager.audit")


class ChiefOrchestrator:
    """Supervisor that routes each question to a specialist agent for the caller's role.

    - Policy / procedure questions go to the document agent (RAG with citations).
    - Everything else goes to the data agent (open text-to-SQL, with a reviewed
      query catalog as fallback). If the data agent has no answer but the
      documents do, the document agent answers.
    """

    def __init__(
        self,
        database_target: str | None = None,
        backend_type: str = "sqlite",
        llm_client: OllamaClient | None = None,
        docs_path: str | None = None,
        approvals_path: str | None = None,
    ):
        self.backend_type = backend_type
        self.llm_client = llm_client
        self.data_agent = DataAgent(
            database_target=database_target,
            backend_type=backend_type,
            llm_client=llm_client,
        )
        self.rag_agent = RagAgent(docs_path=docs_path, llm=llm_client)
        self.report_agent = ReportAgent(self.data_agent.db)
        self.memory = ConversationMemory()
        self.alerts = AlertManager(self.data_agent.db)
        self.approval_agent = ApprovalAgent(ApprovalStore(approvals_path or "data/approvals.db"))

    def run(self, question: str, role: Role | None = None, session: str = "default") -> AskResponse:
        role = role or SQLITE_ROLES["executive"]
        if self.approval_agent.looks_like_approval(question):
            response = self._run_approval(question, role, session)
            self._remember(session, question, response)
            return response
        if self.report_agent.looks_like_report_request(question):
            report_response = self._run_report(question, role)
            if report_response is not None:
                self._remember(session, question, report_response)
                return report_response
        if self.rag_agent.looks_like_policy_question(question) and self.rag_agent.best_score(question, role) > 0:
            response = self._run_documents(question, role, reason="policy question")
            if response.citations:
                self._remember(session, question, response)
                return response
        response = self._run_data(question, role, context_sql=self.memory.last_sql(session))
        if response.intent in ("unsupported", "access_denied") and self.rag_agent.best_score(question, role) >= 2.5:
            doc_response = self._run_documents(question, role, reason="no data answer, documents match")
            if doc_response.citations:
                self._remember(session, question, doc_response)
                return doc_response
        self._remember(session, question, response)
        return response

    def _remember(self, session: str, question: str, response: AskResponse) -> None:
        sql = next((src.sql for src in response.sources if src.sql), None)
        self.memory.record(session, question, response.intent, response.answer, sql)

    def _run_approval(self, question: str, role: Role, session: str) -> AskResponse:
        result = self.approval_agent.handle(question, role, session)
        trace = [
            TraceStep(step="route_question", component="chief_orchestrator", status="completed",
                      detail="Routed to approval_agent: the question is an approval workflow request."),
            TraceStep(step=result["notes"][-1]["step"], component="approval_agent", status="completed",
                      detail=result["notes"][-1]["detail"]),
        ]
        audit_log.info("approval intent=%s role=%s", result["intent"], role.name)
        return AskResponse(
            request_id=str(uuid4()), question=question, role=role.name,
            agent="approval_agent", intent=result["intent"], answer=result["answer"],
            data=result["data"], trace=trace,
        )

    def _run_documents(self, question: str, role: Role, reason: str) -> AskResponse:
        result = self.rag_agent.answer(question, role)
        trace = [
            TraceStep(step="route_question", component="chief_orchestrator", status="completed",
                      detail=f"Routed to rag_agent ({reason}) for role '{role.name}'."),
            TraceStep(step="retrieve_documents", component="rag_agent",
                      status="completed" if result.citations else "skipped",
                      detail=f"{len(result.citations)} passages retrieved from documents the role may read."),
            TraceStep(step="compose_answer", component="response_composer" if result.composed_by == "template" else result.composed_by,
                      status="completed", detail="Answer grounded in the cited passages."),
        ]
        audit_log.info("role=%s agent=rag question=%r citations=%d", role.name, question, len(result.citations))
        return AskResponse(
            request_id=str(uuid4()), question=question, role=role.name, agent="rag_agent",
            intent="document_qa" if result.found else "unsupported", answer=result.answer,
            citations=result.citations, trace=trace,
        )

    def _run_report(self, question: str, role: Role) -> AskResponse | None:
        result = self.report_agent.build(question, role)
        if result is None:
            return None  # no sector named; fall through to the normal flow
        trace = [
            TraceStep(step="route_question", component="chief_orchestrator", status="completed",
                      detail=f"Routed to report_agent for role '{role.name}'."),
            TraceStep(step="gather_data", component="report_agent", status="completed",
                      detail=f"{len(result.sources)} read-only queries run, each scoped to role '{role.name}'."),
        ]
        trace += [TraceStep(**note) for note in result.notes]
        audit_log.info("role=%s agent=report question=%r queries=%d", role.name, question, len(result.sources))
        return AskResponse(
            request_id=str(uuid4()), question=question, role=role.name, agent="report_agent",
            intent="report", answer=result.answer, data=result.data, sources=result.sources, trace=trace,
        )

    def _run_data(self, question: str, role: Role, context_sql: str | None = None) -> AskResponse:
        result = self.data_agent.answer_question(question, role, context=context_sql)
        trace = [
            TraceStep(
                step="route_question",
                component="chief_orchestrator" if result.routed_by == "deterministic" else result.routed_by,
                status="completed",
                detail=f"Routed to data_agent with intent '{result.intent}' via {result.routed_by} for role '{role.name}'.",
            )
        ]
        trace += [TraceStep(**note) for note in result.notes]
        if result.source:
            trace.append(
                TraceStep(
                    step="query_data",
                    component="data_agent",
                    status="completed",
                    detail=f"Executed {'generated' if result.intent == 'text_to_sql' else 'reviewed'} query '{result.source['query_id']}' read-only on {self.backend_type}, scoped to role '{role.name}'.",
                )
            )
        else:
            trace.append(
                TraceStep(
                    step="query_data",
                    component="data_agent",
                    status="skipped",
                    detail="No query was run for this question.",
                )
            )
        composer_component = "response_composer" if result.composed_by == "template" else result.composed_by
        composer_detail = (
            "Answer composed from returned database rows; no model-generated facts."
            if result.composed_by == "template"
            else f"Answer composed in Egyptian Arabic by {result.composed_by}, grounded strictly in returned database rows."
        )
        trace.append(TraceStep(step="compose_answer", component=composer_component, status="completed", detail=composer_detail))
        audit_log.info("role=%s agent=data intent=%s sql=%r rows=%d", role.name, result.intent,
                       (result.source or {}).get("sql"), len(result.data))
        return AskResponse(
            request_id=str(uuid4()),
            question=question,
            role=role.name,
            intent=result.intent,
            answer=result.answer,
            data=result.data,
            sources=[result.source] if result.source else [],
            trace=trace,
        )
