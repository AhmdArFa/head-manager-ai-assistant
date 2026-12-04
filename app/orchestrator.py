import logging
import time
from uuid import uuid4

from app.agents.approval_agent import ApprovalAgent, ApprovalStore
from app.agents.composer_agent import ComposerAgent
from app.agents.data_agent import DataAgent
from app.agents.rag_agent import RagAgent
from app.agents.report_agent import ReportAgent
from app.alerts import AlertManager
from app.audit import AuditStore
from app.llm import OllamaClient
from app.memory import ConversationStore, ConversationTurn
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
        audit_store: AuditStore | None = None,
        memory: ConversationStore | None = None,
        approvals_path: str | None = None,
    ):
        self.backend_type = backend_type
        self.llm_client = llm_client
        # Response-crafting agent: one style layer for every specialist answer.
        # It polishes phrasing only - its guard rejects any number that is not
        # in the executed query results or the retrieved passages.
        self.composer = ComposerAgent(llm_client)
        self.data_agent = DataAgent(
            database_target=database_target,
            backend_type=backend_type,
            llm_client=llm_client,
            composer=self.composer,
        )
        self.rag_agent = RagAgent(docs_path=docs_path, llm=llm_client, composer=self.composer)
        self.audit_store = audit_store or AuditStore()
        self.memory = memory or ConversationStore()
        self.report_agent = ReportAgent(self.data_agent.db)
        self.alerts = AlertManager(self.data_agent.db)
        self.approval_agent = ApprovalAgent(ApprovalStore(approvals_path or "data/approvals.db"))
        self.scheduler = None  # wired by the app: app.schedules.ReportScheduler

    def set_scheduler(self, scheduler) -> None:
        self.scheduler = scheduler

    def run(
        self,
        question: str,
        role: Role | None = None,
        session_id: str | None = None,
        actor: str | None = None,
    ) -> AskResponse:
        t0 = time.monotonic()
        role = role or SQLITE_ROLES["executive"]
        history = self.memory.format_history(session_id, role.name) if session_id else ""
        # Ownership (schedules, approvals, their notifications) keys on the stable
        # caller identity, never the ephemeral chat session used for memory.
        owner = actor or session_id or "default"

        if self.scheduler is not None:
            scheduled = self.scheduler.create_from_text(question, actor=owner, role=role)
            if scheduled is not None:
                response = self._run_schedule_created(question, role, scheduled)
                return self._finalize(response, role, session_id, t0)
        if self.approval_agent.looks_like_approval(question):
            response = self._run_approval(question, role, owner)
            return self._finalize(response, role, session_id, t0)
        if self.report_agent.looks_like_report_request(question) or self._is_report_followup(question, role, session_id):
            report_response = self._run_report(question, role)
            if report_response is not None:
                return self._finalize(report_response, role, session_id, t0)
        if self.rag_agent.looks_like_policy_question(question) and self.rag_agent.best_score(question, role) > 0:
            response = self._run_documents(question, role, reason="policy question")
            if response.citations:
                return self._finalize(response, role, session_id, t0)
        response = self._run_data(question, role, history=history)
        if response.intent in ("unsupported", "access_denied") and self.rag_agent.best_score(question, role) >= 2.5:
            doc_response = self._run_documents(question, role, reason="no data answer, documents match")
            if doc_response.citations:
                return self._finalize(doc_response, role, session_id, t0)
        return self._finalize(response, role, session_id, t0)

    def _finalize(
        self,
        response: AskResponse,
        role: Role,
        session_id: str | None,
        started_at: float,
    ) -> AskResponse:
        duration_ms = round((time.monotonic() - started_at) * 1000, 1)
        source_sql = response.sources[0].sql if response.sources else None
        rejected_sql_steps = [
            step
            for step in response.trace
            if step.step == "validate_sql" and step.status == "rejected"
        ]
        should_review = (
            response.intent in ("unsupported", "database_unavailable")
            or (bool(rejected_sql_steps) and not response.sources)
        )
        if should_review:
            reason = (
                rejected_sql_steps[0].detail
                if rejected_sql_steps
                else f"Intent '{response.intent}' could not be answered automatically."
            )
            response.review_id = self.audit_store.record_review(
                role=role.name,
                question=response.question,
                reason=reason,
                generated_sql=source_sql,
                backend_type=self.backend_type,
            )

        self.audit_store.record_event(
            request_id=response.request_id,
            role=role.name,
            agent=response.agent,
            intent=response.intent,
            question=response.question,
            sql=source_sql,
            row_count=len(response.data),
            duration_ms=duration_ms,
            status="review" if response.review_id else "ok",
        )
        if session_id:
            response.session_id = session_id
            tables = tuple(
                t.strip()
                for src in response.sources
                for t in src.table.split(",")
                if t.strip()
            )
            self.memory.append(
                session_id,
                role.name,
                ConversationTurn(
                    question=response.question,
                    intent=response.intent,
                    answer=response.answer,
                    sql=source_sql,
                    tables=tables,
                ),
            )
        return response

    def _run_schedule_created(self, question: str, role: Role, scheduled: dict) -> AskResponse:
        from app.schedules import present_schedule

        shown = present_schedule(scheduled)
        answer = (
            f"تمام، جدولت الطلب: {scheduled['question']} - {shown['cadence_label']}.\n"
            f"أول تقرير هيتجهز {shown['next_run_at']} وهيوصلك إشعار بيه أول ما يخلص."
        )
        trace = [
            TraceStep(step="route_question", component="chief_orchestrator", status="completed",
                      detail="Routed to report_scheduler: the question is a recurring report request."),
            TraceStep(step="create_schedule", component="report_scheduler", status="completed",
                      detail=f"Schedule {scheduled['id']} stored; reports build under role '{role.name}' with the report agent."),
        ]
        return AskResponse(
            request_id=str(uuid4()), question=question, role=role.name, agent="report_scheduler",
            intent="schedule_created", answer=answer,
            data=[shown], trace=trace,
        )

    def _is_report_followup(self, question: str, role: Role, session_id: str | None) -> bool:
        """A sector-only follow-up ("ولقسم المالية؟") right after a report means "the same report for that sector"."""
        if not session_id or self.report_agent.resolve_sector(question) is None:
            return False
        turns = self.memory.get_turns(session_id, role.name)
        return bool(turns and turns[-1].intent == "report")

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

    def _run_data(self, question: str, role: Role, history: str = "") -> AskResponse:
        result = self.data_agent.answer_question(question, role, history=history)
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
