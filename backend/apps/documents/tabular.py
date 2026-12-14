"""
Reports as files: CSV, Excel (.xlsx) and PDF from one description of the
report (owner request 2026-11-30: "most of the reports … csv, excel and pdfs").

A report describes its figures once as a `TabularReport`: a title, the facts
that identify it (organisation, branch, period, who compiled it), one or more
`Sheet`s of columns and rows, and notes. Then:

- `?output=xlsx` → an Excel workbook: one worksheet per sheet, plus "About"
  with the identifying facts and the notes.
- `?output=csv` → the first (main) sheet as CSV, UTF-8 with a BOM so Excel
  opens it correctly. A report whose rows need their context carries it in its
  own columns (branch, period), so the file explains itself once it has left.
- PDF and the on-screen preview stay with each report's own print template
  (apps.documents.printing); `render_pdf_table()` is the generic layout for a
  report that has none.

Safety:
- Cells that would start a spreadsheet formula (=, +, -, @, tab, CR) are written
  as text: in CSV prefixed with an apostrophe, in Excel stored as a string —
  never as a formula (CSV / formula injection).
- Nothing is computed here: a count withheld under the small-number rule stays
  the text the report holds ("<5"), in every format.
- The caller audits the opening, as for a PDF; every spreadsheet download is
  also logged here as an EXPORT with its row count per sheet (DHA gap G33).
"""

import csv
import io
from dataclasses import dataclass, field

from django.http import HttpResponse

from .printing import safe_filename

FORMATS = ("csv", "xlsx")
CONTENT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
OUTPUT_LABELS = {"csv": "CSV download", "xlsx": "Excel download", "pdf": "PDF download"}
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


@dataclass
class Sheet:
    title: str
    columns: list
    rows: list = field(default_factory=list)


@dataclass
class TabularReport:
    title: str
    filename: str
    about: list = field(default_factory=list)  # [(label, value)]
    sheets: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def wanted(request):
    """'csv' or 'xlsx' when the request asks for a spreadsheet file, else None."""
    output = request.query_params.get("output")
    return output if output in FORMATS else None


def output_label(request):
    """What the request downloads, for the audit entry."""
    return OUTPUT_LABELS.get(request.query_params.get("output"), "preview")


def _is_formula(value):
    return isinstance(value, str) and value.startswith(_FORMULA_START)


def _csv_value(value):
    if value is None:
        return ""
    if _is_formula(value):
        return "'" + value
    return value


def render_csv(report):
    sheet = report.sheets[0]
    out = io.StringIO()
    out.write("﻿")  # BOM: Excel reads the file as UTF-8
    writer = csv.writer(out)
    writer.writerow([_csv_value(c) for c in sheet.columns])
    for row in sheet.rows:
        writer.writerow([_csv_value(v) for v in row])
    return out.getvalue().encode("utf-8")


def _sheet_name(title, used):
    # Excel: at most 31 characters, none of : \\ / ? * [ ], unique in the book.
    name = "".join("-" if ch in ":\\/?*[]" else ch for ch in title)[:31] or "Sheet"
    base, n = name, 2
    while name.lower() in used:
        suffix = f" ({n})"
        name = base[: 31 - len(suffix)] + suffix
        n += 1
    used.add(name.lower())
    return name


def _put(ws, row, col, value):
    cell = ws.cell(row=row, column=col)
    if value is None:
        return cell
    cell.value = value
    if _is_formula(value):
        cell.data_type = "s"  # text, never a formula
    return cell


def render_xlsx(report):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    used = set()
    bold = Font(bold=True)

    about = wb.active
    about.title = _sheet_name("About", used)
    _put(about, 1, 1, report.title).font = Font(bold=True, size=13)
    r = 3
    for label, value in report.about:
        _put(about, r, 1, label).font = bold
        _put(about, r, 2, value)
        r += 1
    if report.notes:
        r += 1
        _put(about, r, 1, "Notes").font = bold
        for note in report.notes:
            r += 1
            _put(about, r, 1, note)
    about.column_dimensions["A"].width = 28
    about.column_dimensions["B"].width = 60

    for sheet in report.sheets:
        ws = wb.create_sheet(_sheet_name(sheet.title, used))
        widths = [len(str(c)) for c in sheet.columns]
        for c, column in enumerate(sheet.columns, start=1):
            _put(ws, 1, c, column).font = bold
        for r, row in enumerate(sheet.rows, start=2):
            for c, value in enumerate(row, start=1):
                _put(ws, r, c, value)
                if c <= len(widths):
                    widths[c - 1] = max(widths[c - 1], len(str(value or "")))
        for c, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(c)].width = min(max(width + 2, 8), 60)
        ws.freeze_panes = "A2"

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def respond(report, output):
    """The report as a CSV or Excel download."""
    from apps.sysadmin_audit.audit import write_event
    from apps.sysadmin_audit.models import AuditLogEntry
    from apps.tenancy.context import get_current_organization_id

    body = render_csv(report) if output == "csv" else render_xlsx(report)
    # CSV carries only the first sheet.
    sheets = report.sheets[:1] if output == "csv" else report.sheets
    write_event(
        get_current_organization_id(),
        AuditLogEntry.ACTION_EXPORT,
        "documents.spreadsheet",
        report.filename,
        {"format": output, "rows": {sheet.title: len(sheet.rows) for sheet in sheets}},
    )
    response = HttpResponse(body, content_type=CONTENT_TYPES[output])
    response["Content-Disposition"] = (
        f'attachment; filename="{safe_filename(report.filename)}.{output}"'
    )
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def render_pdf_table(request, report, letterhead, meta=(), end_meta=""):
    """A report with no print template of its own, in the shared document layout
    (preview, or `?output=pdf`): its About facts, every sheet as a table, notes."""
    from . import printing

    html = printing.render(
        "documents/print/tabular.html",
        {
            "title": report.title,
            "letterhead": letterhead,
            "meta": list(meta),
            "report": report,
            "end_meta": end_meta,
        },
    )
    return printing.respond(request, html, report.filename)


# ── the sectioned count reports (Clinical Report, NACADA NDO) ───────────────


SECTION_COLUMNS = [
    "Branch",
    "Period start",
    "Period end",
    "Section",
    "Measure",
    "Category",
    "Value",
]


def _count(cell):
    """A stored count cell → a number, or its withheld text ("<5")."""
    if cell.get("value") is not None:
        return cell["value"]
    return cell.get("display", "")


def sections_sheet(summary, title="Figures"):
    """The sections of a count report (clinical_report / nacada_report shape) as
    one long table: each section's total and every breakdown row, with the
    branch and period on every row."""
    branch = summary.get("branch_name", "")
    start, end = summary.get("period_start", ""), summary.get("period_end", "")
    rows = []
    for section in summary.get("sections", []):
        scope = (
            f"{section['title']} (organisation-wide)"
            if section.get("scope") == "organization"
            else section["title"]
        )
        rows.append(
            [
                branch,
                start,
                end,
                scope,
                section.get("total_label", ""),
                "",
                _count(section["total"]),
            ]
        )
        if section.get("median_days"):
            median = section["median_days"]
            rows.append([branch, start, end, scope, "Median wait (days)", "", _count(median)])
        for breakdown in section.get("breakdowns", []):
            for row in breakdown.get("rows", []):
                rows.append(
                    [branch, start, end, scope, breakdown["title"], row["label"], _count(row)]
                )
    return Sheet(title, SECTION_COLUMNS, rows)


def section_notes(summary):
    notes = list(summary.get("notes", []))
    for section in summary.get("sections", []):
        notes.extend(f"{section['title']}: {note}" for note in section.get("notes", []))
    return notes
