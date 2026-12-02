from fastapi.testclient import TestClient

from app.agents.rag_agent import RagAgent, tokenize
from app.main import create_app
from app.rbac import SQLITE_ROLES

KEYS = {"k-fin": "finance", "k-hr": "hr", "k-aff": "employee_affairs"}


def test_retrieval_finds_the_right_policy_with_citation():
    agent = RagAgent()
    result = agent.answer("How many days of annual leave do I get?", SQLITE_ROLES["hr"])
    assert result.found
    assert result.citations[0]["document"] == "hr_policy.md"
    assert "21 working days" in result.answer and "[1]" in result.answer


def test_finance_role_cannot_retrieve_hr_documents():
    agent = RagAgent()
    result = agent.answer("How many days of annual leave do I get?", SQLITE_ROLES["finance"])
    assert not result.found and result.citations == []


def test_hr_role_cannot_retrieve_finance_documents():
    result = RagAgent().answer("What is the hotel limit for travel expenses?", SQLITE_ROLES["hr"])
    assert not result.found


def test_all_scope_documents_are_visible_to_everyone():
    for role in SQLITE_ROLES.values():
        assert RagAgent().answer("How long must passwords be?", role).found


def test_arabic_normalisation():
    assert tokenize("الإجازة") == tokenize("الاجازه")


def test_unrelated_question_returns_not_found():
    assert not RagAgent().answer("what is the capital of France", SQLITE_ROLES["executive"]).found


def test_api_routes_policy_question_to_rag_agent(tmp_path):
    app = create_app(tmp_path / "r.db", api_keys=KEYS, use_llm=False)
    with TestClient(app) as client:
        r = client.post("/api/v1/ask", json={"question": "What is the approval limit for expenses?"}, headers={"X-API-Key": "k-fin"}).json()
        denied = client.post("/api/v1/ask", json={"question": "What is the approval limit for expenses?"}, headers={"X-API-Key": "k-aff"}).json()
    assert r["agent"] == "rag_agent" and r["citations"][0]["document"] == "expense_policy.md"
    assert denied["citations"] == []
