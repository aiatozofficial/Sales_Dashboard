"""Closing a lead without a follow-up, and correcting remarks without logging another call."""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp, LeadActivity
from activities.services import close_lead
from audit.models import AuditLog
from leads.services import assign_leads
from reports import metrics
from reports.periods import Period

from .base import AppTestCase

FIGURES = ("calls", "connections", "interactions", "contacted")


class LeadPageActionTests(AppTestCase):
    def setUp(self):
        self.lead = self.make_leads(1)[0]
        assign_leads([self.lead.pk], self.ann, actor=self.admin)
        self.url = reverse("workspace:lead_detail", args=[self.lead.pk])
        self.client.force_login(self.ann)

    def figures(self):
        row = metrics.one_employee_metrics(self.ann, Period())
        return [row[name] for name in FIGURES]

    def close(self, **data):
        return self.client.post(self.url, {"action": "close", "reason": "INVALID", "remarks": "", **data}, follow=True)

    def edit(self, activity, remarks, url=None):
        return self.client.post(url or self.url, {"action": "edit_remarks", "activity": activity.pk, "remarks": remarks}, follow=True)

    def test_close_after_a_call_adds_no_call_and_ends_the_follow_up(self):
        self.log(self.lead, self.ann, next_follow_up_at=timezone.now() + timedelta(days=1))
        before = self.figures()
        self.assertContains(self.client.get(self.url), 'href="#close"')
        page = self.close()
        self.assertContains(page, "This lead is closed: Invalid.")
        self.assertNotContains(page, 'href="#close"')
        self.assertEqual(self.figures(), before)
        self.assertEqual(before, [1, 1, 1, 1])
        self.assertEqual(FollowUp.objects.get().status, "CANCELLED")
        self.assertEqual(metrics.team_metrics(Period())["invalid"], 1)
        self.assertEqual(sum(metrics.contact_types(Period()).values()), 1)

    def test_close_without_any_call_is_not_a_contact(self):
        self.close(reason="NOT_INTERESTED", remarks="Wrong person")
        self.assertEqual(self.figures(), [0, 0, 0, 0])
        self.assertEqual(metrics.funnel(Period())["contacted"], 0)
        self.assertEqual(metrics.first_responses(Period())[None]["responded"], 0)
        self.assertContains(self.client.get(self.url), "Wrong person")

    def test_close_needs_a_valid_reason_and_an_open_lead(self):
        for reason in ("", "CONVERTED", "NEW"):
            self.assertTrue(self.close(reason=reason).context["close_form"].errors, reason)
        self.assertEqual(LeadActivity.objects.count(), 0)
        close_lead(self.lead.pk, user=self.ann, reason="LOST")
        with self.assertRaises(ValidationError):
            close_lead(self.lead.pk, user=self.ann, reason="INVALID")

    def test_edit_changes_the_same_entry_only(self):
        activity = self.log(self.lead, self.ann, remarks="Cal tomorow", next_follow_up_at=timezone.now() + timedelta(days=1))
        keep = LeadActivity.objects.values().get()
        before = self.figures()
        page = self.edit(activity, "Call tomorrow")
        self.assertContains(page, "Edited")
        self.assertNotContains(page, "Cal tomorow")
        now = LeadActivity.objects.values().get()  # still one entry
        self.assertEqual({k for k in now if now[k] != keep[k]}, {"remarks", "remarks_edited_at"})
        self.assertEqual(self.figures(), before)
        self.assertEqual(FollowUp.objects.get().remarks, "Call tomorrow")
        entry = AuditLog.objects.get(action="lead.remarks_edited")
        self.assertEqual((entry.actor, entry.metadata["changes"]["Remarks"]), (self.ann, ["Cal tomorow", "Call tomorrow"]))

    def test_edit_reaches_the_completed_follow_up(self):
        self.log(self.lead, self.ann, remarks="First", next_follow_up_at=timezone.now() + timedelta(days=1))
        second = self.log(self.lead, self.ann, remarks="Secnd", complete_follow_up=True)
        self.edit(second, "Second")
        follow_up = FollowUp.objects.get()
        self.assertEqual((follow_up.remarks, follow_up.closing_remarks), ("First", "Second"))

    def test_empty_or_unchanged_remarks(self):
        activity = self.log(self.lead, self.ann, remarks="Fine")
        self.assertContains(self.edit(activity, "  "), "Remarks can&#x27;t be empty.")
        self.edit(activity, "Fine")
        activity.refresh_from_db()
        self.assertEqual((activity.remarks, activity.remarks_edited_at), ("Fine", None))

    def test_who_can_edit(self):
        by_admin = self.log(self.lead, self.admin, remarks="From the admin")
        self.assertNotContains(self.client.get(self.url), "Edit remarks")
        self.assertEqual(self.edit(by_admin, "Changed").status_code, 403)
        other = self.make_leads(1)[0]
        assign_leads([other.pk], self.bob, actor=self.admin)
        bobs = self.log(other, self.bob, remarks="Bob's")
        self.assertEqual(self.edit(bobs, "Changed").status_code, 403)
        self.assertEqual(self.edit(bobs, "Changed", reverse("workspace:lead_detail", args=[other.pk])).status_code, 404)
        mine = self.log(self.lead, self.ann, remarks="Mine")
        self.client.force_login(self.admin)
        self.edit(mine, "By admin", reverse("panel:lead_detail", args=[self.lead.pk]))
        mine.refresh_from_db()
        self.assertEqual(mine.remarks, "By admin")
        assign_leads([self.lead.pk], self.bob, actor=self.admin)
        self.client.force_login(self.ann)
        self.assertEqual(self.edit(mine, "Too late").status_code, 404)
