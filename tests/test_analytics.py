"""Advanced Analytics: figures against ones worked out by hand, links that open exactly what was counted, and who may see it."""
import csv
import io
from datetime import date, datetime, time, timedelta
from unittest import mock

from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp, LeadActivity
from leads.forms import NO_SOURCE
from leads.models import Lead, LeadStatus
from leads.services import assign_leads
from reports import analytics, charts, insights, metrics
from reports.catalog import REPORTS
from reports.exporters import FORMATS
from reports.periods import Period, preset_period

from .test_productivity import DAY, HOUR, ProductivityCase


class AnalyticsCase(ProductivityCase):
    """Ann holds four leads and Bob two; one lead has no owner. Received 40, 20, 10, 5, 5, 5 and 2 days ago.

    web1 (Website, Ann)   40 days  connected at 30, qualified at 20, converted at 3 days ago
    web2 (Website, Ann)   20 days  not interested at 4 days ago
    web3 (Website, Bob)   10 days  connected at 9 days ago, nothing since
    fair1 (Fair, Ann)      5 days  qualified at 2 days ago
    fair2 (Fair, Bob)      5 days  lost at 1 day ago
    none1 (no source, Ann) 5 days  never touched
    free (no source)       2 days  without an owner
    """

    def setUp(self):
        super().setUp()
        self.noon = timezone.make_aware(datetime.combine(timezone.localdate(), time(12)))
        plan = [("web1", "Website", self.ann, 40), ("web2", "Website", self.ann, 20), ("web3", "Website", self.bob, 10), ("fair1", "Fair", self.ann, 5),
                ("fair2", "Fair", self.bob, 5), ("none1", "", self.ann, 5), ("free", "", None, 2)]
        self.leads = {}
        for name, source, owner, days in plan:
            lead, = self.make_leads(1, source=source)
            Lead.objects.filter(pk=lead.pk).update(created_at=self.noon - days * DAY)
            if owner:
                self.give(lead, owner, self.now - (self.noon - days * DAY))
            self.leads[name] = lead
        for name, who, days, values in (
            ("web1", self.ann, 30, {"new_status": "CONNECTED"}), ("web1", self.ann, 20, {"new_status": "QUALIFIED"}), ("web1", self.ann, 3, {"new_status": "CONVERTED"}),
            ("web2", self.ann, 4, {"new_status": "NOT_INTERESTED"}), ("web3", self.bob, 9, {"new_status": "CONNECTED"}),
            ("fair1", self.ann, 2, {"new_status": "QUALIFIED"}), ("fair2", self.bob, 1, {"new_status": "LOST", "outcome": "NO_ANSWER"}),
        ):
            self.log_at(self.leads[name], who, self.now - (self.noon - days * DAY), **values)
        self.client.force_login(self.admin)

    def page(self, view, **query):
        response = self.client.get(reverse("panel:analytics"), {"view": view, **query})
        self.assertEqual(response.status_code, 200)
        return response.context

    def count(self, url):
        """How many records a link opens."""
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.context["total"] if "/reports/" in url else response.context["page"].paginator.count


class FigureTests(AnalyticsCase):
    def test_overview(self):
        page = self.page("overview", period="30d")
        m, now = page["m"], page["now"]
        self.assertEqual((page["pipeline"]["received"], m["calls"], m["connections"], m["qualified"], m["converted"]), (6, 6, 5, 2, 1))  # the call of 30 days ago is the day before
        self.assertEqual((m["assigned"], m["conversion_rate"]), (5, 0.0))  # web1 was assigned 40 days ago
        self.assertEqual((now["open"], now["unassigned"], now["no_contact"], now["stagnant"]), (4, 1, 1, 1))
        for name, expected in (("received", 6), ("open", 4), ("unassigned", 1), ("no_contact", 1), ("stagnant", 1), ("qualified", 2), ("converted", 1), ("calls", 6), ("pending", 0), ("overdue", 0)):
            self.assertEqual(self.count(page["links"][name]), expected, name)

    def test_shares_of_nothing_are_not_zero(self):
        for view in analytics.SECTIONS:
            self.page(view, period="custom", start="2020-01-01", end="2020-01-31")
        page = self.page("lost", period="custom", start="2020-01-01", end="2020-01-31")
        self.assertIsNone(page["won_share"])
        page = self.page("overview", period="custom", start="2020-01-01", end="2020-01-31")
        self.assertEqual((page["m"]["conversion_rate"], page["completion"]["rate"]), (None, None))

    def test_pipeline(self):
        page = self.page("pipeline", period="7d")
        self.assertEqual({k: page["now"][k] for k in ("open", "no_contact", "in_follow_up", "interested", "qualified", "stagnant")},
                         {"open": 4, "no_contact": 1, "in_follow_up": 0, "interested": 0, "qualified": 1, "stagnant": 1})
        self.assertEqual((page["received"], page["results"]), (4, {"qualified": 1, "converted": 1, "lost": 2, "invalid": 0}))
        for name, expected in (("received", 4), ("converted", 1), ("became_qualified", 1), ("lost", 2), ("open", 4), ("in_follow_up", 0), ("qualified", 1), ("stagnant", 1)):
            self.assertEqual(self.count(page["links"][name]), expected, name)
        FollowUp.objects.create(lead=self.leads["web3"], employee=self.bob, due_at=self.now + DAY, created_by=self.bob)
        page = self.page("pipeline", employee=self.bob.pk)
        self.assertEqual((page["now"]["open"], page["now"]["in_follow_up"], self.count(page["links"]["in_follow_up"]), page["results"]["lost"], self.count(page["links"]["lost"])), (1, 1, 1, 1, 1))
        page = self.page("pipeline", source="Website", period="90d")
        self.assertEqual((page["now"]["open"], page["received"], page["results"]["lost"], self.count(page["links"]["lost"])), (1, 3, 1, 1))
        page = self.page("pipeline", source=NO_SOURCE)
        self.assertEqual((page["now"]["open"], self.count(page["links"]["open"])), (2, 2))

    def test_every_bar_opens_its_leads(self):
        for query in ({}, {"employee": self.ann.pk}, {"source": "Website"}, {"source": NO_SOURCE}, {"employee": self.ann.pk, "source": "Fair"}):
            page = self.page("pipeline", **query)
            drawn = [(one, frame) for card in [page["chart"], page["moves"], *page["cards"]] for one in card["charts"] for part in one["data"].values() for frame in part["frames"] if frame.get("links")]
            self.assertGreaterEqual(len(drawn), 3)
            for one, frame in drawn:
                for i, link in enumerate(frame["links"]):
                    self.assertEqual(self.count(link), sum(values[i] for values in frame["values"].values()), (query, one["key"], link))

    def test_age_counts_calendar_days_and_every_open_lead_once(self):
        self.assertEqual([n for _, _, n in metrics.lead_ages(Lead.objects.all())], [3, 1, 0, 0, 0])
        for days, group in ((7, 0), (8, 1), (30, 1), (31, 2), (60, 2), (61, 3), (90, 3), (91, 4), (400, 4)):
            midnight = timezone.make_aware(datetime.combine(timezone.localdate() - days * DAY, time(0, 0, 1)))
            Lead.objects.filter(pk=self.leads["free"].pk).update(created_at=midnight)
            found = [n for _, _, n in metrics.lead_ages(Lead.objects.filter(pk=self.leads["free"].pk))]
            self.assertEqual(found, [int(i == group) for i in range(5)], days)

    def test_time_in_each_status(self):
        rows = {row["status"]: row for row in metrics.stage_times(Period())}
        # New: 10 (web1), 16 (web2), 1 (web3), 3 (fair1) and 4 days (fair2). Connected: 10 days. Qualified: 17 days.
        self.assertEqual({k: (r["count"], r["median"]) for k, r in rows.items()}, {"NEW": (5, 4 * 86400.0), "CONNECTED": (1, None), "QUALIFIED": (1, None)})
        with mock.patch.object(metrics, "MIN_STAYS", 1):
            rows = {row["status"]: row["median"] for row in metrics.stage_times(Period())}
            self.assertEqual((rows["CONNECTED"], rows["QUALIFIED"]), (10 * 86400.0, 17 * 86400.0))
            week = {row["status"]: (row["count"], row["median"]) for row in metrics.stage_times(preset_period("7d"))}
            self.assertEqual(week, {"NEW": (3, 4 * 86400.0), "QUALIFIED": (1, 17 * 86400.0)})  # by the day a lead left
            self.assertEqual([r["count"] for r in metrics.stage_times(Period(), self.bob)], [2])
            self.assertEqual([r["count"] for r in metrics.stage_times(Period(), source="Fair")], [2])

    def test_sources(self):
        rows = {row["source"]: row for row in metrics.source_quality(Period())}
        self.assertEqual({k: (r["received"], r["qualified"], r["converted"], r["conversion_rate"], r["lost"], r["invalid"]) for k, r in rows.items()},
                         {"Website": (3, 1, 1, 33.3, 1, 0), "Fair": (2, 1, 0, 0.0, 1, 0), "": (2, 0, 0, 0.0, 0, 0)})
        self.assertEqual((rows["Website"]["responded"], rows["Website"]["response"]), (3, 10 * 86400.0))  # 10, 16 and 1 days
        self.assertEqual((rows[""]["responded"], rows[""]["response"]), (0, None))
        page = self.page("sources", period="all")
        self.assertEqual((page["total"]["received"], page["named"], [r["source"] for r in page["rows"]]), (7, 5, ["Fair", "Website", ""]))
        for period in ({"period": "all"}, {"period": "7d"}, {"period": "custom", "start": (timezone.localdate() - 12 * DAY).isoformat()}):
            for row in self.page("sources", **period)["rows"]:
                self.assertEqual(self.count(row["url"]), row["received"], (period, row["source"]))

    def test_quality_is_drawn_only_for_sources_with_enough_leads(self):
        page = self.page("sources", period="all")
        self.assertTrue(page["chart"]["charts"][1]["empty"])
        self.assertEqual(page["left_out"], 2)
        Lead.objects.filter(pk__in=[lead.pk for lead in self.make_leads(9)]).update(source="Website")
        page = self.page("sources", period="all")
        self.assertEqual(page["chart"]["charts"][1]["data"]["main"]["frames"][0]["labels"], ["Website"])

    def test_without_any_source_the_gap_is_stated(self):
        Lead.objects.update(source="")
        response = self.client.get(reverse("panel:analytics"), {"view": "sources", "period": "all"})
        self.assertContains(response, "No source is recorded for the 7 leads")
        self.assertEqual(Lead.objects.exclude(source="").count(), 0)  # looking changes nothing

    def test_employee_and_source_conversion_are_two_figures(self):
        ann = metrics.one_employee_metrics(self.ann, Period())
        self.assertEqual((ann["assigned"], ann["conversion_rate"]), (4, 25.0))
        assign_leads([self.leads["web2"].pk], self.bob, actor=self.admin)  # the same lead now counts for both employees
        self.assertEqual(metrics.one_employee_metrics(self.bob, Period())["assigned"], 3)
        self.assertEqual({row["source"]: row["received"] for row in metrics.source_quality(Period())}["Website"], 3)  # but once for its source

    def test_follow_ups(self):
        made = ((self.ann, 10, 10), (self.ann, 8, 6), (self.ann, 2, None), (self.ann, -3, None), (self.bob, 5, 5))
        for (who, due, closed), name in zip(made, self.leads):
            FollowUp.objects.create(lead=self.leads[name], employee=who, due_at=self.noon - due * DAY, created_by=who,
                                    **({} if closed is None else {"status": "COMPLETED", "closed_at": self.noon - closed * DAY, "closed_by": who}))
        page = self.page("followups", period="30d")
        history, rows = page["history"], {row["person"]: row for row in page["rows"]}
        self.assertEqual((history["total"], history["done"], history["on_time"], history["late"], history["missed"], history["rate"]), (4, 3, 2, 1, 1, 75.0))
        self.assertEqual(page["open_now"], {"pending": 2, "overdue": 1})  # overdue is part of pending
        self.assertEqual({k: rows[self.ann][k] for k in ("scheduled", "on_time", "late", "missed", "rate", "pending", "overdue")},
                         {"scheduled": 3, "on_time": 1, "late": 1, "missed": 1, "rate": 66.7, "pending": 2, "overdue": 1})
        self.assertEqual((rows[self.bob]["rate"], rows[self.bob]["pending"]), (100.0, 0))
        for row in page["rows"]:
            self.assertEqual([self.count(row[f"{k}_url"]) for k in ("scheduled", "pending", "overdue")], [row[k] for k in ("scheduled", "pending", "overdue")])
        self.assertEqual([self.count(page["links"][k]) for k in ("scheduled", "completed", "pending", "overdue")], [4, 3, 2, 1])
        page = self.page("followups", period="30d", employee=self.bob.pk)
        self.assertEqual((len(page["rows"]), page["history"]["total"], page["open_now"]["pending"], self.count(page["links"]["pending"]), self.count(page["links"]["scheduled"])), (1, 1, 0, 0, 1))

    def test_lost_leads(self):
        page = self.page("lost", period="30d")
        self.assertEqual((page["results"]["lost"], page["lost_only"], page["not_interested"], page["won_share"], page["closed"]), (2, 1, 1, 33.3, 3))
        for name, expected in (("lost", 2), ("lost_only", 1), ("not_interested", 1), ("invalid", 0), ("converted", 1)):
            self.assertEqual(self.count(page["links"][name]), expected, name)
        made = {one["key"]: one["data"]["main"]["frames"][0] for one in page["chart"]["charts"]}
        self.assertEqual((made["owner"]["labels"], made["owner"]["values"]["n"]), (["Ann", "Bob"], [1, 1]))
        self.assertEqual((made["source"]["labels"], made["source"]["values"]["n"]), (["Fair", "Website"], [1, 1]))
        self.assertEqual((made["before"]["labels"], made["before"]["values"]["n"]), (["New"], [2]))
        for key in ("owner", "source"):
            self.assertEqual([self.count(link) for link in made[key]["links"]], made[key]["values"]["n"])
        self.assertContains(self.client.get(reverse("panel:analytics"), {"view": "lost"}), "Reasons for losing a lead are not recorded")

    def test_a_lost_lead_stays_with_the_owner_who_lost_it(self):
        assign_leads([self.leads["fair2"].pk], self.ann, actor=self.admin)
        page = self.page("lost", employee=self.bob.pk)
        self.assertEqual((page["results"]["lost"], self.count(page["links"]["lost"])), (1, 1))
        self.log(self.leads["fair2"], self.ann, new_status="INTERESTED")  # not lost after all
        self.assertEqual((self.page("lost")["results"]["lost"], self.count(page["links"]["lost"])), (1, 0))

    def test_employees(self):
        page = self.page("employees", period="all")
        rows = {row["employee"]: row for row in page["rows"]}
        self.assertEqual((rows[self.ann]["response"], rows[self.ann]["first"]["responded"], rows[self.ann]["first"]["held"]), (10 * 86400.0, 3, 4))  # 10, 16 and 3 days
        self.assertEqual(rows[self.bob]["response"], 2.5 * 86400)
        mix = {row["person"]: (row["total"], row["parts"]) for row in page["mix"]["rows"]}
        self.assertEqual(page["mix"]["columns"], ["Website", "Fair", "Not recorded"])
        self.assertEqual(mix[self.ann], (4, [(2, 50.0), (1, 25.0), (1, 25.0)]))
        self.assertEqual(mix[self.bob], (2, [(1, 50.0), (1, 50.0), (0, 0.0)]))
        self.assertEqual(page["chart"]["chosen"], "converted")  # calls alone rank nobody
        self.assertEqual([r["employee"] for r in self.page("employees", period="all", sort="response")["rows"]], [self.bob, self.ann])
        page = self.page("employees", period="all", people=[self.bob.pk])
        self.assertEqual(([r["employee"] for r in page["rows"]], page["compared"]), ([self.bob], "Bob"))
        for bad in ("x", "-1", "9" * 40, str(self.admin.pk)):
            self.page("employees", people=[bad])

    def test_trends(self):
        page = self.page("trends", period="90d")
        made = {one["key"]: one for one in page["chart"]["charts"]}
        self.assertEqual(list(made), ["received", "calls", "conversions", "followups", "team"])
        for frame in made["received"]["data"]["main"]["frames"]:
            self.assertEqual(sum(v or 0 for v in frame["values"]["received"]), 7, frame["key"])
        day = next(frame for frame in made["received"]["data"]["main"]["frames"] if frame["key"] == "day")
        self.assertEqual(day["values"]["received"].count(None), 49)  # 90 days, records began 40 days ago: unknown, not zero
        self.assertEqual(day["table"]["columns"][0]["values"][-1], None)
        page = self.page("trends", period="90d", employee=self.bob.pk)
        self.assertEqual((page["chart"]["charts"][0]["title"], sum(v or 0 for v in page["chart"]["charts"][0]["data"]["main"]["frames"][0]["values"]["assigned"])), ("Leads assigned", 2))

    def test_the_period_before_is_compared_only_when_it_is_recorded(self):
        self.assertIsNone(self.page("trends", period="30d")["comparison"])  # 60 days ago nothing was recorded
        rows = {row["name"]: (row["now"], row["before"]) for row in self.page("trends", period="7d")["comparison"]["rows"]}
        self.assertEqual((rows["Leads assigned"], rows["Calls attempted"], rows["Converted leads"]), (("3", "1"), ("4", "1"), ("1", "0")))

    def test_quarters(self):
        self.assertEqual([metrics.bucket_start(date(2026, month, 15), "quarter") for month in (1, 3, 4, 12)], [date(2026, 1, 1), date(2026, 1, 1), date(2026, 4, 1), date(2026, 10, 1)])
        self.assertEqual([metrics.next_bucket(date(2026, month, 1), "quarter") for month in (1, 4, 7, 10)], [date(2026, 4, 1), date(2026, 7, 1), date(2026, 10, 1), date(2027, 1, 1)])
        start = date(timezone.localdate().year - 1, 1, 1)
        Lead.objects.filter(pk=self.leads["free"].pk).update(created_at=timezone.make_aware(datetime.combine(start, time(12))))
        rows = metrics.trend(Period(start, timezone.localdate()), "quarter")
        self.assertEqual((rows[0]["received"], sum(row["received"] for row in rows), len(rows)), (1, 7, 4 + (timezone.localdate().month + 2) // 3))

    def test_asking_for_a_part_of_the_trend_gives_the_same_figures(self):
        for who in (None, self.ann):
            for period in (preset_period("30d"), preset_period("all")):
                full = {row["start"]: row for row in metrics.trend(period, "day", who)}
                for names in (["calls", "qualified"], ["lost", "invalid"], ["assigned"]):
                    part = metrics.trend(period, "day", who, only=names)
                    self.assertTrue(any(row[name] for row in part for name in names) or names == ["assigned"])
                    for row in part:
                        for name in names:
                            self.assertEqual(row[name], full.get(row["start"], {}).get(name, 0), (who, name, row["start"]))
                    self.assertEqual(sum(r[n] for r in part for n in names), sum(r[n] for r in full.values() for n in names))

    def test_the_groups_add_up_to_the_totals_in_every_period(self):
        for name in ("today", "7d", "30d", "month", "last_month", "90d", "all"):
            period = preset_period(name)
            results = metrics.results(period)
            team = metrics.team_metrics(period)
            self.assertEqual({k: team[k] for k in results}, results)
            rows = metrics.trend(period, "day")
            for key in ("qualified", "converted", "lost"):
                self.assertEqual(sum(row[key] for row in rows), results[key], (name, key))
            lost = metrics.losses(period)
            self.assertEqual({sum(parts.values()) for parts in lost.values()}, {results["lost"]})


class InsightTests(AnalyticsCase):
    def titles(self, period="30d"):
        return [found["title"] for found in insights.build(preset_period(period), "period=30d")["found"]]

    def test_a_difference_must_be_large_and_well_founded(self):
        for numbers, expected in (((18, 20, 8, 20), True), ((9, 10, 5, 10), False), ((55, 100, 50, 100), False), ((590, 1000, 500, 1000), False), ((610, 1000, 500, 1000), True), ((0, 20, 0, 20), False),
                                  ((20, 20, 20, 20), False), ((1, 1, 0, 0), False)):
            self.assertEqual(insights.clearly_different(*numbers), expected, numbers)

    def test_a_few_records_lead_to_no_comparison(self):
        self.assertEqual(self.titles(), ["1 open lead has had no recorded interaction for more than 7 days"])  # a count, not a comparison
        self.assertIsNone(insights.build(preset_period("30d"), "")["before"])

    def test_overdue_share_beside_the_rest_of_the_team(self):
        def follow_ups(who, late, early):
            for lead, due in zip(self.make_leads(late + early), [-DAY] * late + [DAY] * early):
                FollowUp.objects.create(lead=lead, employee=who, due_at=self.now + due, created_by=who)

        follow_ups(self.ann, 8, 4)
        follow_ups(self.bob, 8, 32)  # as many overdue ones, of a much larger workload
        found = [one for one in insights.build(preset_period("30d"), "")["found"] if "overdue" in one["title"]]
        self.assertEqual([one["title"] for one in found], ["Ann has a larger share of overdue follow-ups than the rest of the team"])
        self.assertIn("66.7% (8 of 12)", found[0]["data"])
        self.assertIn("20% (8 of 40)", found[0]["data"])
        self.assertEqual(self.count(found[0]["link"]), 8)

    def test_productive_source_is_not_the_largest(self):
        Lead.objects.filter(pk__in=[lead.pk for lead in self.make_leads(80)]).update(source="Website")
        good = self.make_leads(20)
        Lead.objects.filter(pk__in=[lead.pk for lead in good]).update(source="Referral")
        self.assertFalse(any("Referral" in title for title in self.titles()))
        Lead.objects.filter(pk__in=[lead.pk for lead in good[:8]]).update(status=LeadStatus.CONVERTED)
        found = next(one for one in insights.build(preset_period("30d"), "period=30d")["found"] if "Referral" in one["title"])
        self.assertIn("40% (8 of 20)", found["data"])
        self.assertIn("The largest source is Website", found["data"])
        self.assertEqual(self.client.get(found["link"]).context["section"], "sources")

    def test_follow_up_completion_and_results_against_the_period_before(self):
        Lead.objects.filter(pk=self.leads["web1"].pk).update(created_at=self.noon - 100 * DAY)
        for done, start in ((6, 3), (18, 33)):  # 6 of 20 in this period, 18 of 20 before
            for i, lead in enumerate(self.make_leads(20)):
                closed = {"status": "COMPLETED", "closed_at": self.noon - start * DAY, "closed_by": self.ann} if i < done else {}
                FollowUp.objects.create(lead=lead, employee=self.ann, due_at=self.noon - start * DAY, created_by=self.ann, **closed)
        for won, days in ((4, 2), (16, 40)):
            for i, lead in enumerate(self.make_leads(20)):
                activity = self.log(lead, self.admin, new_status="CONVERTED" if i < won else "LOST")
                LeadActivity.objects.filter(pk=activity.pk).update(interaction_at=self.noon - days * DAY)
        found = {one["title"]: one for one in insights.build(preset_period("30d"), "period=30d")["found"]}
        lower = found["Follow-up completion is lower than in the period before"]
        self.assertIn("30% (6 of 20) of the due follow-ups were completed, after 90% (18 of 20)", lower["data"])
        self.assertEqual((lower["good"], self.count(lower["link"])), (False, 20))
        smaller = found["A smaller share of the closed leads was converted than in the period before"]
        self.assertIn("21.7% (5 of 23)", smaller["data"])  # with web1, web2 and fair2
        self.assertIn("80% (16 of 20)", smaller["data"])
        self.assertEqual(self.client.get(smaller["link"]).context["chart"]["chosen"], "conversions")


class AddressTests(AnalyticsCase):
    def test_one_page_and_the_old_address_leads_to_it(self):
        for view, section, chart in (("", "overview", None), ("team", "overview", None), ("channels", "overview", None), ("calls", "trends", "calls"), ("conversions", "trends", "conversions"),
                                     ("trends", "trends", "calls"), ("statuses", "pipeline", None), ("sources", "sources", None), ("followups", "followups", None), ("employees", "employees", None), ("x", "overview", None)):
            response = self.client.get(reverse("panel:performance"), {"view": view, "period": "90d"}, follow=True)
            self.assertEqual((response.request["PATH_INFO"], response.context["section"], str(response.context["period"])), (reverse("panel:analytics"), section, str(preset_period("90d"))), view)
            if chart:
                self.assertEqual(response.context["chart"]["chosen"], chart)
        menu = self.client.get(reverse("panel:dashboard")).content.decode()
        self.assertIn("Advanced Analytics", menu)
        self.assertNotIn("Performance analytics", menu)

    def test_filters_are_shown_and_can_be_removed(self):
        page = self.page("lost", period="90d", employee=self.ann.pk, source="Website")
        self.assertEqual([(chip["label"], chip["value"]) for chip in page["chips"]], [("Period", str(preset_period("90d"))), ("Employee", "Ann"), ("Source", "Website")])
        self.assertNotIn("employee", page["chips"][1]["query"])
        self.assertIn("view=lost", page["chips"][1]["query"])
        self.assertEqual(self.page("lost")["chips"], [])
        leads = self.client.get(page["links"]["lost"]).context
        self.assertIn("Moved to", [chip["label"] for chip in leads["chips"]])
        chip = next(chip for chip in leads["chips"] if chip["label"] == "Moved to")
        self.assertIn("credited to Ann", chip["value"])
        self.assertFalse(any(name in chip["query"] for name in ("became", "since", "until", "credited")))

    def test_strange_values_are_ignored(self):
        for view in analytics.SECTIONS:
            for query in ({"employee": "x"}, {"employee": self.admin.pk}, {"employee": "9" * 40}, {"source": "nowhere"}, {"source": "\x00"}, {"group": "century"}, {"chart": "<b>"}, {"compare": "password"}, {"period": "custom", "start": "x"},
                          {"period": "custom", "start": "2026-02-01", "end": "2026-01-01"}, {"sort": "password"}):
                self.assertIsNone(self.page(view, **query)["person"], (view, query))
        for query in ({"became": "x"}, {"became": "LOST", "since": "x"}, {"credited": "x"}, {"attention": "x"}, {"became": "LOST", "credited": self.admin.pk}):
            self.assertEqual(self.client.get(reverse("panel:leads"), query).status_code, 200)
            self.assertEqual(self.client.get(reverse("panel:lead_export"), {**query, "format": "csv"}).status_code, 302)  # a bad filter exports nothing

    def test_a_source_may_contain_any_text(self):
        Lead.objects.filter(source="Fair").update(source="Fair & Co <b> 50% #1+?")
        for view in ("pipeline", "lost"):
            page = self.page(view, source="Fair & Co <b> 50% #1+?")
            self.assertEqual(self.count(page["links"]["lost"]), 1)
        self.assertEqual([self.count(row["url"]) for row in self.page("sources", period="all")["rows"]], [2, 3, 2])
        chart = self.page("pipeline", source="Fair & Co <b> 50% #1+?")["chart"]["charts"][0]["data"]["main"]["frames"][0]
        self.assertEqual([self.count(link) for link in chart["links"]], chart["values"]["n"])
        self.assertNotIn("<b> 50%", self.client.get(reverse("panel:analytics"), {"view": "sources", "period": "all"}).content.decode())


class AccessTests(AnalyticsCase):
    def test_only_administrators(self):
        addresses = [reverse("panel:analytics"), reverse("panel:performance"), reverse("panel:leads")]
        addresses += [reverse(name, args=[key]) for key in ("source-quality", "pipeline-times", "pipeline-stagnant", "leads-lost-period", "employee-sources", "performance-quarter") for name in ("panel:report", "panel:report_download")]
        for user, code in ((self.ann, 403), (self.owner, 200), (self.admin, 200)):
            self.client.force_login(user)
            for address in addresses:
                response = self.client.get(address, {"format": "csv", "view": "employees"}, follow=user != self.ann)
                self.assertEqual(response.status_code, code, (user, address))
        self.client.logout()
        for address in addresses:
            self.assertIn("/login/", self.client.get(address).url)

    def test_employees_get_no_further_with_the_new_lead_filters(self):
        self.client.force_login(self.ann)
        for query in ({}, {"became": "LOST"}, {"became": "LOST", "credited": self.bob.pk}, {"attention": "stagnant"}, {"employee": self.bob.pk}, {"source": "Fair"}):
            response = self.client.get(reverse("workspace:leads"), query)
            self.assertEqual(response.context["page"].paginator.count, 4, query)
            self.assertNotContains(response, self.leads["fair2"].phone)

    def test_their_own_page_still_shows_only_them(self):
        self.client.force_login(self.bob)
        for view in (*analytics.SECTIONS, *analytics.OLD_SECTIONS):
            response = self.client.get(reverse("workspace:performance"), {"view": view, "employee": self.ann.pk, "people": self.ann.pk, "period": "all"})
            self.assertNotIn("Ann", response.content.decode())


class DownloadTests(AnalyticsCase):
    def rows(self, key, **query):
        response = self.client.get(reverse("panel:report_download", args=[key]), {"format": "csv", "period": "all", **query})
        return list(csv.DictReader(io.StringIO(response.getvalue().decode("utf-8-sig"))))

    def test_every_offered_download_opens_in_every_format(self):
        offered = set()
        for view in analytics.SECTIONS:
            for query in ({}, {"employee": self.ann.pk, "source": "Website", "period": "90d"}):
                for item in self.page(view, **query)["downloads"]:
                    self.assertEqual(self.client.get(item["url"]).status_code, 200)
                    offered.add(item["url"])
        self.assertGreater(len(offered), 20)
        for url in offered:
            for file_format in FORMATS:
                path, _, query = url.partition("?")
                response = self.client.get(f"{path}download/?{query}&format={file_format}")
                self.assertEqual(response.status_code, 200, (url, file_format))
                body = response.getvalue()
                self.assertTrue(body.startswith({"xlsx": b"PK", "pdf": b"%PDF", "csv": b"\xef\xbb\xbf"}[file_format]), (url, file_format))

    def test_downloads_say_the_same_as_the_page(self):
        page = {row["source"] or "(none)": row for row in self.page("sources", period="all")["rows"]}
        rows = self.rows("source-quality")
        self.assertEqual([(r["Source"], int(r["Leads received"]), int(r["Converted"]), float(r["Conversion rate %"])) for r in rows],
                         [(name, r["received"], r["converted"], r["conversion_rate"]) for name, r in page.items()])
        self.assertEqual(rows[-1]["Median first response (minutes)"], "")
        self.assertEqual([(r["Status"], r["Leads that left it"], r["Median hours in it"]) for r in self.rows("pipeline-times")], [("New", "5", "96.0"), ("Connected", "1", ""), ("Qualified", "1", "")])
        self.assertEqual([r["Lead ID"] for r in self.rows("pipeline-stagnant")], [self.leads["web3"].code])
        self.assertEqual([(r["Lead ID"], r["Status before"], r["Status now"], r["Credited to"]) for r in self.rows("leads-lost-period")],
                         [(self.leads["fair2"].code, "New", "Lost", "Bob"), (self.leads["web2"].code, "New", "Not Interested", "Ann")])
        self.assertEqual(len(self.rows("leads-lost-period", employee=self.bob.pk)), 1)
        self.assertEqual(len(self.rows("leads", source=NO_SOURCE)), 2)
        self.assertEqual([(r["Employee"], r["Source"], r["Leads assigned"]) for r in self.rows("employee-sources", employee=self.bob.pk)], [("Bob", "Fair", "1"), ("Bob", "Website", "1")])
        self.assertEqual(sum(int(r["Leads received"]) for r in self.rows("performance-quarter")), 7)
        self.assertNotIn("Leads received", self.rows("performance-month", employee=self.ann.pk)[0])

    def test_a_lead_lost_twice_is_listed_once(self):
        self.log(self.leads["fair2"], self.bob, new_status="INTERESTED")
        self.log(self.leads["fair2"], self.bob, new_status="NOT_INTERESTED")
        self.assertEqual((len(self.rows("leads-lost-period")), self.page("lost")["results"]["lost"]), (2, 2))

    def test_follow_ups_by_employee_takes_one_query_for_all(self):
        definition = REPORTS["followups-by-employee"]
        from reports.catalog import Filters
        with CaptureQueriesContext(connection) as few:
            definition.prepare(Filters())
        for number in range(6):
            self.make_employee(f"Extra{number}")
        with CaptureQueriesContext(connection) as many:
            self.assertEqual(len(definition.prepare(Filters()).source), 8)
        self.assertEqual(len(few), len(many))


class QueryCountTests(AnalyticsCase):
    def test_more_employees_and_sources_need_no_more_queries(self):
        def queries(view):
            with CaptureQueriesContext(connection) as found:
                self.page(view, period="90d")
            return len(found)

        before = {view: queries(view) for view in analytics.SECTIONS}
        for number in range(8):
            person = self.make_employee(f"Extra{number}")
            lead, = self.make_leads(1, source=f"Source {number}")
            self.give(lead, person, 3 * DAY)
            self.log_at(lead, person, 2 * DAY, new_status="LOST")
        for view, count in before.items():
            self.assertLessEqual(queries(view), count + 1, view)


class ChartTextTests(SimpleTestCase):
    def test_every_colour_exists(self):
        from pathlib import Path
        css = Path("static/css/app.css").read_text(encoding="utf-8")
        for _, _, color in [*charts.CALLS, *charts.RESULTS, *charts.LOSSES, *charts.OUTCOMES]:
            self.assertIn(f"--{color}:", css)
