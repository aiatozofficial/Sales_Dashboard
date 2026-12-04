"""The two overview pages, the menu and the settings page."""
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp
from leads.models import Lead
from leads.services import assign_leads

from .base import AppTestCase


class OverviewTests(AppTestCase):
    def follow_up(self, lead, employee, due_at):
        return FollowUp.objects.create(lead=lead, employee=employee, due_at=due_at, created_by=employee)

    def test_employee_sees_each_due_follow_up_once_and_only_their_own(self):
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        leads = self.make_leads(5)
        assign_leads([lead.pk for lead in leads[:4]], self.ann, actor=self.admin)
        assign_leads([leads[4].pk], self.bob, actor=self.admin)
        earlier_today = self.follow_up(leads[0], self.ann, noon - timedelta(hours=2))
        yesterday = self.follow_up(leads[1], self.ann, noon - timedelta(days=1))
        later_today = self.follow_up(leads[2], self.ann, noon + timedelta(hours=2))
        self.follow_up(leads[3], self.ann, noon + timedelta(days=1))
        self.follow_up(leads[4], self.bob, noon - timedelta(days=1))
        self.client.force_login(self.ann)
        with mock.patch("django.utils.timezone.now", return_value=noon):
            response = self.client.get(reverse("workspace:dashboard"))
        self.assertEqual(list(response.context["due"]), [yesterday, earlier_today, later_today])
        self.assertEqual((response.context["due_count"], response.context["today_count"], response.context["m"]["overdue"]), (3, 1, 2))
        self.assertNotContains(response, leads[4].customer_name + "<")

    def test_admin_overview_shows_the_situation_now(self):
        leads = self.make_leads(4)
        assign_leads([lead.pk for lead in leads[:3]], self.ann, actor=self.admin)
        self.log(leads[0], self.ann, new_status="CONVERTED")
        self.log(leads[1], self.ann, new_status="LOST")
        self.follow_up(leads[2], self.ann, timezone.now() - timedelta(days=2))
        self.client.force_login(self.admin)
        context = self.client.get(reverse("panel:dashboard")).context
        self.assertEqual([context[k] for k in ("employees", "total_leads", "active_leads", "converted_leads", "pending", "overdue", "waiting")], [2, 4, 2, 1, 1, 1, 1])
        self.assertEqual({s["name"]: s["count"] for s in context["stages"]}, {"New": 2, "In progress": 0, "Qualified": 0, "Converted": 1, "Closed without sale": 1})
        self.assertEqual([row["employee"] for row in context["rows"]], [self.ann])
        for stage in context["stages"]:  # every stage opens exactly the leads it counted
            page = self.client.get(reverse("panel:leads"), {"status": stage["key"]}).context["page"]
            self.assertEqual(page.paginator.count, stage["count"], stage["name"])

    def test_settings_offers_super_admin_pages_only_to_super_admins(self):
        for user, shown in ((self.owner, True), (self.admin, False)):
            self.client.force_login(user)
            page = self.client.get(reverse("panel:settings")).content.decode()
            for name in ("administrators", "audit_log"):
                self.assertEqual(reverse(f"panel:{name}") in page, shown)
            self.assertIn(reverse("password_change"), page)
