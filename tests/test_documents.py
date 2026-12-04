"""Policy document uploads: validation, scoping, immediate RAG answers, audit."""

import io

import pytest
from fastapi.testclient import TestClient

from app.documents import MAX_BYTES, extract_text, list_documents, save_document
from app.main import create_app

POLICY_TEXT = (
    "# سياسة العمل من المنزل\n\n"
    "يسمح لكل موظف بالعمل من المنزل يومين في الأسبوع كحد أقصى، "
    "بشرط موافقة المدير المباشر مسبقاً وتسجيل الأيام في النظام."
)


def test_extract_text_rejects_bad_inputs():
    with pytest.raises(ValueError):
        extract_text("evil.exe", b"MZ....")
    with pytest.raises(ValueError):
        extract_text("big.txt", b"x" * (MAX_BYTES + 1))
    with pytest.raises(ValueError):
        extract_text("empty.txt", b"")
    with pytest.raises(ValueError):
        extract_text("short.txt", b"hi")
    with pytest.raises(ValueError):
        extract_text("latin.txt", "نص عربي".encode("cp1256"))


def test_extract_text_from_pdf():
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    pdf.drawString(72, 760, "Remote work policy: two days per week maximum with manager approval.")
    pdf.save()
    text = extract_text("policy.pdf", buffer.getvalue())
    assert "Remote work policy" in text


def test_save_document_writes_scope_and_unique_names(tmp_path):
    first = save_document(tmp_path, filename="remote.md", text=POLICY_TEXT, scope="hr")
    second = save_document(tmp_path, filename="remote.md", text=POLICY_TEXT, scope="hr")
    assert first.name != second.name
    assert first.read_text(encoding="utf-8").startswith("<!-- scope: hr -->")
    docs = list_documents(tmp_path)
    assert len(docs) == 2 and all(d["scopes"] == ["hr"] and d["uploaded"] for d in docs)


def seeded_docs(tmp_path):
    docs = tmp_path / "knowledge"
    docs.mkdir()
    (docs / "hr_policy.md").write_text(
        "<!-- scope: hr -->\n# سياسة الإجازات\n\nالإجازة السنوية 21 يوم مدفوعة الأجر.\n", encoding="utf-8")
    return docs


def test_upload_endpoint_indexes_and_answers_immediately(tmp_path):
    docs = seeded_docs(tmp_path)
    app = create_app(tmp_path / "app.db", use_llm=False, docs_path=docs)
    with TestClient(app) as client:
        upload = client.post(
            "/api/v1/documents",
            files={"file": ("remote_policy.txt", POLICY_TEXT.encode("utf-8"), "text/plain")},
            data={"scope": "hr"},
        )
        assert upload.status_code == 200, upload.text
        name = upload.json()["name"]
        assert name.startswith("uploaded-remote_policy")

        listed = client.get("/api/v1/documents").json()
        assert any(d["name"] == name for d in listed["documents"])

        # the new document is answerable through RAG with a citation
        asked = client.post("/api/v1/ask", json={"question": "ايه سياسة العمل من المنزل؟"})
        assert asked.status_code == 200
        body = asked.json()
        assert body["intent"] == "document_qa"
        assert any(c["document"] == name for c in body["citations"])

        # and the upload shows up in the executive audit log
        audit = client.get("/api/v1/audit").json()
        assert any(e["agent"] == "documents" and e["intent"] == "upload" for e in audit["entries"])


def test_upload_validation_errors(tmp_path):
    docs = seeded_docs(tmp_path)
    app = create_app(tmp_path / "app.db", use_llm=False, docs_path=docs)
    with TestClient(app) as client:
        bad_type = client.post("/api/v1/documents",
                               files={"file": ("x.exe", b"MZ", "application/octet-stream")})
        assert bad_type.status_code == 400
        too_small = client.post("/api/v1/documents",
                                files={"file": ("x.txt", b"hi", "text/plain")})
        assert too_small.status_code == 400


def test_role_scoped_visibility_of_uploads(tmp_path):
    docs = seeded_docs(tmp_path)
    app = create_app(tmp_path / "app.db", use_llm=False, docs_path=docs,
                     api_keys={"k-hr": "hr", "k-fin": "finance"})
    with TestClient(app) as client:
        # finance cannot publish an hr-scoped document
        forbidden = client.post("/api/v1/documents",
                                files={"file": ("p.txt", POLICY_TEXT.encode(), "text/plain")},
                                data={"scope": "hr"}, headers={"X-API-Key": "k-fin"})
        assert forbidden.status_code == 403

        # hr publishes an hr-scoped document; finance never lists it
        ok = client.post("/api/v1/documents",
                         files={"file": ("p.txt", POLICY_TEXT.encode(), "text/plain")},
                         data={"scope": "hr"}, headers={"X-API-Key": "k-hr"})
        assert ok.status_code == 200
        fin_docs = client.get("/api/v1/documents", headers={"X-API-Key": "k-fin"}).json()
        assert all("hr" not in d["scopes"] for d in fin_docs["documents"])
        hr_docs = client.get("/api/v1/documents", headers={"X-API-Key": "k-hr"}).json()
        assert any(d["uploaded"] for d in hr_docs["documents"])
