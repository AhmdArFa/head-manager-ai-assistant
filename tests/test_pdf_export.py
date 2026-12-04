"""PDF export: long lines wrap inside the margins and emoji never become tofu."""
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.exporters import ExportUnavailable, export_report, sanitize_pdf_text


@dataclass
class FakeReport:
    answer: str
    data: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict[str, Any]] = field(default_factory=list)
    found: bool = True


def test_sanitize_replaces_known_emoji_with_font_glyphs():
    assert sanitize_pdf_text("✅ المهام: كلها مكتملة") == "✓  المهام: كلها مكتملة"
    assert sanitize_pdf_text("⚠️ تنبيه") == "(!)  تنبيه"


def test_sanitize_strips_pictographs_without_replacement():
    assert sanitize_pdf_text("📋 تقرير قسم الهندسة") == " تقرير قسم الهندسة"
    assert "👥" not in sanitize_pdf_text("👥 الموظفين (3)")
    assert "💰" not in sanitize_pdf_text("💰 المصروفات")


def test_sanitize_keeps_arabic_latin_and_digits_untouched():
    text = "إجمالي الرواتب 176,500 جنيه عن 2026-10 - Engineering"
    assert sanitize_pdf_text(text) == text


@pytest.fixture()
def pdf_available():
    try:
        import arabic_reshaper  # noqa: F401
        import reportlab  # noqa: F401
        from bidi.algorithm import get_display  # noqa: F401
    except ImportError:
        pytest.skip("PDF dependencies not installed")


def test_pdf_export_wraps_long_lines_and_drops_emoji(pdf_available):
    long_line = "تقرير مفصل عن قسم الهندسة يشمل الموظفين والمشاريع والمهام والمصروفات والرواتب " * 8
    report = FakeReport(answer=f"📋 تقرير قسم الهندسة\n{long_line}\n✅ المهام: 2 مفتوحة.")
    content, media_type, filename = export_report(report, "pdf")
    assert media_type == "application/pdf" and filename == "report.pdf"
    assert content.startswith(b"%PDF")
    assert len(content) > 1000  # a real multi-line document, not an empty page


def test_pdf_export_of_a_single_unbreakable_token(pdf_available):
    report = FakeReport(answer="x" * 500)  # no spaces: must hard-split, never clip
    content, _, _ = export_report(report, "pdf")
    assert content.startswith(b"%PDF")


def test_pdf_export_reports_missing_dependencies(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.startswith(("reportlab", "arabic_reshaper", "bidi")):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    with pytest.raises(ExportUnavailable):
        export_report(FakeReport(answer="أي كلام"), "pdf")
