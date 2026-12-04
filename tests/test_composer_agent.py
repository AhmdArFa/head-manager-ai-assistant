"""Response-crafting agent: style polish may never introduce content.

The hard rule under test: a composed answer cannot contain a number that is
not in the executed query results (rows path) or the retrieved passages
(documents path). Anything unsupported falls back to the exact template.
"""
from fastapi.testclient import TestClient

from app.agents.composer_agent import ComposerAgent
from app.llm import OllamaClient
from app.main import create_app


class StubLLM(OllamaClient):
    """Enabled LLM stand-in; tests set .next_answer for the rows path."""

    def __init__(self):
        super().__init__(enabled=True)
        self.next_answer = ""

    def resolve_model(self):
        return "stub-model"

    def compose_answer(self, question, intent, rows, fallback_answer):
        return self.next_answer, "stub-model"


PASSAGES = [
    ("hr_policy_ar.md", "الإجازات", "الإجازة المرضية مدتها 15 يوم في السنة بإثبات طبي."),
    ("hr_policy_ar.md", "الإجازة السنوية", "الإجازة السنوية 21 يوم عمل."),
]


def composer_with(answer: str) -> ComposerAgent:
    composer = ComposerAgent(StubLLM())
    composer._chat = lambda model, system, user: answer
    return composer


def test_rows_composition_keeps_answer_whose_numbers_are_all_in_the_data():
    composer = ComposerAgent(StubLLM())
    composer.llm.next_answer = "يا فندم إجمالي الرواتب 176,500 جنيه عن شهر 2026-10."
    rows = [{"month": "2026-10", "total_payroll": 176500.0}]
    answer, composed_by = composer.compose_over_rows("رواتب أكتوبر؟", "text_to_sql", rows, "القالب")
    assert answer == composer.llm.next_answer and composed_by == "ollama (stub-model)"


def test_rows_composition_rejects_a_number_that_is_not_in_the_data():
    composer = ComposerAgent(StubLLM())
    composer.llm.next_answer = "إجمالي الرواتب 17,650 جنيه تقريباً."
    rows = [{"total_payroll": 176500.0}]
    answer, composed_by = composer.compose_over_rows("رواتب أكتوبر؟", "text_to_sql", rows, "القالب الدقيق")
    assert answer == "القالب الدقيق" and composed_by == "template"


def test_rows_composition_allows_the_row_count_as_a_number():
    composer = ComposerAgent(StubLLM())
    composer.llm.next_answer = "لقيت 2 نتيجة: 100 و200."
    rows = [{"total": 100.0}, {"total": 200.0}]
    answer, _ = composer.compose_over_rows("الأرقام؟", "text_to_sql", rows, "القالب")
    assert answer == composer.llm.next_answer


def test_rows_composition_treats_arabic_indic_digits_as_numbers():
    composer = ComposerAgent(StubLLM())
    composer.llm.next_answer = "الإجمالي ١٧٬٦٥٠ جنيه."  # ١٧٦٥٠ = 17650, not in the data
    rows = [{"total_payroll": 176500.0}]
    answer, composed_by = composer.compose_over_rows("رواتب؟", "text_to_sql", rows, "القالب")
    assert (answer, composed_by) == ("القالب", "template")


def test_document_composition_keeps_grounded_answer_with_citation():
    composer = composer_with("الإجازة المرضية 15 يوم في السنة بإثبات طبي [1].")
    composed = composer.compose_over_documents("كام يوم إجازة مرضية؟", PASSAGES, citation_count=2)
    assert composed is not None and "15" in composed[0] and composed[1] == "stub-model"


def test_document_composition_rejects_a_number_outside_the_passages():
    composer = composer_with("الإجازة المرضية 30 يوم في السنة [1].")
    assert composer.compose_over_documents("كام يوم إجازة مرضية؟", PASSAGES, citation_count=2) is None


def test_document_composition_rejects_an_answer_that_drops_citations():
    composer = composer_with("الإجازة المرضية 15 يوم في السنة.")
    assert composer.compose_over_documents("كام يوم إجازة مرضية؟", PASSAGES, citation_count=2) is None


def test_document_composition_allows_citation_indices_as_numbers():
    composer = composer_with("زي ما موضح في [2]، الإجازة السنوية 21 يوم عمل.")
    composed = composer.compose_over_documents("الإجازة السنوية كام؟", PASSAGES, citation_count=2)
    assert composed is not None


def test_document_composition_returns_none_without_a_model():
    composer = ComposerAgent(OllamaClient(enabled=False))
    assert composer.compose_over_documents("سؤال", PASSAGES, citation_count=2) is None


def test_catalog_path_is_guarded_against_invented_numbers(tmp_path, monkeypatch):
    """The reviewed-catalog path goes through the same guard as text-to-SQL."""

    def fake_compose(self, question, intent, rows, fallback_answer):
        return "عندنا 42 موظف في الشركة.", "fake-model"

    monkeypatch.setattr(OllamaClient, "compose_answer", fake_compose)
    app = create_app(tmp_path / "cat.db", use_llm=True)
    with TestClient(app) as client:
        body = client.post("/api/v1/ask", json={"question": "كام موظف عندنا في الشركة؟"}).json()
    assert body["intent"] == "employee_count"
    assert "42" not in body["answer"]
    assert "6" in body["answer"]  # the grounded template figure
    assert body["trace"][-1]["component"] == "response_composer"


def test_catalog_path_keeps_a_fully_grounded_composition(tmp_path, monkeypatch):
    def fake_compose(self, question, intent, rows, fallback_answer):
        return "يا فندم، البيانات المسجلة فيها 6 موظفين.", "fake-model"

    monkeypatch.setattr(OllamaClient, "compose_answer", fake_compose)
    app = create_app(tmp_path / "cat2.db", use_llm=True)
    with TestClient(app) as client:
        body = client.post("/api/v1/ask", json={"question": "كام موظف عندنا في الشركة؟"}).json()
    assert body["answer"] == "يا فندم، البيانات المسجلة فيها 6 موظفين."
    assert body["trace"][-1]["component"] == "ollama (fake-model)"
