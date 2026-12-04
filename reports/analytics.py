"""Performance analytics: one section per question, shared by the admin page and each employee's own page."""
from accounts.models import User
from leads.models import Lead

from . import charts, metrics
from .periods import PeriodForm

SECTIONS = {
    "team": "Team", "employees": "Employees", "calls": "Call activity", "conversions": "Conversions", "statuses": "Lead statuses",
    "followups": "Follow-ups", "channels": "Contact", "sources": "Sources",
}
PERSONAL = ("calls", "conversions", "statuses", "followups", "channels")
COMPARISON = {
    "assigned": "Assigned", "active_leads": "Active now", "calls": "Calls", "connections": "Connected", "contacted": "Contacted",
    "follow_ups_completed": "Follow-ups done", "pending": "Pending", "overdue": "Overdue", "qualified": "Qualified",
    "converted": "Converted", "conversion_rate": "Conversion",
}


def build(request, own=None):
    """Everything the page shows. own: an employee looking at their own results. Nothing else is read for them."""
    form = PeriodForm(request.GET)
    period = form.get_period()
    sections = {key: name for key, name in SECTIONS.items() if own is None or key in PERSONAL}
    asked = {"trends": "calls"}.get(request.GET.get("view"), request.GET.get("view"))  # "trends" is an old address
    section = asked if asked in sections else next(iter(sections))
    everyone = User.objects.employees() if own is None else User.objects.none()
    person = own
    if own is None and section in PERSONAL and (chosen := request.GET.get("employee", "")).isdecimal():
        person = everyone.filter(pk=chosen).first()
    compare = everyone if own is None and person is None else None

    context = {"form": form, "period": period, "sections": sections, "section": section, "person": person, "own": own, "employees": everyone if own is None and section in PERSONAL else None}
    unit = request.GET.get("group") if request.GET.get("group") in charts.UNITS else metrics.automatic_unit(period)
    context["unit"], download = unit, f"performance-{unit}"
    chosen = ""
    if own or section == "team":
        context.update(m=metrics.one_employee_metrics(own, period) if own else metrics.team_metrics(period),
                       follow_up_rate=metrics.follow_up_note(metrics.follow_up_completion(period, own)))
    if section in ("team", "calls", "conversions"):
        totals = context.get("m") or (metrics.one_employee_metrics(person, period) if person else metrics.team_metrics(period))
        shown = charts.activity_charts(period, totals, person)[section]
        if section == "team":
            context["pipeline"] = metrics.pipeline(period)
    elif section == "employees":
        rows = metrics.employee_metrics(period)
        sort = request.GET.get("sort") if request.GET.get("sort") in COMPARISON else ""
        if sort:
            rows.sort(key=lambda row: -1 if row[sort] is None else row[sort], reverse=True)
        shown = charts.employee_charts([row for row in rows if row["employee"].is_active or row["active_leads"] or row["interactions"]], period)
        chosen, download = request.GET.get("compare") if request.GET.get("compare") in charts.COMPARE else "", "performance"
        context.update(rows=rows, sort=sort, columns=COMPARISON, team=metrics.team_metrics(period))
    elif section == "statuses":
        leads = Lead.objects.filter(assigned_to=person) if person else Lead.objects.all()
        shown, download = charts.lead_status_chart(leads, request.user, person, compare), "leads-by-status"
    elif section == "channels":
        shown, download = [{**charts.contact_chart(period, person), "name": "Type of contact"}, {**charts.call_outcome_chart(period, person), "name": "Call results"}], "activity"
        chosen = request.GET.get("compare") if request.GET.get("compare") in ("contact", "outcomes") else ""
    elif section == "sources":
        shown, download = [charts.source_chart(period), charts.funnel_chart(period)], "leads-by-source"
        shown[0]["name"], shown[1]["name"] = "Sources", "Funnel"
        chosen = request.GET.get("compare") if request.GET.get("compare") in ("sources", "funnel") else ""
    else:
        shown, download = charts.follow_up_chart(period, person, by_employee=compare), "followups-by-employee"
    context.update(download=download, chart=charts.card(
        shown, choose="Compare" if section == "employees" else "", label="Chart", unit=unit, view=request.GET.get("chart", ""), chosen=chosen, remember=True,
    ))
    return context
