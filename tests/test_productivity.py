"""Employee productivity: every figure against one worked out by hand, and who may see it."""
from datetime import date, datetime, timedelta

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.templatetags.navigation import clock
from activities.models import FollowUp, LeadActivity
from leads.models import Lead, LeadAssignment
from leads.services import assign_leads, unassign_leads
from reports import metrics
from reports.periods import Period, preset_period

from .base import AppTestCase

HOUR, DAY = timedelta(hours=1), timedelta(days=1)


class ProductivityCase(AppTestCase):
    def setUp(self):
        self.now = timezone.now()

    def give(self, lead, user, ago):
        """Assign a lead as if it had happened `ago`."""
        assign_leads([lead.pk], user, actor=self.admin)
        LeadAssignment.objects.filter(lead=lead, ended_at=None).update(assigned_at=self.now - ago)

    def log_at(self, lead, user, ago, happened=None, **values):
        """Record an interaction as if it had been entered `ago`, about something that happened at `happened` ago."""
        activity = self.log(lead, user, **values)
        LeadActivity.objects.filter(pk=activity.pk).update(recorded_at=self.now - ago, interaction_at=self.now - (happened or ago))
        return activity

    def open(self, user, name, *args, **query):
        self.client.force_login(user)
        return self.client.get(reverse(name, args=args), query)


class FirstResponseTests(ProductivityCase):
    def test_median_counts_only_answered_leads_and_says_how_many(self):
        leads = self.make_leads(4)
        for lead, hours in zip(leads, (1, 2, 9, None)):
            self.give(lead, self.ann, 2 * DAY)
            if hours:
                self.log_at(lead, self.ann, 2 * DAY - hours * HOUR)
                self.log_at(lead, self.ann, HOUR / 2)  # a later interaction changes nothing
        found = metrics.first_responses(Period())
        self.assertEqual(found[self.ann.pk], {"median": 2 * 3600, "responded": 3, "held": 4})
        self.assertEqual(found[None], found[self.ann.pk])

    def test_dating_back_does_not_help(self):
        lead, = self.make_leads(1)
        self.give(lead, self.ann, 2 * DAY)
        self.log_at(lead, self.ann, DAY, happened=2 * DAY - HOUR)  # says one hour, entered after a day
        self.assertEqual(metrics.first_responses(Period())[self.ann.pk]["median"], 24 * 3600)
        row = Lead.objects.with_first_response().get()
        self.assertEqual((row.first_recorded, row.first_interaction), (self.now - DAY, self.now - 2 * DAY + HOUR))

    def test_each_owner_has_a_time_of_their_own(self):
        lead, = self.make_leads(1)
        self.give(lead, self.ann, 10 * DAY)
        self.log_at(lead, self.ann, 9 * DAY)
        self.give(lead, self.bob, 3 * DAY)
        found = metrics.first_responses(Period())
        self.assertNotIn(self.ann.pk, found)  # only leads still held
        self.assertEqual(found[self.bob.pk], {"median": None, "responded": 0, "held": 1})
        self.log_at(lead, self.admin, 2 * DAY)  # an administrator's work is not Bob's response
        self.assertIsNone(metrics.first_responses(Period())[self.bob.pk]["median"])
        self.log_at(lead, self.bob, DAY)
        self.assertEqual(metrics.first_responses(Period())[self.bob.pk]["median"], 48 * 3600)
        # Back to Ann: what she recorded in her first cycle doesn't answer the second
        self.give(lead, self.ann, HOUR)
        self.assertEqual(metrics.first_responses(Period())[self.ann.pk], {"median": None, "responded": 0, "held": 1})

    def test_period_is_the_day_of_assignment(self):
        old, new = self.make_leads(2)
        self.give(old, self.ann, 60 * DAY)
        self.give(new, self.ann, 2 * DAY)
        self.log_at(old, self.ann, DAY)
        self.assertEqual(metrics.first_responses(preset_period("30d"))[self.ann.pk], {"median": None, "responded": 0, "held": 1})


class NeglectedLeadTests(ProductivityCase):
    def counts(self, user):
        return metrics.neglected_leads(user)

    def test_stagnant_after_more_than_seven_days(self):
        quiet, fresh, worked, closed, free = self.make_leads(5)
        for lead, ago in ((quiet, 8 * DAY), (fresh, 7 * DAY - HOUR), (worked, 30 * DAY), (closed, 30 * DAY)):
            self.give(lead, self.ann, ago)
        Lead.objects.filter(pk=free.pk).update(created_at=self.now - 90 * DAY)  # nobody's lead is nobody's neglect
        self.log_at(worked, self.ann, 6 * DAY, happened=20 * DAY)
        self.log_at(closed, self.ann, 20 * DAY, new_status="LOST")
        self.assertEqual(set(Lead.objects.stagnant()), {quiet})
        self.assertEqual(set(Lead.objects.without_first_contact()), {quiet, fresh})
        self.assertEqual(self.counts(self.ann), {"no_contact": 2, "stagnant": 1})
        LeadActivity.objects.filter(lead=worked).update(recorded_at=self.now - 8 * DAY)
        self.assertEqual(set(Lead.objects.stagnant()), {quiet, worked})

    def test_the_cycle_starts_again_with_a_new_owner(self):
        lead, = self.make_leads(1)
        self.give(lead, self.ann, 40 * DAY)
        self.log_at(lead, self.ann, 39 * DAY)
        self.assertEqual(self.counts(self.ann)["stagnant"], 1)
        self.give(lead, self.bob, DAY)
        self.assertEqual((self.counts(self.ann), self.counts(self.bob)), ({"no_contact": 0, "stagnant": 0}, {"no_contact": 1, "stagnant": 0}))
        unassign_leads([lead.pk], actor=self.admin)
        self.assertEqual((Lead.objects.stagnant().count(), Lead.objects.without_first_contact().count()), (0, 0))

    @override_settings(STAGNANT_LEAD_DAYS=2)
    def test_the_threshold_is_a_setting(self):
        lead, = self.make_leads(1)
        self.give(lead, self.ann, 3 * DAY)
        self.assertEqual(self.counts(self.ann)["stagnant"], 1)
        self.assertContains(self.open(self.admin, "panel:productivity_person", self.ann.pk, view="leads"), "Nothing for over 2 days")


class FigureTests(ProductivityCase):
    def test_leads_are_not_counted_twice(self):
        a, b, c = self.make_leads(3)
        for lead in (a, b, c):
            self.give(lead, self.ann, 5 * DAY)
        for lead, outcome in ((a, "CONNECTED"), (a, "CALLBACK"), (a, "NO_ANSWER"), (b, "BUSY")):
            self.log(lead, self.ann, outcome=outcome)
        self.log(c, self.ann, activity_type="WHATSAPP", outcome="REPLIED")
        m = metrics.one_employee_metrics(self.ann, Period())
        self.assertEqual([m[k] for k in ("calls", "connections", "connected_leads", "contacted", "interactions")], [4, 2, 1, 3, 5])
        self.assertEqual(metrics.team_metrics(Period())["connected_leads"], 1)

    def test_lost_and_invalid_count_only_while_they_stay_so(self):
        leads = self.make_leads(4)
        for lead, status in zip(leads, ("LOST", "NOT_INTERESTED", "INVALID", "LOST")):
            self.give(lead, self.ann, DAY)
            self.log(lead, self.ann, new_status=status)
        self.log(leads[3], self.ann, new_status="INTERESTED")  # won back
        m = metrics.one_employee_metrics(self.ann, Period())
        self.assertEqual((m["lost"], m["invalid"]), (2, 1))

    def test_states_of_follow_ups_add_up(self):
        lead, = self.make_leads(1)
        self.give(lead, self.ann, 20 * DAY)
        for status, due, closed in (
            ("COMPLETED", 9, 9), ("COMPLETED", 8, 5), ("RESCHEDULED", 7, 8), ("RESCHEDULED", 7, 6), ("TRANSFERRED", 6, 6), ("CANCELLED", 5, 5), ("PENDING", 4, None),
        ):
            FollowUp.objects.create(lead=lead, employee=self.ann, due_at=self.now - due * DAY, created_by=self.ann, status=status, closed_at=closed and self.now - closed * DAY)
        h = metrics.follow_up_history(Period(), self.ann)
        self.assertEqual({k: h[k] for k in ("on_time", "late", "missed", "not_due", "rescheduled", "rescheduled_late", "transferred", "cancelled", "total")},
                         {"on_time": 1, "late": 1, "missed": 1, "not_due": 0, "rescheduled": 2, "rescheduled_late": 1, "transferred": 1, "cancelled": 1, "total": 7})
        self.assertEqual(h["rate"], 66.7)
        self.assertEqual(h["rate"], metrics.follow_up_completion(Period(), self.ann)["rate"])  # the approved rate

    def test_conversion_by_source_adds_up_to_the_conversion_rate(self):
        leads = self.make_leads(6)
        for lead, source, owner, won in zip(leads, ("Web", "Web", "", "Web", "Fair", "Web"), (self.ann, self.ann, self.ann, self.bob, self.bob, self.bob), (1, 0, 0, 1, 0, 1)):
            Lead.objects.filter(pk=lead.pk).update(source=source)
            self.give(lead, owner, DAY)
            if won:
                self.log(lead, owner, new_status="CONVERTED")
        mine, team = metrics.conversion_by_source(Period(), self.ann), metrics.conversion_by_source(Period())
        self.assertEqual({k: (v["assigned"], v["cohort_converted"], v["conversion_rate"]) for k, v in mine.items()}, {"Web": (2, 1, 50.0), "": (1, 0, 0.0)})
        self.assertEqual((team["Web"]["assigned"], team["Web"]["conversion_rate"]), (4, 75.0))
        m = metrics.one_employee_metrics(self.ann, Period())
        self.assertEqual((sum(v["assigned"] for v in mine.values()), sum(v["cohort_converted"] for v in mine.values())), (m["assigned"], m["cohort_converted"]))

    def test_interval_needs_enough_of_them_and_ignores_nights(self):
        lead, = self.make_leads(1)
        self.give(lead, self.ann, 20 * DAY)
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0) - 3 * DAY

        def add(when):
            activity = self.log(lead, self.ann)
            LeadActivity.objects.filter(pk=activity.pk).update(interaction_at=when)

        for minutes in (0, 10, 20, 50, 60):
            add(noon + timedelta(minutes=minutes))
        self.assertEqual(metrics.interaction_interval(Period(), self.ann), {"median": None, "count": 4})
        add(noon + DAY)
        add(noon + DAY + timedelta(minutes=4))
        self.assertEqual(metrics.interaction_interval(Period(), self.ann), {"median": 600, "count": 5})

    def test_period_before(self):
        for start, end, expected in (
            (date(2026, 11, 28), date(2026, 12, 4), (date(2026, 11, 21), date(2026, 11, 27))), (date(2026, 3, 1), date(2026, 3, 31), (date(2026, 2, 1), date(2026, 2, 28))),
            (date(2026, 12, 4), date(2026, 12, 4), (date(2026, 12, 3), date(2026, 12, 3))), (date(2026, 12, 1), date(2026, 12, 4), (date(2026, 11, 27), date(2026, 11, 30))),
            (date(2026, 2, 1), date(2026, 2, 28), (date(2026, 1, 1), date(2026, 1, 31))),
        ):
            before = Period(start, end).previous()
            self.assertEqual((before.start, before.end), expected)
        self.assertIsNone(Period().previous())

    def test_length_of_time(self):
        for seconds, text in ((None, "–"), (0, "0 min"), (59 * 60, "59 min"), (59.6 * 60, "1 h"), (5400, "1.5 h"), (1234 * 3600, "1,234 h")):
            self.assertEqual(clock(seconds), text)


class TeamPageTests(ProductivityCase):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = self.make_leads(3)
        self.give(self.a, self.ann, 3 * DAY)
        self.give(self.b, self.ann, 3 * DAY)
        self.give(self.c, self.bob, 3 * DAY)
        self.log_at(self.a, self.ann, 3 * DAY - 5 * HOUR, new_status="CONVERTED")
        for _ in range(3):
            self.log_at(self.c, self.bob, 3 * DAY - HOUR, outcome="NO_ANSWER")

    def names(self, **query):
        return [row["employee"].full_name for row in self.open(self.admin, "panel:productivity", **query).context["page"]]

    def test_rows_and_totals(self):
        response = self.open(self.admin, "panel:productivity")
        rows = {row["employee"]: row for row in response.context["page"]}
        self.assertEqual([rows[self.ann][k] for k in ("assigned", "active_leads", "calls", "connected_leads", "converted", "conversion_rate", "response")], [2, 1, 1, 1, 1, 50.0, 5 * 3600])
        self.assertEqual([rows[self.bob][k] for k in ("assigned", "calls", "connected_leads", "conversion_rate", "follow_up_rate")], [1, 3, 0, 0.0, None])
        self.assertEqual((response.context["team"]["calls"], response.context["active"], response.context["first"]), (4, 2, {"median": 3 * 3600, "responded": 2, "held": 3}))

    def test_search_status_sorting_and_period(self):
        new = self.make_employee("Zed")
        new.is_active = False
        new.save()
        self.assertEqual(self.names(), ["Ann", "Bob", "Zed"])
        self.assertEqual(self.names(q="E-BO"), ["Bob"])
        self.assertEqual(self.names(q="zed"), ["Zed"])
        self.assertEqual(self.names(status="active"), ["Ann", "Bob"])
        self.assertEqual(self.names(status="inactive"), ["Zed"])
        self.assertEqual(self.names(sort="-calls"), ["Bob", "Ann", "Zed"])
        for sort in ("conversion_rate", "-conversion_rate"):
            self.assertEqual(self.names(sort=sort)[-1], "Zed")  # no leads: unknown, not the lowest
        for sort in ("password", "employee", "--calls"):
            self.assertEqual(self.names(sort=sort), ["Ann", "Bob", "Zed"])
        self.assertEqual(self.open(self.admin, "panel:productivity", period="today").context["team"]["calls"], 0)
        # The team figures don't follow the search
        self.assertEqual(self.open(self.admin, "panel:productivity", q="ann").context["team"]["calls"], 4)

    def test_number_of_queries_does_not_grow_with_the_team(self):
        self.client.force_login(self.admin)
        url = reverse("panel:productivity")
        with CaptureQueriesContext(connection) as few:
            self.client.get(url)
        for number in range(20):
            lead, = self.make_leads(1)
            assign_leads([lead.pk], self.make_employee(f"New{number}"), actor=self.admin)
        with self.assertNumQueries(len(few)):
            self.client.get(url)

    def test_only_the_results_are_sent_to_htmx(self):
        self.client.force_login(self.admin)
        text = self.client.get(reverse("panel:productivity"), headers={"HX-Request": "true", "HX-Target": "results"}).content.decode()
        self.assertNotIn("<html", text)
        self.assertIn("Whole team", text)

    def test_empty_company(self):
        LeadActivity.objects.all().delete()
        LeadAssignment.objects.all().delete()
        Lead.objects.all().delete()
        text = self.open(self.admin, "panel:productivity").content.decode()
        self.assertNotIn("None", text)
        self.assertNotIn("0%", text)
        for view in ("activity", "leads", "followups", "sales", "trends"):
            text = self.open(self.admin, "panel:productivity_person", self.ann.pk, view=view).content.decode()
            self.assertNotIn("None", text.split('<script type="application/json">')[0].split('id="main"')[1], view)


class ProfileTests(ProductivityCase):
    def setUp(self):
        super().setUp()
        self.mine, self.other = self.make_leads(2)
        Lead.objects.filter(pk=self.mine.pk).update(customer_name="Ann-customer", source="Web")
        Lead.objects.filter(pk=self.other.pk).update(customer_name="Bob-customer", source="Secret-source")
        self.give(self.mine, self.ann, 10 * DAY)
        self.give(self.other, self.bob, 10 * DAY)
        self.log_at(self.mine, self.ann, 9 * DAY)
        self.log_at(self.other, self.bob, 9 * DAY)

    def test_lists_match_their_figures(self):
        for show, figure in (("responses", lambda c: c["first"]["held"]), ("waiting", lambda c: c["neglected"]["no_contact"]), ("stagnant", lambda c: c["neglected"]["stagnant"])):
            context = self.open(self.admin, "panel:productivity_person", self.ann.pk, view="leads", show=show).context
            count = context["page"].paginator.count
            self.assertEqual((count, {t["key"]: t["count"] for t in context["tabs"]}[show]), (figure(context), count), show)
        self.assertEqual(context["page"][0].response, 24 * 3600)

    def test_comparison_needs_records_of_the_whole_earlier_period(self):
        start = timezone.localdate(self.now - 10 * DAY)
        wide = self.open(self.admin, "panel:productivity_person", self.ann.pk, view="trends", period="7d")
        self.assertIsNone(wide.context["comparison"])
        self.assertContains(wide, "records begin on")
        LeadAssignment.objects.filter(lead=self.mine).update(assigned_at=timezone.make_aware(datetime.combine(start - 10 * DAY, datetime.min.time())))
        rows = {r["name"]: r for r in self.open(self.admin, "panel:productivity_person", self.ann.pk, view="trends", period="7d").context["comparison"]["rows"]}
        self.assertEqual((rows["Calls attempted"]["now"], rows["Calls attempted"]["before"], rows["Calls attempted"]["change"]), ("0", "1", "−1"))
        self.assertEqual((rows["Connection rate"]["now"], rows["Connection rate"]["before"], rows["Connection rate"]["change"]), ("–", "100%", "–"))

    def test_employees_reach_only_their_own(self):
        for name, args in (("panel:productivity", ()), ("panel:productivity_person", (self.ann.pk,)), ("panel:productivity_person", (self.bob.pk,))):
            self.assertEqual(self.open(self.ann, name, *args).status_code, 403)
            self.assertEqual(self.client.get(reverse(name, args=args), headers={"HX-Request": "true", "HX-Target": "results"}).status_code, 403)
        for view in ("activity", "leads", "followups", "sales", "trends", "team", "employees", "sources"):
            for show in ("responses", "waiting", "stagnant"):
                for headers in ({}, {"HX-Request": "true", "HX-Target": "results"}):
                    page = self.client.get(reverse("workspace:performance"), {"view": view, "show": show, "period": "all", "employee": self.bob.pk, "pk": self.bob.pk, "person": self.bob.pk, "own": ""}, headers=headers)
                    text = page.content.decode()
                    self.assertEqual((page.status_code, page.context["person"]), (200, self.ann))
                    for secret in ("Bob", "Secret-source", "Whole team", "/manage/"):
                        self.assertNotIn(secret, text, (view, show))

    def test_a_lead_given_away_keeps_its_count_but_not_its_customer(self):
        assign_leads([self.mine.pk], self.bob, actor=self.admin)
        page = self.open(self.ann, "workspace:performance", view="activity", period="all")
        self.assertEqual(page.context["m"]["calls"], 1)
        for view in ("activity", "leads", "followups", "sales", "trends"):
            self.assertNotContains(self.open(self.ann, "workspace:performance", view=view, period="all"), "Ann-customer")

    def test_administrators_are_not_employees(self):
        self.assertEqual(self.open(self.admin, "panel:productivity_person", self.owner.pk).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("panel:productivity")).status_code, 302)

    def test_former_addresses_still_work(self):
        for old, section in (("calls", "activity"), ("channels", "activity"), ("conversions", "sales"), ("statuses", "leads"), ("followups", "followups"), ("nonsense", "activity")):
            self.assertEqual(self.open(self.ann, "workspace:performance", view=old).context["section"], section)
