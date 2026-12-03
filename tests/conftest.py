import pytest

from app.llm import OllamaClient


class FakeLLM(OllamaClient):
    """Stands in for Ollama: returns scripted SQL so tests are deterministic and offline."""

    def __init__(self, sql_by_question=None):
        super().__init__(enabled=True)
        self.sql_by_question = sql_by_question or {}
        self.sql_requests = []

    def resolve_model(self):
        return "fake-model"

    def generate_sql(self, question, schema_text, dialect, max_rows, previous_sql=None, error=None, context=None):
        self.sql_requests.append({"question": question, "schema": schema_text, "error": error})
        value = self.sql_by_question.get(question)
        if isinstance(value, list):  # first answer, then repair answer
            value = value[1] if error else value[0]
        return value, "fake-model"

    def classify_intent(self, question, department_keys):
        return "unsupported", None, None

    def compose_answer(self, question, intent, rows, fallback_answer):
        return fallback_answer, None


@pytest.fixture
def fake_llm_factory():
    return FakeLLM
