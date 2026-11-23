from uuid import uuid4

from app.agents.data_agent import DataAgent
from app.llm import OllamaClient
from app.schemas import AskResponse, TraceStep


class ChiefOrchestrator:
    """Minimal deterministic supervisor; new specialist agents can be added behind this boundary."""

    def __init__(
        self,
        database_target: str | None = None,
        backend_type: str = "sqlite",
        llm_client: OllamaClient | None = None,
    ):
        self.backend_type = backend_type
        self.llm_client = llm_client
        self.data_agent = DataAgent(
            database_target=database_target,
            backend_type=backend_type,
            llm_client=llm_client,
        )

    def run(self, question: str) -> AskResponse:
        result = self.data_agent.answer_question(question)
        trace = [
            TraceStep(
                step="route_question",
                component="chief_orchestrator" if result.routed_by == "deterministic" else result.routed_by,
                status="completed",
                detail=f"Routed to data_agent with intent '{result.intent}' via {result.routed_by}.",
            )
        ]
        if result.source:
            trace.append(
                TraceStep(
                    step="query_data",
                    component="data_agent",
                    status="completed",
                    detail=f"Executed reviewed query '{result.source['query_id']}' read-only on {self.backend_type}.",
                )
            )
        else:
            trace.append(
                TraceStep(
                    step="query_data",
                    component="data_agent",
                    status="skipped",
                    detail="No reviewed query matches this question; no database query was run.",
                )
            )
        composer_component = "response_composer" if result.composed_by == "template" else result.composed_by
        composer_detail = (
            "Answer composed from returned database rows; no model-generated facts."
            if result.composed_by == "template"
            else f"Answer composed in Egyptian Arabic by {result.composed_by}, grounded strictly in returned database rows."
        )
        trace.append(
            TraceStep(
                step="compose_answer",
                component=composer_component,
                status="completed",
                detail=composer_detail,
            )
        )
        return AskResponse(
            request_id=str(uuid4()),
            question=question,
            intent=result.intent,
            answer=result.answer,
            data=result.data,
            sources=[result.source] if result.source else [],
            trace=trace,
        )
