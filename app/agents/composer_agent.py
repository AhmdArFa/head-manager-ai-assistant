"""Response-crafting agent: professional phrasing, grounded content.

The composer improves style only. Every number, name and citation in a
composed answer must come from the executed query results or the retrieved
document passages, never from the model. The grounding guard is the hard
rule: any figure in the composed answer that is not present in the underlying
data sends the answer back to the exact grounded template. With a small local
model this is deliberately conservative: style polish, no content invention.
"""

from __future__ import annotations

import re
from typing import Any

from app.llm import OllamaClient, numbers_in_rows, numbers_in_text

_CITATION_REF = re.compile(r"\[(\d+)\]")


class ComposerAgent:
    """Style layer over grounded answers produced by the specialist agents.

    Two composition paths, both guarded:
    - over rows: for data/SQL answers, allowed numbers are the values in the
      returned rows plus the row count.
    - over documents: for policy (RAG) answers, allowed numbers are the values
      in the retrieved passages plus the citation indices [1..k], and at least
      one citation marker must survive the rewrite.
    """

    def __init__(self, llm: OllamaClient | None):
        self.llm = llm

    @property
    def available(self) -> bool:
        return bool(self.llm and self.llm.enabled)

    def compose_over_rows(
        self,
        question: str,
        intent: str,
        rows: list[dict[str, Any]],
        fallback_answer: str,
    ) -> tuple[str, str]:
        """Polish a data answer. Returns (answer, composed_by).

        The model's phrasing is kept only when every number it mentions exists
        in the returned rows (or is the row count). Otherwise the exact
        template answer is returned, so a confident wrong figure can never
        reach the user.
        """
        if not self.available:
            return fallback_answer, "template"
        answer, model = self.llm.compose_answer(question, intent, rows, fallback_answer)
        if not model or not answer or not answer.strip():
            return fallback_answer, "template"
        if numbers_in_text(answer) <= numbers_in_rows(rows):
            return answer, f"ollama ({model})"
        return fallback_answer, "template"

    def compose_over_documents(
        self,
        question: str,
        passages: list[tuple[str, str, str]],
        citation_count: int,
    ) -> tuple[str, str] | None:
        """Polish a document (RAG) answer. Returns (answer, model) or None.

        passages: (document, heading, text) triples in citation order. The
        model must cite inline like [1]; the answer is rejected when it drops
        all citation markers or mentions a number that is neither in the
        passages nor a citation index. None means: use the template excerpt.
        """
        if not self.available:
            return None
        model = self.llm.resolve_model()
        if not model:
            return None
        sources = "\n\n".join(
            f"[{i + 1}] ({doc} / {heading})\n{text}"
            for i, (doc, heading, text) in enumerate(passages)
        )
        system = (
            "You are the response-crafting agent of a company assistant. Rewrite the answer to the "
            "question in a professional, well-formatted style, using ONLY the numbered sources. "
            "Cite sources inline like [1]. Answer in the language of the question (Egyptian Arabic "
            "if Arabic). Never introduce a number, name or fact that is not in the sources. "
            "If the sources do not contain the answer, say you could not find it."
        )
        text = self._chat(model, system, f"Sources:\n{sources}\n\nQuestion: {question}")
        if not text:
            return None
        allowed = set()
        for _, _, passage_text in passages:
            allowed |= numbers_in_text(passage_text)
        allowed |= {float(i) for i in range(1, citation_count + 1)}  # citation markers [1]..[k]
        if not (numbers_in_text(text) <= allowed):
            return None
        if not _CITATION_REF.search(text):
            return None  # a document answer without its citation loses its grounding
        return text, model

    def _chat(self, model: str, system: str, user: str) -> str:
        """One chat completion against the local model; empty string on any failure."""
        try:
            import httpx

            with httpx.Client(timeout=self.llm.timeout) as client:
                resp = client.post(
                    f"{self.llm.base_url}/api/chat",
                    json={"model": model, "stream": False, "options": {"temperature": 0.1},
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": user}]},
                )
                if resp.status_code != 200:
                    return ""
                return resp.json().get("message", {}).get("content", "").strip()
        except Exception:
            return ""
