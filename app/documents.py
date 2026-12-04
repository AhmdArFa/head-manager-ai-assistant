"""Policy document uploads into the RAG corpus.

A manager uploads a .txt/.md/.pdf policy document; the text is extracted,
validated, written into the docs directory with a scope marker (the same
`<!-- scope: ... -->` convention the shipped documents use), and the RAG agent
reloads, so the document is answerable with citations immediately. Role
scoping is identical to the existing corpus: the uploader picks a scope, and
only roles allowed that scope ever retrieve the document.

Uploaded files are stored as normalized .md files (uploaded-* prefix), so the
existing chunk loader treats them exactly like the built-in policies.
"""

from __future__ import annotations

import re
from pathlib import Path

ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf"}
MAX_BYTES = 2 * 1024 * 1024  # 2 MB
MIN_CHARS = 20
KNOWN_SCOPES = ("all", "hr", "finance")
# Which scopes each uploading role may publish to. Executive publishes anywhere.
UPLOAD_SCOPES: dict[str, tuple[str, ...]] = {
    "executive": KNOWN_SCOPES,
    "hr": ("all", "hr"),
    "finance": ("all", "finance"),
    "employee_affairs": ("all", "hr"),
}


def extract_text(filename: str, content: bytes) -> str:
    """Plain text from an upload. Raises ValueError with a user-facing reason."""
    suffix = Path(filename).suffix.casefold()
    if suffix not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{suffix or '(none)'}'; allowed: .txt, .md, .pdf")
    if len(content) > MAX_BYTES:
        raise ValueError(f"File too large ({len(content)} bytes); the limit is {MAX_BYTES // (1024 * 1024)} MB")
    if not content:
        raise ValueError("The file is empty")

    if suffix == ".pdf":
        try:
            from io import BytesIO

            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover - pypdf ships with the app env
            raise ValueError("PDF support is not installed on this server") from exc
        try:
            reader = PdfReader(BytesIO(content))
            text = "\n\n".join((page.extract_text() or "").strip() for page in reader.pages)
        except Exception as exc:
            raise ValueError("Could not read this PDF; it may be corrupted or encrypted") from exc
    else:
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Text files must be UTF-8 encoded") from exc

    text = text.strip()
    if len(text) < MIN_CHARS:
        raise ValueError("No readable text found in the document (needs at least a paragraph)")
    return text


def slugify(filename: str) -> str:
    stem = Path(filename).stem.casefold()
    slug = re.sub(r"[^\w\-]+", "-", stem).strip("-")[:60]
    return slug or "document"


def save_document(docs_path: Path, *, filename: str, text: str, scope: str, title: str | None = None) -> Path:
    """Write the upload as a scoped .md the chunk loader picks up. Returns the path."""
    docs_path.mkdir(parents=True, exist_ok=True)
    base = f"uploaded-{slugify(filename)}"
    target = docs_path / f"{base}.md"
    counter = 2
    while target.exists():
        target = docs_path / f"{base}-{counter}.md"
        counter += 1
    heading = title or Path(filename).stem
    body = text if text.startswith("#") else f"# {heading}\n\n{text}"
    target.write_text(f"<!-- scope: {scope} -->\n{body}\n", encoding="utf-8")
    return target


def list_documents(docs_path: Path) -> list[dict]:
    """Every document in the corpus with its declared scope."""
    documents = []
    if not docs_path.exists():
        return documents
    for path in sorted(docs_path.glob("*.md")) + sorted(docs_path.glob("*.txt")):
        try:
            head = path.read_text(encoding="utf-8")[:500]
        except OSError:
            continue
        match = re.match(r"\s*<!--\s*scope:\s*([\w, ]+?)\s*-->", head)
        scopes = [s.strip() for s in match.group(1).split(",")] if match else ["all"]
        documents.append({
            "name": path.name,
            "scopes": scopes,
            "size_bytes": path.stat().st_size,
            "uploaded": path.name.startswith("uploaded-"),
        })
    return documents
