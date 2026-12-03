"""Activity logging, follow-ups, performance figures and downloads."""
import io
from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from activities.models import FollowUp
from activities.services import lead_timeline, schedule_follow_up
from leads.services import assign_leads, unassign_leads
from reports import metrics
from reports.catalog import REPORTS
from reports.periods import Period, preset_period

from .base import AppTestCase


class ActivityTests(AppTestCase):
    def setUp(self):
        self.lead = self.make_leads(1)[0]
        assign_leads([self.lead.pk], self.ann, actor=self.admin)
        self.soon = timezone.now() + timedelta(days=1)

    def test_status_change_is_logged(self):
        activity = self.log(self.lead, self.ann, new_status="INTERESTED")
        self.assertEqual((activity.previous_status, activity.new_status, activity.lead_owner), ("NEW", "INTERESTED", self.ann))
        with self.assertRaises(TypeError):
            activity.save()

    def test_a_worked_lead_is_no_longer_new(self):
        self.assertEqual(self.log(self.lead, self.ann, outcome="NO_ANSWER").new_status, "CALL_ATTEMPTED")
        self.assertEqual(self.log(self.lead, self.ann, outcome="BUSY").new_status, "")

    def test_follow_up_life_cycle(self):
        self.log(self.lead, self.ann, next_follow_up_at=self.soon)
        schedule_follow_up(self.lead.pk, user=self.ann, due_at=self.soon + timedelta(days=1), remarks="Asked for later")
        self.assertEqual(FollowUp.objects.filter(status="RESCHEDULED").count(), 1)
        activity = self.log(self.lead, self.ann, complete_follow_up=True, next_follow_up_at=self.soon)
        self.assertEqual(activity.completed_follow_up.status, "COMPLETED")
        self.assertEqual(FollowUp.objects.pending().get().due_at, self.soon)
        self.log(self.lead, self.ann, new_status="LOST")
        self.assertEqual(FollowUp.objects.pending().count(), 0)

    def test_rules(self):
        bad = [
            {"new_status": "FOLLOW_UP"},
            {"new_status": "LOST", "next_follow_up_at": self.soon},
            {"next_follow_up_at": timezone.now() - timedelta(hours=1)},
        ]
        for values in bad:
            with self.assertRaises(ValidationError, msg=values):
                self.log(self.lead, self.ann, **values)
        self.lead.refresh_from_db()
        self.assertEqual((self.lead.status, self.lead.activities.count()), ("NEW", 0))

    def test_form_shows_errors(self):
        self.client.force_login(self.ann)
        response = self.client.post(reverse("workspace:lead_detail", args=[self.lead.pk]), {
            "activity_type": "EMAIL", "outcome": "BUSY", "new_status": "FOLLOW_UP", "remarks": "",
            "interaction_at": timezone.localtime(self.soon).strftime("%Y-%m-%dT%H:%M"),
        })
        self.assertEqual(set(response.context["activity_form"].errors), {"outcome", "remarks", "interaction_at", "next_follow_up_at"})

    def test_timeline_contains_everything(self):
        self.log(self.lead, self.ann, next_follow_up_at=self.soon)
        assign_leads([self.lead.pk], self.bob, actor=self.admin)
        unassign_leads([self.lead.pk], actor=self.admin)
        titles = " | ".join(event.title for event in lead_timeline(self.lead))
        for text in ("Lead created", "Assigned to Ann", "Phone Call: Connected", "Follow-up scheduled", "transferred",
                     "Reassigned from Ann to Bob", "Returned to the unassigned pool", "cancelled"):
            self.assertIn(text, titles)


class MetricTests(AppTestCase):
    def test_figures(self):
        a, b, c = self.make_leads(3)
        assign_leads([a.pk, b.pk], self.ann, actor=self.admin)
        assign_leads([c.pk], self.bob, actor=self.admin)
        self.log(a, self.ann, outcome="NO_ANSWER")
        self.log(a, self.ann, new_status="QUALIFIED")
        self.log(a, self.admin, new_status="CONVERTED", activity_type="EMAIL", outcome="REPLIED")  # credited to Ann
        self.log(b, self.ann, outcome="CALLBACK", next_follow_up_at=timezone.now() + timedelta(hours=1))
        FollowUp.objects.update(due_at=timezone.now() - timedelta(hours=1))
        rows = {r["employee"]: r for r in metrics.employee_metrics(Period())}
        expected = {"assigned": 2, "total_leads": 2, "active_leads": 1, "calls": 3, "connections": 2, "connect_rate": 66.7, "interactions": 3,
                    "contacted": 2, "follow_ups_completed": 0, "pending": 1, "overdue": 1, "qualified": 1, "converted": 1, "conversion_rate": 50.0}
        self.assertEqual({k: rows[self.ann][k] for k in expected}, expected)
        self.assertEqual((rows[self.bob]["assigned"], rows[self.bob]["calls"], rows[self.bob]["conversion_rate"]), (1, 0, 0.0))
        team = metrics.team_metrics(Period())
        self.assertEqual((team["assigned"], team["interactions"], team["contacted"], team["converted"], team["conversion_rate"]), (3, 4, 2, 1, 33.3))
        self.log(a, self.ann, new_status="LOST")  # the sale fell through
        self.assertEqual(metrics.one_employee_metrics(self.ann, Period())["converted"], 0)

    def test_period_uses_local_days(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        today = timezone.localdate()
        midnight = timezone.make_aware(datetime.combine(today, time.min))
        self.log(lead, self.ann, interaction_at=midnight)
        self.log(lead, self.ann, interaction_at=midnight - timedelta(minutes=1))
        self.assertEqual(metrics.one_employee_metrics(self.ann, preset_period("today"))["calls"], 1)
        trend = metrics.trend(preset_period("7d"), "day", self.ann)
        self.assertEqual([r["calls"] for r in trend], [0, 0, 0, 0, 0, 1, 1])
        for unit in ("week", "month"):
            self.assertEqual(sum(r["calls"] for r in metrics.trend(Period(), unit)), 2)


class ReportTests(AppTestCase):
    def setUp(self):
        lead, self.risky = self.make_leads(2)
        self.risky.customer_name, self.risky.phone = "=HYPERLINK(1)", "+91 98000 00001"
        self.risky.save()
        assign_leads([lead.pk, self.risky.pk], self.ann, actor=self.admin)
        self.log(lead, self.ann, new_status="INTERESTED", next_follow_up_at=timezone.now() + timedelta(days=2))
        self.client.force_login(self.admin)

    def download(self, key, file_format, **filters):
        response = self.client.get(reverse("panel:report_download", args=[key]), {"format": file_format, **filters})
        self.assertEqual(response.status_code, 200, f"{key} {file_format}")
        return b"".join(response.streaming_content)

    def test_every_report_in_every_format(self):
        for key in REPORTS:
            self.assertEqual(self.client.get(reverse("panel:report", args=[key])).status_code, 200, key)
            self.assertTrue(self.download(key, "csv").startswith(b"\xef\xbb\xbf"))
            self.assertTrue(load_workbook(io.BytesIO(self.download(key, "xlsx"))).active.max_row >= 1)
            self.assertTrue(self.download(key, "pdf").startswith(b"%PDF"))

    def test_filters_apply_to_the_file(self):
        self.assertIn(b"=HYPERLINK", self.download("leads", "csv"))
        self.assertNotIn(b"=HYPERLINK", self.download("leads", "csv", status="INTERESTED"))
        self.assertEqual(self.download("leads", "csv", employee=self.bob.pk).count(b"\n"), 1)
        bad = self.client.get(reverse("panel:report_download", args=["leads"]), {"format": "csv", "employee": "999999"})
        self.assertEqual(bad.status_code, 302)  # never falls back to everything

    def test_text_cannot_become_a_formula(self):
        text = self.download("leads", "csv").decode()
        self.assertIn("'=HYPERLINK(1)", text)
        self.assertIn(",+91 98000 00001,", text)
        cells = [c for row in load_workbook(io.BytesIO(self.download("leads", "xlsx"))).active.iter_rows() for c in row]
        self.assertEqual([c.data_type for c in cells if c.value == "=HYPERLINK(1)"], ["s"])

    @override_settings(PDF_MAX_ROWS=1)
    def test_oversized_pdf_is_refused_with_advice(self):
        response = self.client.get(reverse("panel:report_download", args=["leads"]), {"format": "pdf"}, follow=True)
        self.assertContains(response, "choose Excel or CSV")

    def test_lead_list_export_follows_filters(self):
        response = self.client.get(reverse("panel:lead_export"), {"format": "csv", "status": "INTERESTED"})
        self.assertEqual(b"".join(response.streaming_content).count(b"\n"), 2)
