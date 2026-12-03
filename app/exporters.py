"""Report export: CSV, Excel and PDF versions of a report agent result.

CSV always works (standard library). Excel needs openpyxl and PDF needs
reportlab + arabic-reshaper + python-bidi (Arabic shaping); when a dependency
is missing the endpoint answers 501 instead of producing a broken file.
"""

from __future__ import annotations

import csv
import io
from typing import Any


class ExportUnavailable(RuntimeError):
    """Raised when the optional dependency for a format is not installed."""


def _sections(report) -> list[tuple[str, list[dict[str, Any]]]]:
    """Group report data rows by their source query for tabular export."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    query_by_table = {s.get("table"): s.get("query_id", s.get("table", "data")) for s in report.sources}
    for row in report.data:
        grouped.setdefault("data", []).append(row)
    return [(query_by_table.get(name, name), rows) for name, rows in grouped.items()]


def export_report(report, fmt: str) -> tuple[bytes, str, str]:
    """Return (content, media_type, filename) for the given format."""
    if fmt == "csv":
        return _to_csv(report), "text/csv; charset=utf-8", "report.csv"
    if fmt == "xlsx":
        return _to_xlsx(report), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "report.xlsx"
    if fmt == "pdf":
        return _to_pdf(report), "application/pdf", "report.pdf"
    raise ValueError(f"unknown format: {fmt}")


def _to_csv(report) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["التقرير"])
    for line in report.answer.splitlines():
        writer.writerow([line])
    if report.data:
        writer.writerow([])
        columns: list[str] = []
        for row in report.data:
            for key in row:
                if key != "section" and key not in columns:
                    columns.append(key)
        writer.writerow(columns)
        for row in report.data:
            writer.writerow([row.get(c, "") for c in columns])
    return "﻿".encode("utf-8") + buffer.getvalue().encode("utf-8")


def _to_xlsx(report) -> bytes:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise ExportUnavailable("openpyxl is not installed: pip install openpyxl") from exc
    wb = Workbook()
    sheet = wb.active
    sheet.title = "التقرير"
    sheet.sheet_view.rightToLeft = True
    for line in report.answer.splitlines():
        sheet.append([line])
    if report.data:
        sheet_data = wb.create_sheet("البيانات")
        sheet_data.sheet_view.rightToLeft = True
        columns: list[str] = []
        for row in report.data:
            for key in row:
                if key != "section" and key not in columns:
                    columns.append(key)
        sheet_data.append(columns)
        for row in report.data:
            sheet_data.append([row.get(c, "") for c in columns])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _to_pdf(report) -> bytes:
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen import canvas
    except ImportError as exc:
        raise ExportUnavailable(
            "PDF export needs: pip install reportlab arabic-reshaper python-bidi"
        ) from exc

    font_name = "Helvetica"
    for candidate in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                      "/usr/share/fonts/dejavu/DejaVuSans.ttf",
                      "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        try:
            pdfmetrics.registerFont(TTFont("ExportFont", candidate))
            font_name = "ExportFont"
            break
        except Exception:
            continue

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    y = height - 50
    pdf.setFont(font_name, 11)

    def shape(line: str) -> str:
        try:
            return get_display(arabic_reshaper.reshape(line))
        except Exception:
            return line

    for line in report.answer.splitlines():
        if y < 50:
            pdf.showPage()
            pdf.setFont(font_name, 11)
            y = height - 50
        pdf.drawRightString(width - 50, y, shape(line))
        y -= 16
    pdf.save()
    return buffer.getvalue()
