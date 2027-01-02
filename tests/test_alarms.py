"""The follow-ups an open employee page rings for."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp
from activities.services import close_lead, schedule_follow_up
from leads.models import Lead
from leads.services import assign_leads

from .base import AppTestCase


class AlarmTests(AppTestCase):
    def setUp(self):
        self.leads = self.make_leads(3)
        assign_leads([lead.pk for lead in self.leads], self.ann, actor=self.admin)
        self.client.force_login(self.ann)

    def plan(self, lead, **ago):
        follow_up = schedule_follow_up(lead.pk, user=self.ann, due_at=timezone.now() + timedelta(days=1))
        FollowUp.objects.filter(pk=follow_up.pk).update(due_at=timezone.now() - timedelta(**ago))
        return follow_up

    def alarms(self):
        return self.client.get(reverse("workspace:alarms")).json()["follow_ups"]

    def test_only_what_is_due_about_now(self):
        self.plan(self.leads[0], minutes=61)
        late, soon = self.plan(self.leads[1], minutes=5), self.plan(self.leads[2], minutes=-1)
        first, second = self.alarms()
        self.assertEqual([first["id"], second["id"]], [late.pk, soon.pk])
        self.assertEqual((first["name"], first["url"]), (self.leads[1].customer_name, reverse("workspace:lead_detail", args=[self.leads[1].pk])))
        self.assertAlmostEqual(first["seconds"], -300, delta=5)
        self.assertAlmostEqual(second["seconds"], 60, delta=5)

    def test_silent_once_done_moved_closed_or_deleted(self):
        for lead in self.leads:
            self.plan(lead, minutes=1)
        self.log(self.leads[0], self.ann, complete_follow_up=True)
        schedule_follow_up(self.leads[1].pk, user=self.ann, due_at=timezone.now() + timedelta(days=1))
        self.assertEqual(len(self.alarms()), 1)
        close_lead(self.leads[2].pk, user=self.ann, reason="INVALID")
        self.assertEqual(self.alarms(), [])
        self.plan(self.leads[0], minutes=1)
        self.assertEqual(len(self.alarms()), 1)
        Lead.all_objects.filter(pk=self.leads[0].pk).update(removed_at=timezone.now())
        self.assertEqual(self.alarms(), [])

    def test_rings_for_the_present_owner_only(self):
        self.plan(self.leads[0], minutes=1)
        self.client.force_login(self.bob)
        self.assertEqual(self.alarms(), [])
        assign_leads([self.leads[0].pk], self.bob, actor=self.admin)
        self.assertEqual(len(self.alarms()), 1)
        self.client.force_login(self.ann)
        self.assertEqual(self.alarms(), [])

    def test_only_employee_pages_have_it(self):
        self.assertContains(self.client.get(reverse("workspace:dashboard")), "js/alarms.js")
        self.assertContains(self.client.get(reverse("workspace:settings")), "data-notifications-on hidden")
        self.assertContains(self.client.get(reverse("workspace:settings")), "data-alert-test")
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(reverse("panel:dashboard")), "js/alarms.js")
