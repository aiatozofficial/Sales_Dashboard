"""The complete report of one employee, and those of all employees as separate files."""
import io
import zipfile
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from audit.models import AuditLog
from leads.services import assign_leads

from .base import AppTestCase


class EmployeeReportTests(AppTestCase):
    def setUp(self):
        self.mine, self.other = self.make_leads(2)
        for lead, user in ((self.mine, self.ann), (self.other, self.bob)):
            assign_leads([lead.pk], user, actor=self.admin)
            self.log(lead, user, remarks=f"Note of {user}", next_follow_up_at=timezone.now() + timedelta(hours=1))
        self.client.force_login(self.admin)

    def get(self, name="employee_report", *args, **query):
        return self.client.get(reverse(f"panel:{name}", args=args), query)

    def book(self, data):
        return {s.title: list(s.iter_rows(values_only=True)) for s in load_workbook(io.BytesIO(data)).worksheets}

    def check(self, sheets, user, lead, others):
        self.assertEqual(list(sheets), ["Summary", sheets_trend(sheets), "Leads received", "Activity history", "Follow-ups"])
        summary = dict(sheets["Summary"][1:])
        self.assertEqual((summary["Employee"], summary["Calls attempted"], summary["Leads held now"]), (user.full_name, 1, 1))
        for title in ("Leads received", "Activity history", "Follow-ups"):
            self.assertEqual(len(sheets[title]), 2, title)
            self.assertIn(lead.customer_name, sheets[title][1], title)
        self.assertNotIn(others.customer_name, str(sheets))

    def test_one_employee(self):
        response = self.get("employee_report", self.ann.pk, period="all")
        self.assertIn("e-ann-ann-report-", response["Content-Disposition"])
        self.check(self.book(response.getvalue()), self.ann, self.mine, self.other)
        self.assertEqual(AuditLog.objects.get(action="report.downloaded").object_id, str(self.ann.pk))

    def test_period_and_pdf(self):
        day = (timezone.localdate() - timedelta(days=400)).isoformat()
        sheets = self.book(self.get("employee_report", self.ann.pk, start=day, end=day).getvalue())
        self.assertEqual([len(sheets[t]) for t in ("Leads received", "Activity history", "Follow-ups")], [1, 1, 1])
        self.assertTrue(self.get("employee_report", self.ann.pk, format="pdf").getvalue().startswith(b"%PDF"))
        with override_settings(PDF_MAX_ROWS=3):
            self.assertRedirects(self.get("employee_report", self.ann.pk, format="pdf"), reverse("panel:employee_detail", args=[self.ann.pk]) + "?format=pdf")
        self.assertEqual(self.get("employee_report", self.ann.pk, format="exe").status_code, 302)
        self.assertEqual(self.get("employee_report", self.admin.pk).status_code, 404)

    def test_every_employee_in_a_separate_file(self):
        archive = zipfile.ZipFile(io.BytesIO(self.get("employee_reports", period="all").getvalue()))
        names = sorted(archive.namelist())
        self.assertEqual([name.split("-report-")[0] for name in names], ["e-ann-ann", "e-bob-bob"])
        self.check(self.book(archive.read(names[0])), self.ann, self.mine, self.other)
        self.check(self.book(archive.read(names[1])), self.bob, self.other, self.mine)

    def test_buttons(self):
        page = self.get("employees").content.decode()
        for name, args in (("employee_report", [self.ann.pk]), ("employee_report", [self.bob.pk]), ("employee_reports", [])):
            self.assertIn(reverse(f"panel:{name}", args=args), page)
        self.assertContains(self.get("employee_detail", self.ann.pk, period="7d"), f"{reverse('panel:employee_report', args=[self.ann.pk])}?period=7d&amp;format=pdf")


def sheets_trend(sheets):
    return next(title for title in sheets if title.endswith(" performance"))
