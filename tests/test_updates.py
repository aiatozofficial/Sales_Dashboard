"""What employees record appears on the admin pages: in the feed, in the count and in the figures."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from activities.feed import team_updates
from activities.services import schedule_follow_up
from leads.services import assign_leads

from .base import AppTestCase


class UpdateTests(AppTestCase):
    def setUp(self):
        self.lead, self.other = self.make_leads(2)
        assign_leads([self.lead.pk, self.other.pk], self.ann, actor=self.admin)
        self.client.force_login(self.admin)
        self.soon = timezone.now() + timedelta(days=1)

    def state(self):
        return self.client.get(reverse("panel:updates")).json()

    def test_everything_an_employee_does_reaches_the_admin(self):
        employee = self.client_class()
        employee.force_login(self.ann)
        page, before = reverse("workspace:lead_detail", args=[self.lead.pk]), self.state()
        self.assertEqual(before["unseen"], 0)
        when = timezone.localtime() - timedelta(minutes=5)
        self.assertEqual(employee.post(page, {
            "activity_type": "CALL", "outcome": "CONNECTED", "interaction_at": f"{when:%Y-%m-%dT%H:%M}", "remarks": "Wants a quotation", "new_status": "INTERESTED",
        }).status_code, 302)
        after = self.state()
        self.assertNotEqual(after["position"], before["position"])
        self.assertEqual(after["unseen"], 1)
        self.assertEqual(employee.post(page, {"action": "follow_up", "due_at": f"{timezone.localtime(self.soon):%Y-%m-%dT%H:%M}", "remarks": "Call again"}).status_code, 302)
        self.assertEqual(self.state()["unseen"], 2)
        self.assertContains(self.client.get(reverse("panel:dashboard")), "data-updates")
        updates_feed = self.client.get(reverse("panel:updates_list"))
        for text in ("Wants a quotation", "Phone Call: Connected", "Interested", "Follow-up scheduled", "Call again"):
            self.assertContains(updates_feed, text)
        self.assertContains(self.client.get(reverse("panel:activity")), "Wants a quotation")
        self.assertContains(self.client.get(reverse("panel:lead_detail", args=[self.lead.pk])), "Wants a quotation")
        self.assertContains(self.client.get(reverse("panel:employee_detail", args=[self.ann.pk])), "Wants a quotation")

    def test_opening_the_list_makes_it_seen(self):
        self.log(self.lead, self.ann)
        self.assertEqual(self.state()["unseen"], 1)
        self.assertContains(self.client.get(reverse("panel:updates_list")), self.lead.customer_name)
        self.assertEqual(self.state()["unseen"], 0)
        self.log(self.other, self.ann)
        self.log(self.other, self.admin)  # one's own work is not news
        self.assertEqual(self.state()["unseen"], 1)

    def test_one_line_for_each_thing_done(self):
        self.log(self.lead, self.ann, next_follow_up_at=self.soon)  # the follow-up belongs to the call
        schedule_follow_up(self.lead.pk, user=self.ann, due_at=self.soon + timedelta(days=1))
        schedule_follow_up(self.other.pk, user=self.ann, due_at=self.soon)
        self.assertEqual([u.text for u in team_updates()], ["Follow-up scheduled", "Follow-up rescheduled", "Phone Call: Connected"])
        assign_leads([self.lead.pk], self.bob, actor=self.admin)  # a new owner is not a new follow-up
        self.assertEqual(len(team_updates()), 3)

    def test_a_completed_follow_up_is_named(self):
        schedule_follow_up(self.lead.pk, user=self.ann, due_at=self.soon)
        self.log(self.lead, self.ann, complete_follow_up=True)
        self.assertEqual(team_updates()[0].text, "Phone Call: Connected, follow-up completed")

    def test_what_was_recorded_last_comes_first(self):
        self.log(self.lead, self.ann)
        self.log(self.other, self.ann, interaction_at=timezone.now() - timedelta(days=3))
        self.assertEqual(team_updates()[0].lead, self.other)

    def test_only_for_administrators(self):
        self.client.force_login(self.ann)
        for name in ("updates", "updates_list"):
            self.assertEqual(self.client.get(reverse(f"panel:{name}")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("workspace:dashboard")), "data-updates")
