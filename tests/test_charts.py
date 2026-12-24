"""Every view of a chart shows the figures of reports/metrics.py, and nothing is invented for times without records."""
from datetime import date, datetime, time, timedelta

from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp
from leads.models import LeadAssignment
from leads.services import assign_leads
from reports import charts, metrics
from reports.periods import Period, preset_period

from .base import AppTestCase


class ChartTests(AppTestCase):
    def setUp(self):
        self.a, self.b, self.c, self.free = self.make_leads(4)
        assign_leads([self.a.pk, self.b.pk], self.ann, actor=self.admin)
        assign_leads([self.c.pk], self.bob, actor=self.admin)
        LeadAssignment.objects.update(assigned_at=timezone.now() - timedelta(days=80))
        self.noon = timezone.make_aware(datetime.combine(timezone.localdate(), time(12)))
        for days, lead, user, values in (
            (70, self.a, self.ann, {}), (40, self.a, self.ann, {"outcome": "NO_ANSWER"}), (20, self.b, self.ann, {"new_status": "QUALIFIED"}),
            (10, self.a, self.ann, {"new_status": "QUALIFIED"}), (3, self.a, self.ann, {"new_status": "CONVERTED"}), (3, self.c, self.bob, {"outcome": "BUSY"}),
        ):
            self.log(lead, user, interaction_at=self.noon - timedelta(days=days), **values)
        for lead, user, due, closed in ((self.a, self.ann, 12, 12), (self.b, self.ann, 9, 5), (self.b, self.ann, 4, None), (self.c, self.bob, 8, 8), (self.c, self.bob, -2, None)):
            when = self.noon - timedelta(days=due)
            FollowUp.objects.create(lead=lead, employee=user, due_at=when, created_by=user, **({} if closed is None else {
                "status": "COMPLETED", "closed_at": self.noon - timedelta(days=closed), "closed_by": user}))

    def open(self, user, name, **query):
        self.client.force_login(user)
        response = self.client.get(reverse(name), query)
        self.assertEqual(response.status_code, 200)
        return response.context

    def test_every_grouping_adds_up_to_the_figures_of_the_period(self):
        for period in (preset_period("90d"), preset_period("30d"), Period()):
            for person in (None, self.ann, self.bob):
                totals = metrics.one_employee_metrics(person, period) if person else metrics.team_metrics(period)
                made = charts.activity_charts(period, totals, person)
                for section, keys in (("calls", ("calls", "connections")), ("conversions", ("qualified", "converted"))):
                    data = made[section]["data"]["main"]
                    for frame in data["frames"]:
                        for key in keys:
                            self.assertEqual(sum(v or 0 for v in frame["values"][key]), totals[key], (str(period), person, frame["key"], key))
                        self.assertEqual(len(frame["labels"]), len(frame["titles"]))

    def test_all_views_share_one_set_of_figures(self):
        context = self.open(self.admin, "panel:analytics", view="calls", period="90d")
        chart = next(one for one in context["chart"]["charts"] if one["key"] == context["chart"]["chosen"])
        self.assertEqual([view["key"] for view in chart["views"]], ["combo", "columns", "line", "area", "table"])
        self.assertEqual({view["data"] for view in chart["views"]}, {"main"})
        for frame in chart["data"]["main"]["frames"]:
            self.assertEqual(frame["table"]["columns"][0]["values"], frame["values"]["calls"][::-1])
            self.assertEqual(frame["table"]["totals"][:2], [context["person"] and 0 or 6, 4])

    def test_days_without_calls_have_no_connection_rate_and_today_waits_for_a_record(self):
        period = preset_period("30d")
        frame = charts.activity_charts(period, metrics.team_metrics(period))["team"]["data"]["main"]["frames"][0]
        rates = dict(zip(frame["titles"], frame["values"]["share"]))
        self.assertEqual((len(rates), sorted(r for r in rates.values() if r is not None)), (29, [50.0, 100.0, 100.0]))
        self.log(self.b, self.ann)
        frame = charts.activity_charts(period, metrics.team_metrics(period))["team"]["data"]["main"]["frames"][0]
        self.assertEqual((len(frame["titles"]), frame["titles"][-1].endswith("(so far)"), frame["values"]["share"][-1]), (30, True, 100.0))

    def test_groupings_are_offered_only_where_they_make_sense(self):
        for name, units in (("today", ["day"]), ("7d", ["day"]), ("30d", ["day", "week"]), ("90d", ["day", "week", "month"])):
            self.assertEqual(charts.units_for(preset_period(name)), units)
        self.assertEqual(charts.units_for(Period(date(2020, 1, 1), timezone.localdate())), ["week", "month", "quarter"])

    def test_labels_say_which_days_are_included(self):
        period = Period(date(2026, 1, 7), date(2026, 2, 28))
        weeks = [{"start": date(2026, 1, 5)}, {"start": date(2026, 1, 12)}, {"start": date(2026, 2, 23)}]
        self.assertEqual(charts._time_labels(weeks, period, "week")[1], ["7 Jan to 11 Jan 2026", "12 Jan to 18 Jan 2026", "23 Feb to 28 Feb 2026"])
        months = [{"start": date(2026, 1, 1)}, {"start": date(2026, 2, 1)}]
        self.assertEqual(charts._time_labels(months, period, "month")[1], ["7 Jan to 31 Jan 2026", "February 2026"])

    def test_follow_ups(self):
        period = preset_period("30d")
        total = metrics.follow_up_completion(period)
        self.assertEqual((total["on_time"], total["late"], total["missed"], total["rate"]), (2, 1, 1, 75.0))
        chart = charts.follow_up_chart(period, by_employee=[self.ann, self.bob])
        self.assertEqual((chart["data"]["main"]["ring"]["note"], chart["data"]["main"]["ring"]["apart"]["value"]), ("3 of 4 due follow-ups", 1))
        for frame in chart["data"]["time"]["frames"]:
            self.assertEqual([sum(frame["values"][key]) for key in ("on_time", "late", "missed")], [2, 1, 1], frame["key"])
        self.assertEqual(chart["data"]["people"]["frames"][0]["values"], {"on_time": [1, 1], "late": [1, 0], "missed": [1, 0]})
        everything = charts.follow_up_chart(Period())["data"]["time"]["frames"]
        self.assertTrue(everything and all(sum(f["values"]["on_time"]) == 2 for f in everything))

    def test_lead_statuses(self):
        context = self.open(self.admin, "panel:analytics", view="statuses")
        chart = context["chart"]["charts"][0]
        self.assertEqual([view["key"] for view in chart["views"]], ["bars", "pie", "ring", "people", "table"])
        self.assertEqual(sum(chart["data"]["main"]["frames"][0]["values"]["n"]), 4)
        people = chart["data"]["people"]["frames"][0]
        self.assertEqual((people["labels"], people["values"]["CONVERTED"], people["values"]["NEW"]), (["Ann", "Bob", "Unassigned"], [1, 0, 0], [0, 0, 1]))
        for part in ("main", "stages", "people"):  # every bar opens exactly the leads it counted
            frame = chart["data"][part]["frames"][0]
            for i, link in enumerate(frame["links"]):
                self.assertEqual(self.client.get(link).context["page"].paginator.count, sum(values[i] for values in frame["values"].values()), link)
        one = self.open(self.admin, "panel:analytics", view="statuses", employee=self.ann.pk)["chart"]["charts"][0]
        self.assertEqual(([v["key"] for v in one["views"]], sum(one["data"]["main"]["frames"][0]["values"]["n"])), (["bars", "pie", "ring", "table"], 2))

    def test_employee_comparison(self):
        chart = self.open(self.admin, "panel:analytics", view="employees", period="90d", compare="connections", chart="grouped")["chart"]
        self.assertEqual((chart["chosen"], chart["view"]), ("connections", "grouped"))
        made = {c["key"]: c for c in chart["charts"]}
        self.assertEqual((made["calls"]["data"]["main"]["frames"][0]["labels"], made["calls"]["data"]["main"]["frames"][0]["values"]["calls"]), (["Ann", "Bob"], [5, 1]))
        self.assertEqual([s["key"] for s in made["connections"]["data"]["pair"]["series"]], ["calls", "connections"])
        self.assertEqual([v["key"] for v in made["active_leads"]["views"]], ["bars", "table"])  # nothing sensible to show beside it

    def test_employees_see_only_their_own_analytics(self):
        for section in ("calls", "conversions", "statuses", "followups", "channels", "sources", "team", "employees"):
            response = self.client_class()
            response.force_login(self.bob)
            page = response.get(reverse("workspace:performance"), {"view": section, "employee": self.ann.pk, "period": "90d"})
            self.assertNotIn("Ann", page.content.decode())
            self.assertEqual((page.context["m"]["calls"], page.context["person"]), (1, self.bob))
            for card in page.context["charts"]:
                self.assertNotIn("people", card["charts"][0]["data"])
            self.assertIn(page.context["section"], ("activity", "leads", "followups", "sales", "trends"))

    def test_contact_and_call_results(self):
        self.log(self.b, self.ann, activity_type="WHATSAPP", outcome="SENT", interaction_at=self.noon - timedelta(days=2))
        for person, types, calls in ((None, 7, 6), (self.ann, 6, 5), (self.bob, 1, 1)):
            for period in (preset_period("90d"), Period()):
                contact, outcomes = charts.contact_chart(period, person)["data"]["main"], charts.call_outcome_chart(period, person)["data"]["main"]
                self.assertEqual((sum(contact["frames"][0]["values"]["n"]), sum(outcomes["frames"][0]["values"]["n"])), (types, calls))
        values = charts.call_outcome_chart(preset_period("90d"))["data"]["main"]["frames"][0]
        self.assertEqual({k: v for k, v in zip(values["labels"], values["values"]["n"]) if v}, {"Connected": 4, "No answer": 1, "Busy": 1})
        self.assertTrue(charts.contact_chart(preset_period("today"))["empty"])

    def test_funnel_and_sources(self):
        type(self.a).objects.filter(pk__in=[self.a.pk, self.b.pk]).update(source="Website")
        frame = charts.funnel_chart(Period())["data"]["main"]["frames"][0]
        self.assertEqual((frame["values"]["n"], frame["notes"]), ([4, 3, 2, 1], ["100%", "75%", "50%", "25%"]))
        frame = charts.source_chart(Period())["data"]["main"]["frames"][0]
        self.assertEqual((frame["labels"], frame["values"]), (["Website", "Not recorded"], {"received": [2, 2], "converted": [1, 0]}))
        for number, lead in enumerate(self.make_leads(12)):
            type(lead).objects.filter(pk=lead.pk).update(source=f"S{number:02d}")
        frame = charts.source_chart(Period())["data"]["main"]["frames"][0]
        self.assertEqual((len(frame["labels"]), sum(frame["values"]["received"])), (9, 16))
        for old, section in (("channels", "overview"), ("sources", "sources")):
            self.assertEqual(self.open(self.admin, "panel:analytics", view=old, period="90d")["section"], section)

    def test_reports_leave_a_share_of_nothing_empty(self):
        self.make_employee("New")
        self.client.force_login(self.admin)
        lines = self.client.get(reverse("panel:report_download", args=["performance"]), {"format": "csv", "period": "all"}).getvalue().decode("utf-8-sig").splitlines()
        row = dict(zip(lines[0].split(","), next(line for line in lines if line.startswith("E-NEW")).split(",")))
        self.assertEqual((row["Calls attempted"], row["Connection rate %"], row["Conversion rate %"]), ("0", "", ""))

    def test_overview_card(self):
        card = charts.overview_card()
        self.assertEqual([c["name"] for c in card["charts"]], ["Calls", "Conversions"])
        self.assertEqual([v["key"] for v in card["charts"][0]["views"]], ["combo", "line", "area", "table"])
        self.assertEqual([v["key"] for v in card["charts"][1]["views"]], ["columns", "line", "area", "table"])
        for chart in card["charts"]:
            for frame in chart["data"]["main"]["frames"]:
                self.assertEqual(frame["table"]["labels"], frame["titles"][::-1])
                self.assertEqual(frame["table"]["columns"][0]["values"], frame["values"][chart["data"]["main"]["series"][0]["key"]][::-1])
                for idx, (key, total) in enumerate(frame["totals"].items()):
                    self.assertEqual(sum(frame["values"][key]), total, (frame["key"], key))
                    self.assertEqual(frame["table"]["totals"][idx], total, (frame["key"], key))

    def test_funnel_step_rates_and_views(self):
        chart = charts.funnel_chart(Period())
        self.assertEqual([v["key"] for v in chart["views"]], ["funnel", "bars", "table"])
        frame = chart["data"]["main"]["frames"][0]
        # 4 received -> 3 contacted (75%) -> 2 qualified (66.7% of 3) -> 1 converted (50% of 2)
        self.assertEqual(frame["values"]["n"], [4, 3, 2, 1])
        self.assertEqual(frame["steps"], [None, "75%", "66.7%", "50%"])
        self.assertEqual(frame["dropoffs"], [None, 1, 1, 1])
        self.assertEqual([c["name"] for c in frame["table"]["columns"]], ["Leads", "Of those received", "From previous step"])

    def test_team_card_and_dashboard_views_include_table_mode(self):
        period = preset_period("90d")
        rows = [row for row in metrics.employee_metrics(period) if row["interactions"] or row["qualified"] or row["converted"]]
        team = charts.team_card(rows, period, most=1)
        first = team["charts"][0]
        self.assertIn("table", [v["key"] for v in first["views"]])
        table = first["data"]["main"]["frames"][0]["table"]
        self.assertEqual(len(table["labels"]), 1)
        self.assertEqual(len(table["links"]), 1)

        admin_ctx = self.open(self.admin, "panel:dashboard")
        for key in ("activity", "stages_chart", "follow_ups", "funnel", "team_chart"):
            self.assertIn("table", [v["key"] for v in admin_ctx[key]["charts"][0]["views"]], key)

        analytics_ctx = self.open(self.admin, "panel:analytics", view="overview")
        for card in analytics_ctx["cards"]:
            self.assertIn("table", [v["key"] for v in card["charts"][0]["views"]], card["charts"][0]["key"])

        emp_ctx = self.open(self.ann, "workspace:dashboard")
        for key in ("activity", "stages_chart"):
            self.assertIn("table", [v["key"] for v in emp_ctx[key]["charts"][0]["views"]], key)
