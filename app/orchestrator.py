import logging
from uuid import uuid4

from app.agents.data_agent import DataAgent
from app.agents.rag_agent import RagAgent
from app.llm import OllamaClient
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
    ):
        self.backend_type = backend_type
        self.llm_client = llm_client
        self.data_agent = DataAgent(
            database_target=database_target,
            backend_type=backend_type,
            llm_client=llm_client,
        )
        self.rag_agent = RagAgent(docs_path=docs_path, llm=llm_client)

    def run(self, question: str, role: Role | None = None) -> AskResponse:
        role = role or SQLITE_ROLES["executive"]
        if self.rag_agent.looks_like_policy_question(question) and self.rag_agent.best_score(question, role) > 0:
            response = self._run_documents(question, role, reason="policy question")
            if response.citations:
                return response
        response = self._run_data(question, role)
        if response.intent in ("unsupported", "access_denied") and self.rag_agent.best_score(question, role) >= 2.5:
            doc_response = self._run_documents(question, role, reason="no data answer, documents match")
            if doc_response.citations:
                return doc_response
        return response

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

    def _run_data(self, question: str, role: Role) -> AskResponse:
        result = self.data_agent.answer_question(question, role)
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
