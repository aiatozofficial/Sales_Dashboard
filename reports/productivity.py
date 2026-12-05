"""Employee productivity: the team table, and the profile shared by the admin page and each employee's own page.

The figures come from reports/metrics.py. A profile reads nothing about anybody but `person`, except for the team's
conversion by source, which only administrators see.
"""
from django.conf import settings
from django.db.models import Q
from django.shortcuts import render

from accounts.models import User
from accounts.templatetags.navigation import clock, share
from config.web import active_filter_chips, paginate
from leads.models import Lead

from . import charts, metrics
from .periods import PeriodForm

# --- The team -----------------------------------------------------------------

SORTS = ["name", "assigned", "active_leads", "calls", "connected_leads", "follow_up_rate", "overdue", "qualified", "converted", "conversion_rate", "response"]


def _sorted(rows, asked):
    """Unknown values come last in both directions. Returns (rows, the order used)."""
    key, reverse = asked.removeprefix("-"), asked.startswith("-")
    if key not in SORTS:
        key, reverse, asked = "name", False, "name"
    if key == "name":
        return sorted(rows, key=lambda row: row["employee"].full_name.lower(), reverse=reverse), asked
    known = sorted((row for row in rows if row[key] is not None), key=lambda row: row[key], reverse=reverse)
    return known + [row for row in rows if row[key] is None], asked


def team(request):
    form = PeriodForm(request.GET)
    period = form.get_period()
    query, status = request.GET.get("q", "").replace("\x00", "").strip(), request.GET.get("status", "")
    people = User.objects.employees()
    if query:
        people = people.filter(Q(full_name__icontains=query) | Q(profile__employee_id__icontains=query))
    if status in ("active", "inactive"):
        people = people.filter(is_active=status == "active")
    responses, completion = metrics.first_responses(period), metrics.follow_up_completion_by_employee(period)
    rows = metrics.employee_metrics(period, people)
    for row in rows:
        pk = row["employee"].pk
        row["first"] = responses.get(pk, metrics.NO_RESPONSES)
        row["response"] = row["first"]["median"]
        row["follow_ups"] = completion.get(pk)
        row["follow_up_rate"] = row["follow_ups"]["rate"] if row["follow_ups"] else None
    rows, sort = _sorted(rows, request.GET.get("sort", ""))
    return {
        "form": form, "period": period, "q": query, "status": status, "sort": sort, "page": paginate(request, rows),
        "team": metrics.team_metrics(period), "active": User.objects.employees().active().count(),
        "first": responses.get(None, metrics.NO_RESPONSES),
        "follow_up_note": metrics.follow_up_note(metrics.follow_up_completion(period)),
        "chips": active_filter_chips(request, [
            ("q", "Search", query), ("status", "Account", {"active": "Active", "inactive": "Inactive"}.get(status, "")),
            ("period", "Period", str(period) if form["period"].value() != form.default else ""),
        ]),
    }


# --- One employee ---------------------------------------------------------------

SECTIONS = {"activity": "Activity", "leads": "Lead handling", "followups": "Follow-ups", "sales": "Sales", "trends": "Trends"}
OLD_SECTIONS = {"calls": "activity", "channels": "activity", "statuses": "leads", "conversions": "sales"}  # addresses of the former page
LEAD_LISTS = {"responses": "First responses", "waiting": "No first contact", "stagnant": "Stagnant"}


def _activity(request, person, period, m):
    return {
        "interval": metrics.interaction_interval(period, person), "min_intervals": metrics.MIN_INTERVALS,
        "charts": [charts.activity_charts(period, m, person)["calls"], charts.call_outcome_chart(period, person), charts.contact_chart(period, person)],
    }


def _leads(request, person, period, m):
    held = Lead.objects.filter(assigned_to=person)
    neglected, first = metrics.neglected_leads(person), metrics.first_responses(period, person).get(person.pk, metrics.NO_RESPONSES)
    show = request.GET.get("show") if request.GET.get("show") in LEAD_LISTS else "responses"
    if show == "responses":
        rows = held.with_held_since().filter(period.q("held_since"), held_since__isnull=False)
    else:
        rows = held.without_first_contact() if show == "waiting" else held.stagnant()
    rows = rows.with_first_response().with_last_recorded().order_by("-held_since" if show == "responses" else "held_since", "pk")
    page = paginate(request, rows)
    for lead in page:
        lead.response = (lead.first_recorded - lead.held_since).total_seconds() if lead.first_recorded else None
    counts = {"responses": first["held"], "waiting": neglected["no_contact"], "stagnant": neglected["stagnant"]}
    return {
        "first": first, "neglected": neglected, "show": show, "page": page, "stagnant_days": settings.STAGNANT_LEAD_DAYS,
        "stagnant_note": f"Nothing for over {settings.STAGNANT_LEAD_DAYS} days",
        "tabs": [{"key": key, "label": label, "count": counts[key]} for key, label in LEAD_LISTS.items()],
        "charts": [charts.lead_status_chart(held, request.user, person)],
    }


def _follow_ups(request, person, period, m):
    return {"history": metrics.follow_up_history(period, person), "charts": [charts.follow_up_chart(period, person)]}


def _sales(request, person, period, m):
    mine = metrics.conversion_by_source(period, person)
    everyone = metrics.conversion_by_source(period) if request.user.is_admin else {}
    rows = [{"source": source, **row, "team": everyone.get(source)} for source, row in mine.items()]
    rows.sort(key=lambda row: (not row["source"], -row["assigned"], row["source"]))
    return {"sources": rows, "charts": [charts.activity_charts(period, m, person)["conversions"]]}


def _number(value):
    return f"{value:,}"


COMPARED = [
    ("assigned", "Leads assigned", _number), ("calls", "Calls attempted", _number), ("connections", "Successful connections", _number),
    ("connect_rate", "Connection rate", share), ("contacted", "Leads contacted", _number), ("response", "Median first response", clock),
    ("follow_ups_completed", "Follow-ups completed", _number), ("follow_up_rate", "Follow-up completion", share),
    ("qualified", "Qualified leads", _number), ("converted", "Converted leads", _number), ("conversion_rate", "Conversion rate", share),
]


def _difference(now, then, text):
    if now is None or then is None:
        return "–"
    size = abs(now - then)
    if not size:
        return "No change"
    return ("+" if now > then else "−") + (f"{round(size, 1):g} points" if text is share else text(size))


def comparison(person, period, m):
    """This period beside the one before it, for one person or (None) the team. None if records don't cover all of the earlier one: unknown is not zero."""
    earlier, began = period.previous(), metrics.records_began(person)
    if earlier is None or began is None or earlier.start < began:
        return None

    def figures(values, span):
        first = metrics.first_responses(span, person).get(person and person.pk, metrics.NO_RESPONSES)
        return {**values, "response": first["median"], "follow_up_rate": metrics.follow_up_completion(span, person)["rate"]}

    now, then = figures(m, period), figures(metrics.one_employee_metrics(person, earlier) if person else metrics.team_metrics(earlier), earlier)
    rows = [{"name": name, "now": text(now[key]), "before": text(then[key]), "change": _difference(now[key], then[key], text)} for key, name, text in COMPARED]
    return {"rows": rows, "earlier": earlier}


def _trends(request, person, period, m):
    return {"unit": "week", "comparison": comparison(person, period, m), "began": metrics.records_began(person), "charts": [charts.activity_charts(period, m, person)["team"]]}


BUILD = {"activity": _activity, "leads": _leads, "followups": _follow_ups, "sales": _sales, "trends": _trends}


def profile(request, person, own=False):
    form = PeriodForm(request.GET)
    period, asked = form.get_period(), request.GET.get("view", "")
    asked = OLD_SECTIONS.get(asked, asked)
    section = asked if asked in SECTIONS else "activity"
    m = metrics.one_employee_metrics(person, period)
    context = {"person": person, "own": own, "form": form, "period": period, "sections": SECTIONS, "section": section, "m": m,
               **BUILD[section](request, person, period, m)}
    # Trends start with weeks: one person's days jump between 0 and 100%
    context["charts"] = [charts.card(chart, unit=context.get("unit", metrics.automatic_unit(period))) for chart in context["charts"]]
    return context


def respond(request, template, person, own=False):
    """The whole page, or only the list of leads when HTMX is turning its pages."""
    context = profile(request, person, own)
    if request.headers.get("HX-Target") == "results" and context["section"] == "leads":
        template = "partials/productivity_leads.html"
    response = render(request, template, context)
    response.headers["Vary"] = "HX-Request, HX-Target, Cookie"
    return response
