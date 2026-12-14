"""Reports as CSV / Excel (apps.documents.tabular)."""

import io

from django.test import SimpleTestCase, TestCase
from openpyxl import load_workbook

from . import tabular


def xlsx(body):
    return load_workbook(io.BytesIO(body))


SUMMARY = {
    "branch_name": "Thika",
    "period_start": "2026-10-01",
    "period_end": "2026-10-31",
    "notes": ["Counts only."],
    "sections": [
        {
            "title": "New episodes",
            "scope": "branch",
            "total_label": "Episodes opened",
            "total": {"value": 12, "display": "12", "masked": None},
            "breakdowns": [
                {
                    "title": "By sex",
                    "rows": [
                        {"label": "Female", "value": 9, "display": "9", "masked": None},
                        {"label": "Male", "value": None, "display": "<5", "masked": "small"},
                    ],
                }
            ],
            "notes": ["Episodes opened in the period."],
        },
        {
            "title": "Waiting time",
            "scope": "branch",
            "total_label": "Started treatment",
            "total": {"value": 6, "display": "6", "masked": None},
            "median_days": {"value": 4.5, "display": "4.5 days", "masked": None},
            "breakdowns": [],
            "notes": [],
        },
        {
            "title": "Naloxone",
            "scope": "organization",
            "total_label": "Kits issued",
            "total": {"value": 0, "display": "0", "masked": None},
            "breakdowns": [],
            "notes": [],
        },
    ],
}


class SectionsSheetTests(SimpleTestCase):
    def test_every_total_and_row_with_branch_and_period_withheld_counts_stay_text(self):
        sheet = tabular.sections_sheet(SUMMARY)
        self.assertEqual(sheet.columns, tabular.SECTION_COLUMNS)
        rows = [r[3:] for r in sheet.rows]
        self.assertEqual(
            rows,
            [
                ["New episodes", "Episodes opened", "", 12],
                ["New episodes", "By sex", "Female", 9],
                ["New episodes", "By sex", "Male", "<5"],
                ["Waiting time", "Started treatment", "", 6],
                ["Waiting time", "Median wait (days)", "", 4.5],
                ["Naloxone (organisation-wide)", "Kits issued", "", 0],
            ],
        )
        self.assertTrue(all(r[:3] == ["Thika", "2026-10-01", "2026-10-31"] for r in sheet.rows))
        self.assertEqual(
            tabular.section_notes(SUMMARY),
            ["Counts only.", "New episodes: Episodes opened in the period."],
        )


class RenderTests(SimpleTestCase):
    def report(self):
        return tabular.TabularReport(
            title="Test report",
            filename="test report/x",
            about=[("Branch", "Thika"), ("Odd", '=HYPERLINK("http://x")')],
            sheets=[
                tabular.Sheet(
                    "Main", ["Name", "Value"], [["=1+1", 3], ["-5 days", None], ["ok", "<5"]]
                ),
                tabular.Sheet("Second: [x]", ["A"], [["b"]]),
            ],
            notes=["A note."],
        )

    def test_csv_has_a_bom_the_main_sheet_and_no_live_formulas(self):
        body = tabular.render_csv(self.report()).decode("utf-8")
        self.assertTrue(body.startswith("﻿"))
        lines = body.lstrip("﻿").splitlines()
        self.assertEqual(lines, ["Name,Value", "'=1+1,3", "'-5 days,", "ok,<5"])

    def test_xlsx_has_about_and_each_sheet_formulas_stored_as_text(self):
        book = xlsx(tabular.render_xlsx(self.report()))
        self.assertEqual(book.sheetnames, ["About", "Main", "Second- -x-"])
        main = book["Main"]
        self.assertEqual([c.value for c in main[1]], ["Name", "Value"])
        self.assertEqual(main["A2"].value, "=1+1")
        self.assertEqual(main["A2"].data_type, "s")
        self.assertEqual(main["B2"].value, 3)
        self.assertEqual(main["B4"].value, "<5")
        about = book["About"]
        self.assertEqual(about["A1"].value, "Test report")
        self.assertEqual(about["B4"].data_type, "s")
        self.assertIn("A note.", [c.value for c in about["A"]])


class RespondTests(TestCase):
    report = RenderTests.report

    def test_respond_names_the_file_and_never_caches(self):
        response = tabular.respond(self.report(), "xlsx")
        self.assertEqual(response["Content-Type"], tabular.CONTENT_TYPES["xlsx"])
        self.assertEqual(
            response["Content-Disposition"], 'attachment; filename="test-report-x.xlsx"'
        )
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_every_download_is_an_export_with_its_row_counts(self):
        """DHA gap G33: what left the system, and how much of it."""
        from apps.sysadmin_audit.models import AuditLogEntry
        from apps.tenancy.context import platform_admin_context

        tabular.respond(self.report(), "xlsx")
        tabular.respond(self.report(), "csv")
        with platform_admin_context():
            diffs = [
                e.field_diff
                for e in AuditLogEntry.objects.filter(
                    action=AuditLogEntry.ACTION_EXPORT, model="documents.spreadsheet"
                )
            ]
        self.assertCountEqual(
            diffs,
            [
                {"format": "xlsx", "rows": {"Main": 3, "Second: [x]": 1}},
                {"format": "csv", "rows": {"Main": 3}},
            ],
        )
