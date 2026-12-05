"""Advanced Analytics: one section per question, for administrators. Employees have their own page (productivity.py).

Every figure comes from metrics.py. The links lead to exactly the records a figure counts.
"""
from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse

from accounts.models import User
from config.web import active_filter_chips
from leads.forms import NO_SOURCE, source_choices
from leads.models import Lead, LeadStatus

from . import charts, insights, metrics, productivity
from .periods import PeriodForm

SECTIONS = {
    "overview": "Overview", "trends": "Trends", "pipeline": "Pipeline", "sources": "Sources", "followups": "Follow-ups",
    "employees": "Employees", "lost": "Lost leads",
}
# The sections of the former page: where they are now, and the chart they showed
OLD_SECTIONS = {"team": ("overview", ""), "channels": ("overview", ""), "calls": ("trends", "calls"), "conversions": ("trends", "conversions"), "statuses": ("pipeline", "")}
WITH_EMPLOYEE, WITH_SOURCE = ("trends", "pipeline", "followups", "lost"), ("pipeline", "lost")
COMPARISON = {
    "assigned": "Assigned", "active_leads": "Active now", "calls": "Calls", "connections": "Connected", "contacted": "Contacted",
    "follow_ups_completed": "Follow-ups done", "follow_up_rate": "Completion of due ones", "pending": "Pending", "overdue": "Overdue",
    "qualified": "Qualified", "converted": "Converted", "conversion_rate": "Conversion", "response": "First response",
}
TOP_SOURCES = 4
MIN_RATE = 10  # leads a source needs before its rates are drawn beside the others


class Page:
    """What was asked for, and the addresses of the records behind the figures."""

    def __init__(self, request):
        self.request, self.form = request, PeriodForm(request.GET)
        self.period = self.form.get_period()
        asked, chart = OLD_SECTIONS.get(request.GET.get("view", ""), (request.GET.get("view", ""), ""))
        self.section = asked if asked in SECTIONS else "overview"
        self.compare = request.GET.get("compare") or chart
        self.everyone = User.objects.employees()
        self.person = self.source = None
        chosen = request.GET.get("employee", "")
        if self.section in WITH_EMPLOYEE and chosen.isdecimal():
            self.person = self.everyone.filter(pk=chosen).first()
        self.sources = [*source_choices(), (NO_SOURCE, "Not recorded")] if self.section in WITH_SOURCE else []
        if request.GET.get("source") in dict(self.sources):
            self.source = "" if request.GET["source"] == NO_SOURCE else request.GET["source"]
        self.unit = request.GET.get("group") if request.GET.get("group") in charts.UNITS else metrics.automatic_unit(self.period)

    @property
    def dates(self):
        """The period as part of an address."""
        if self.form.is_valid() and self.form.cleaned_data["period"] != "custom":
            return {"period": self.form.cleaned_data["period"]}
        days = self._days("start", "end")
        return {"period": "custom", **days} if days else {"period": "all"}

    def _days(self, first, last, period=None):
        period = period or self.period
        return {name: day.isoformat() for name, day in ((first, period.start), (last, period.end)) if day}

    @property
    def chosen(self):
        return {**({"employee": self.person.pk} if self.person else {}), **({} if self.source is None else {"source": self.source or NO_SOURCE})}

    def leads(self):
        return metrics.of_source(Lead.objects.filter(assigned_to=self.person) if self.person else Lead.objects.all(), self.source)

    def lead_list(self, **query):
        """The lead list with the chosen employee and source, and this."""
        query = {**self.chosen, **query}
        return f"{reverse('panel:leads')}?{urlencode({name: value for name, value in query.items() if value is not None})}"

    def received(self, period=None, **query):
        return self.lead_list(**self._days("created_from", "created_to", period), **query)

    def became(self, result, owner=None, **query):
        """Leads that moved to a status in the period, credited to the employee who had them at that moment."""
        owner = owner or (self.person.pk if self.person else None)
        return self.lead_list(**{"employee": None, "became": result, **self._days("since", "until"), "credited": owner, **query})

    def report(self, key, **query):
        return f"{reverse('panel:report', args=[key])}?{urlencode({**self.dates, **self.chosen, **query})}"

    def follow_ups(self, show, person=None):
        person = person or self.person
        return f"{reverse('panel:follow_ups')}?{urlencode({**({'employee': person.pk} if person else {}), 'show': show})}"

    def main(self, shown, chosen="", choose="", label="Chart"):
        """The main chart of a section: the address remembers its type, grouping and choice."""
        return charts.card(shown, unit=self.unit, view=self.request.GET.get("chart", ""), chosen=chosen, choose=choose, label=label, remember=True)

    def cards(self, *shown):
        return [charts.card(one, unit=self.unit) for one in shown]

    def choice(self, shown, default=""):
        return self.compare if self.compare in [one["key"] for one in shown] else default


def _overview(page):
    period, team = page.period, metrics.team_metrics(page.period)
    return {
        "m": team, "pipeline": metrics.pipeline(period), "now": metrics.open_pipeline(Lead.objects.all()), "completion": metrics.follow_up_completion(period),
        "insights": insights.build(period, urlencode(page.dates)), "stagnant_note": f"Nothing for over {settings.STAGNANT_LEAD_DAYS} days",
        "links": {
            "received": page.received(), "open": page.lead_list(status="OPEN"), "unassigned": page.lead_list(status="OPEN", employee="none"),
            "qualified": page.became("QUALIFIED"), "converted": page.became("CONVERTED"),
            "calls": f"{reverse('panel:activity')}?{urlencode({**page.dates, 'activity_type': 'CALL'})}",
            "no_contact": page.lead_list(attention="no_contact"), "stagnant": page.lead_list(attention="stagnant"),
            "pending": page.follow_ups("pending"), "overdue": page.follow_ups("overdue"),
        },
        "cards": page.cards(charts.funnel_chart(period), charts.activity_charts(period, team)["calls"], charts.contact_chart(period), charts.call_outcome_chart(period)),
        "downloads": [("performance-team", "Team performance summary"), ("activity", "Complete activity history")],
    }


def _trends(page):
    period, person = page.period, page.person
    totals = metrics.one_employee_metrics(person, period) if person else metrics.team_metrics(period)
    made = charts.activity_charts(period, totals, person)
    if person:
        first = charts.result_chart(period, totals, [("assigned", "Leads assigned", "stage-progress")], "Leads assigned", person, key="received")
    else:
        received = {"received": Lead.objects.filter(period.q("created_at")).count()}
        first = charts.result_chart(period, received, [("received", "Leads received", "stage-progress")], "Leads received", key="received")
    shown = [first, made["calls"], {**made["conversions"], "title": "Qualified and converted leads"}, charts.follow_up_rate_chart(period, person), made["team"]]
    return {
        "chart": page.main(shown, page.choice(shown, "calls"), choose="Measure"),
        "comparison": productivity.comparison(person, period, totals), "began": metrics.records_began(person),
        "downloads": [(f"performance-{page.unit}", "Results over time"), ("performance" if person else "performance-team", "Totals of the period")],
    }


def _pipeline(page):
    period, leads = page.period, page.leads()
    results, ages = metrics.results(period, page.person, page.source), metrics.lead_ages(leads)
    statuses = charts.lead_status_chart(leads, page.request.user, page.person, None if page.person else page.everyone,
                                        extra={name: value for name, value in page.chosen.items() if name == "source"})
    return {
        "now": metrics.open_pipeline(leads), "results": results, "received": leads.filter(period.q("created_at")).count(),
        "stays": [{**row, "label": LeadStatus(row["status"]).label} for row in metrics.stage_times(period, page.person, page.source)],
        "min_stays": metrics.MIN_STAYS, "stagnant_note": f"Nothing for over {settings.STAGNANT_LEAD_DAYS} days",
        "links": {
            "received": page.received(), "became_qualified": page.became("QUALIFIED"), "converted": page.became("CONVERTED"), "lost": page.became("LOST"),
            "open": page.lead_list(status="OPEN"), "no_contact": page.lead_list(attention="no_contact"), "in_follow_up": page.lead_list(attention="follow_up"),
            "interested": page.lead_list(status="INTERESTED"), "qualified": page.lead_list(status="QUALIFIED"), "stagnant": page.lead_list(attention="stagnant"),
        },
        "chart": page.main(statuses),
        # Results are rare, so weeks say more than days
        "moves": charts.card(charts.result_chart(period, results, [*charts.RESULTS, charts.LOSSES[0]], "Leads that reached a result", page.person, page.source, views=("columns", "line", "table")),
                             unit="week" if page.unit == "day" else page.unit),
        "cards": page.cards(
            charts.rows_chart("ages", "Age of open leads", [name for name, _, _ in ages], [("n", "Open leads", "stage-progress")], {"n": [n for _, _, n in ages]},
                              first="Received", hint="Right now", links=[page.received(span, status="OPEN") for _, span, _ in ages], totals=[sum(n for _, _, n in ages)]),
        ),
        "downloads": [("leads-by-status", "Leads by status"), ("leads", "All leads of the period"), ("pipeline-times", "Time in each status"), ("pipeline-stagnant", "Stagnant leads")],
    }


def _sources(page):
    period, rows = page.period, metrics.source_quality(page.period)
    for row in rows:
        row["url"] = page.received(source=row["source"] or NO_SOURCE)
    named = [row for row in rows if row["source"]]
    compared = sorted((row for row in named if row["received"] >= MIN_RATE), key=lambda row: (-row["conversion_rate"], row["source"]))
    total = {name: sum(row[name] for row in rows) for name in ("received", "qualified", "converted", "lost", "invalid")}
    total.update(qualified_rate=metrics.percent(total["qualified"], total["received"]), conversion_rate=metrics.percent(total["converted"], total["received"]))
    measures = [("qualified_rate", "Qualified", "qualified"), ("conversion_rate", "Converted", "converted")]
    quality = charts.rows_chart(
        "quality", "Quality of each source", [row["source"] for row in compared], measures, {key: [row[key] for row in compared] for key, _, _ in measures},
        first="Source", hint=str(period), suffix="%", links=[row["url"] for row in compared], views=("grouped", "table"),
        columns=[("Leads", [row["received"] for row in compared]), *((name, [charts.percent_text(row[key]) for row in compared]) for key, name, _ in measures)],
    )
    shown = [{**charts.source_chart(period), "name": "Number of leads"}, {**quality, "name": "Quality"}]
    return {
        "rows": rows, "total": total, "named": sum(row["received"] for row in named), "known": len(named), "min_rate": MIN_RATE, "left_out": len(named) - len(compared),
        "chart": page.main(shown, page.choice(shown)),
        "downloads": [("source-quality", "Source quality"), ("leads-by-source", "Leads by source")],
    }


def _follow_ups(page):
    period, person = page.period, page.person
    due, now = metrics.follow_up_completion_by_employee(period), metrics.open_follow_ups()
    nothing_due, nothing_open = {"scheduled": 0, "on_time": 0, "late": 0, "done": 0, "missed": 0, "rate": None}, {"pending": 0, "overdue": 0}
    rows = [{
        "person": one, **due.get(one.pk, nothing_due), **now.get(one.pk, nothing_open), "scheduled_url": page.report("followups-all", employee=one.pk),
        "pending_url": page.follow_ups("pending", one), "overdue_url": page.follow_ups("overdue", one),
    } for one in ([person] if person else page.everyone) if one.is_active or one.pk in due or one.pk in now]
    counted = [now.get(person.pk, nothing_open)] if person else now.values()
    return {
        "rows": rows, "history": metrics.follow_up_history(period, person), "open_now": {key: sum(row[key] for row in counted) for key in nothing_open},
        "links": {"pending": page.follow_ups("pending"), "overdue": page.follow_ups("overdue"), "scheduled": page.report("followups-all"), "completed": page.report("followups-completed")},
        "chart": page.main(charts.follow_up_chart(period, person, by_employee=None if person else page.everyone)),
        "cards": page.cards(charts.follow_up_rate_chart(period, person)),
        "downloads": [("followups-by-employee", "Follow-ups by employee"), ("followups-all", "All follow-ups of the period"), ("followups-overdue", "Overdue follow-ups")],
    }


def _source_mix(rows, period):
    """The sources of the leads each employee was given: without them, conversion rates can't be compared fairly."""
    mix, sums = metrics.source_mix(period), {}
    for row in rows:
        for source, n in mix.get(row["employee"].pk, {}).items():
            sums[source] = sums.get(source, 0) + n
    named = sorted((source for source in sums if source), key=lambda source: (-sums[source], source))
    top, rest = named[:TOP_SOURCES], named[TOP_SOURCES:]
    result = []
    for row in rows:
        given = mix.get(row["employee"].pk, {})
        total = sum(given.values())
        parts = [*(given.get(source, 0) for source in top), *([sum(given.get(source, 0) for source in rest)] if rest else []), given.get("", 0)]
        if total:
            result.append({"person": row["employee"], "total": total, "parts": [(n, metrics.percent(n, total)) for n in parts]})
    return {"rows": result, "columns": [*top, *(["Other sources"] if rest else []), "Not recorded"], "known": bool(named)}


def _employees(page):
    request, period = page.request, page.period
    wanted = {int(pk) for pk in request.GET.getlist("people") if pk.isdecimal() and len(pk) < 18}
    people = page.everyone.filter(pk__in=wanted) if wanted else page.everyone
    rows, responses, completion = metrics.employee_metrics(period, people), metrics.first_responses(period), metrics.follow_up_completion_by_employee(period)
    for row in rows:
        pk = row["employee"].pk
        row["first"], row["due"] = responses.get(pk, metrics.NO_RESPONSES), completion.get(pk)
        row["response"], row["follow_up_rate"] = row["first"]["median"], row["due"]["rate"] if row["due"] else None
    sort = request.GET.get("sort") if request.GET.get("sort") in COMPARISON else ""
    if sort:  # the highest first, or the shortest time. Unknown values come last
        rows.sort(key=lambda row: (row[sort] is None, (row[sort] or 0) * (1 if sort == "response" else -1)))
    team = {**metrics.team_metrics(period), "first": responses.get(None, metrics.NO_RESPONSES), "due": metrics.follow_up_completion(period)}
    shown = charts.employee_charts([row for row in rows if row["employee"].is_active or row["active_leads"] or row["interactions"]], period)
    return {
        "rows": rows, "sort": sort, "columns": COMPARISON, "team": team, "wanted": wanted, "compared": ", ".join(str(one) for one in people) if wanted else "",
        "mix": _source_mix(rows, period), "chart": page.main(shown, page.choice(shown, "converted"), choose="Compare"),
        "downloads": [("performance", "Employee performance and comparison"), ("employee-sources", "Sources of the assigned leads"), ("followups-by-employee", "Follow-ups by employee")],
    }


def _lost(page):
    period, person, source = page.period, page.person, page.source
    results, lost = metrics.results(period, person, source), metrics.losses(period, person, source)
    names, hint, measure = {one.pk: str(one) for one in page.everyone}, str(period), [("n", "Lost leads", "type-meeting")]

    def bars(key, title, name, first, parts, links=None):
        return {**charts.rows_chart(key, title, [label for label, _ in parts], measure, {"n": [n for _, n in parts]}, first=first, hint=hint, links=links), "name": name}

    shown = [{**charts.result_chart(period, results, charts.LOSSES, "Lost and invalid leads over time", person, source), "name": "Over time"}]
    if not person:
        found = sorted(lost["owner"].items(), key=lambda item: (item[0] not in names, -item[1], names.get(item[0], "")))
        owners = [(pk, n) for pk, n in found if pk in names]
        shown.append(bars("owner", "Lost leads by employee", "By employee", "Employee", [(names[pk], n) for pk, n in owners], [page.became("LOST", owner=pk) for pk, _ in owners]))
    if source is None:
        found = sorted(lost["source"].items(), key=lambda item: (not item[0], -item[1], item[0]))
        shown.append(bars("source", "Lost leads by source", "By source", "Source", [(name or "Not recorded", n) for name, n in found], [page.became("LOST", source=name or NO_SOURCE) for name, _ in found]))
    shown.append(bars("before", "Status before the lead was lost", "Status before", "Status", [(status.label, lost["before"][status.value]) for status in LeadStatus if lost["before"].get(status.value)]))
    return {
        "results": results, "won_share": metrics.won_share(results), "closed": results["converted"] + results["lost"], "unowned": 0 if person else lost["owner"].get(None, 0),
        "not_interested": lost["status"].get(LeadStatus.NOT_INTERESTED, 0), "lost_only": lost["status"].get(LeadStatus.LOST, 0),
        "links": {"lost": page.became("LOST"), "lost_only": page.became("LOST", status="LOST"), "not_interested": page.became("LOST", status="NOT_INTERESTED"),
                  "invalid": page.became("INVALID"), "converted": page.became("CONVERTED")},
        "chart": page.main(shown, page.choice(shown)),
        "downloads": [("leads-lost-period", "Leads lost in the period"), ("leads-lost", "Lost leads by date received")],
    }


BUILD = {"overview": _overview, "trends": _trends, "pipeline": _pipeline, "sources": _sources, "followups": _follow_ups, "employees": _employees, "lost": _lost}


def build(request):
    page = Page(request)
    context = BUILD[page.section](page)
    # Reports of the situation right now have no period: leads by status counts every lead, like the chart
    context["downloads"] = [{"title": title, "url": page.report(key, **({"period": "all"} if key == "leads-by-status" else {}))} for key, title in context["downloads"]]
    return {
        "form": page.form, "period": page.period, "sections": SECTIONS, "section": page.section, "section_name": SECTIONS[page.section], "template": f"partials/analytics/{page.section}.html",
        "unit": page.unit, "person": page.person, "with_employee": page.section in WITH_EMPLOYEE, "employees": page.everyone,
        "sources": page.sources, "source": page.chosen.get("source", ""), "began": metrics.records_began(page.person),
        "chips": active_filter_chips(request, [
            ("period", "Period", str(page.period) if page.form["period"].value() != page.form.default else ""),
            ("employee", "Employee", page.person), ("source", "Source", "" if page.source is None else page.source or "Not recorded"),
            ("people", "Compared", context.get("compared")),
        ]), **context,
    }
