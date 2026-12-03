"""Document agent: retrieval over company policy files with citations.

Retrieval is dependency-free BM25 over paragraph chunks, so it works offline and
tests are deterministic. Each document declares who may read it with a first line
`<!-- scope: hr -->` (or `all`). The role filter runs before ranking, so a role
can never retrieve, or be shown a citation to, a document outside its scopes.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.llm import OllamaClient
from app.rbac import Role

DEFAULT_DOCS_PATH = Path(__file__).resolve().parent.parent.parent / "knowledge"
MIN_SCORE = 1.5

STOPWORDS = {
    "the", "a", "an", "of", "to", "is", "are", "for", "and", "or", "in", "on", "what", "how", "do", "does",
    "i", "we", "my", "our", "can", "much", "many", "me", "tell", "about", "per", "من", "في", "على", "ايه",
    "إيه", "هو", "هي", "كام", "ما", "هل",
}

POLICY_TERMS = (
    "policy", "policies", "handbook", "procedure", "guideline", "rule", "allowed", "reimburs", "leave",
    "vacation", "probation", "notice period", "password", "approval limit",
    "سياسة", "سياسات", "لائحة", "لوائح", "اجازة", "إجازة", "اجازات", "إجازات", "قواعد", "بدل", "تعويض",
    "إجراء", "اجراء", "إجراءات", "اجراءات", "مرضية", "مرضيه", "سنوية", "سنويه", "احتساب",
    "فترة التجربة", "فتره التجربه", "باسورد", "الباسورد", "كلمة السر", "كلمه السر", "كلمة المرور",
    "إشعار", "اشعار", "اخطار", "إخطار", "استقالة", "سفر", "فندق", "إقامة", "اقامة", "انتقالات",
    "استرداد", "موافقة", "اعتماد", "مسموح",
)

_TASHKEEL = re.compile(r"[\u064B-\u0652\u0640]")


def _normalize_arabic(text: str) -> str:
    """Same character normalisation as tokenize (tashkeel, alef, ya, ta marbuta), keeping word order."""
    text = _TASHKEEL.sub("", text.casefold())
    return text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")


_NORMALIZED_POLICY_TERMS = tuple(_normalize_arabic(term) for term in POLICY_TERMS)


def tokenize(text: str) -> list[str]:
    text = _normalize_arabic(text)
    tokens = re.findall(r"\w+", text)
    return [t for t in tokens if t not in STOPWORDS and len(t) > 1]


@dataclass(frozen=True)
class Chunk:
    doc: str
    heading: str
    text: str
    scopes: tuple[str, ...]


@dataclass
class RagResult:
    answer: str
    citations: list[dict]
    composed_by: str = "template"
    found: bool = True


def load_chunks(docs_path: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    if not docs_path.exists():
        return chunks
    for path in sorted(docs_path.glob("*.md")) + sorted(docs_path.glob("*.txt")):
        raw = path.read_text(encoding="utf-8")
        scopes: tuple[str, ...] = ("all",)
        match = re.match(r"\s*<!--\s*scope:\s*([\w, ]+?)\s*-->", raw)
        if match:
            scopes = tuple(s.strip().casefold() for s in match.group(1).split(",") if s.strip())
            raw = raw[match.end():]
        heading = path.stem
        for block in re.split(r"\n(?=#+ )", raw.strip()):
            lines = block.strip().splitlines()
            if not lines:
                continue
            if lines[0].startswith("#"):
                heading = lines[0].lstrip("# ").strip()
                body = "\n".join(lines[1:]).strip()
            else:
                body = "\n".join(lines).strip()
            if body:
                chunks.append(Chunk(path.name, heading, body, scopes))
    return chunks


class RagAgent:
    def __init__(self, docs_path: str | Path | None = None, llm: OllamaClient | None = None):
        self.docs_path = Path(docs_path or os.getenv("DOCS_PATH", DEFAULT_DOCS_PATH))
        self.llm = llm
        self.chunks = load_chunks(self.docs_path)

    def _visible(self, role: Role) -> list[Chunk]:
        return [c for c in self.chunks if role.can_read_document(c.scopes)]

    def search(self, question: str, role: Role, k: int = 3) -> list[tuple[float, Chunk, int]]:
        pool = self._visible(role)
        q_terms = tokenize(question)
        if not pool or not q_terms:
            return []
        docs = [Counter(tokenize(f"{c.heading} {c.text}")) for c in pool]
        avg_len = sum(sum(d.values()) for d in docs) / len(docs) or 1
        scored = []
        for chunk, tf in zip(pool, docs):
            length = sum(tf.values())
            score = 0.0
            matched = 0
            for term in set(q_terms):
                df = sum(1 for d in docs if term in d)
                if not df or term not in tf:
                    continue
                matched += 1
                idf = math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
                score += idf * tf[term] * 2.2 / (tf[term] + 1.2 * (0.25 + 0.75 * length / avg_len))
            if score > 0:
                scored.append((score, chunk, matched))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:k]

    def looks_like_policy_question(self, question: str) -> bool:
        normalized = _normalize_arabic(question)
        return any(term in normalized for term in _NORMALIZED_POLICY_TERMS)

    def best_score(self, question: str, role: Role) -> float:
        hits = self.search(question, role, k=1)
        return hits[0][0] if hits else 0.0

    def answer(self, question: str, role: Role) -> RagResult:
        # A hit must match at least 2 distinct question terms (1 for one-term
        # questions), not just score well: with a tiny corpus a single common
        # word like "days" otherwise outranks nothing and cites the wrong policy.
        min_terms = min(2, len(set(tokenize(question))))
        hits = [(s, c) for s, c, matched in self.search(question, role) if s >= MIN_SCORE and matched >= min_terms]
        if not hits:
            return RagResult(
                "ملقتش في مستندات الشركة المتاحة ليك إجابة على السؤال ده.",
                [],
                found=False,
            )
        citations = [
            {"id": i + 1, "document": c.doc, "section": c.heading, "score": round(s, 2), "excerpt": c.text[:300]}
            for i, (s, c) in enumerate(hits)
        ]
        top = hits[0][1]
        fallback = f"{top.text} [1]"
        if self.llm and self.llm.enabled:
            composed = self._compose(question, hits)
            if composed:
                return RagResult(composed[0], citations, composed_by=f"ollama ({composed[1]})")
        return RagResult(fallback, citations)

    def _compose(self, question: str, hits: list[tuple[float, Chunk]]) -> tuple[str, str] | None:
        import httpx

        model = self.llm.resolve_model()
        if not model:
            return None
        sources = "\n\n".join(f"[{i + 1}] ({c.doc} / {c.heading})\n{c.text}" for i, (_, c) in enumerate(hits))
        system = (
            "Answer the question using ONLY the numbered sources. Cite sources inline like [1]. "
            "Answer in the language of the question (Egyptian Arabic if Arabic). "
            "If the sources do not contain the answer, say you could not find it."
        )
        try:
            with httpx.Client(timeout=self.llm.timeout) as client:
                resp = client.post(
                    f"{self.llm.base_url}/api/chat",
                    json={"model": model, "stream": False, "options": {"temperature": 0.1},
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": f"Sources:\n{sources}\n\nQuestion: {question}"}]},
                )
                text = resp.json().get("message", {}).get("content", "").strip() if resp.status_code == 200 else ""
                return (text, model) if text else None
        except Exception:
            return None
