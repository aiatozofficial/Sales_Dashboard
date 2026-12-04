"""Chart descriptions, handed to static/js/charts.js as JSON.

A chart holds its figures once and offers several views of them, so changing the view can never change a figure.

  chart  = title, hint, views, data, empty
  view   = key (also its name in the address), name, icon, and the part of `data` it shows
  data   = series (key, name, colour of static/css/app.css) and frames
  frame  = the labels with their values; charts over time have one frame each for days, weeks and months
  table  = the same figures as text, with a total row; None is shown as a dash, because unknown is not zero
"""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from leads.models import STAGES, LeadStatus

from . import metrics
from .periods import Period

UNITS = {"day": "Daily", "week": "Weekly", "month": "Monthly"}
VIEWS = {  # key: (name, icon)
    "combo": ("Combined", "bar-chart-line"), "columns": ("Columns", "bar-chart"), "line": ("Line", "graph-up"), "area": ("Area", "graph-up-arrow"),
    "stacked": ("Stacked", "layers"), "bars": ("Bars", "bar-chart-steps"), "grouped": ("Grouped bars", "bar-chart-steps"),
    "people": ("By employee", "people"), "ring": ("Doughnut", "pie-chart"), "table": ("Table", "table"),
}
CALLS = [("calls", "Calls attempted", "attempted"), ("connections", "Successful connections", "connected")]
RESULTS = [("qualified", "Qualified leads", "qualified"), ("converted", "Converted leads", "converted")]
OUTCOMES = [("on_time", "Completed on time", "ontime"), ("late", "Completed late", "late"), ("missed", "Overdue", "overdue")]
STAGE_COLORS = {"NEW": "stage-new", "IN_PROGRESS": "stage-progress", "QUALIFIED": "stage-qualified", "CONVERTED": "stage-converted", "CLOSED": "stage-closed"}


def chart(key, title, data, views, *, hint="", empty=False, **extra):
    """views: names from VIEWS, or (name, part of data) pairs. The first one is the default."""
    pairs = [view if isinstance(view, tuple) else (view, "main") for view in views]
    return {
        "key": key, "title": title, "hint": hint, "empty": empty, "data": data,
        "views": [{"key": name, "name": VIEWS[name][0], "icon": VIEWS[name][1], "data": part} for name, part in pairs], **extra,
    }


def card(charts, *, choose="", label="", unit="", view="", chosen="", remember=False):
    """One card on the page. With several charts, `choose` says what the choice is about."""
    charts = charts if isinstance(charts, list) else [charts]
    return {"charts": charts, "choose": choose, "label": label, "unit": unit, "view": view, "chosen": chosen or charts[0]["key"], "remember": remember}


def series(measures):
    return [{"key": key, "name": name, "color": color} for key, name, color in measures]


def table(first, labels, columns, totals=None):
    """columns: (name, values) pairs. totals: one value per column."""
    return {"first": first, "labels": labels, "columns": [{"name": name, "values": values} for name, values in columns], "totals": totals}


def rate(part, whole):
    return metrics.percent(part, whole) if whole else None


def percent_text(value):
    return None if value is None else f"{value:g}%"


# --- Over time ----------------------------------------------------------------


def units_for(period, employee=None):
    """Only the groupings that make sense: no single column, and no more columns than a screen can show."""
    today = timezone.localdate()
    start = period.start or metrics.first_activity_day(employee) or today
    days = (min(period.end or today, today) - start).days + 1
    return [unit for unit, fits in (("day", days <= 124), ("week", days >= 8), ("month", days >= 32)) if fits]


def _time_labels(rows, period, unit):
    """Short labels for the axis and exact dates for the tooltip and the table. Weeks and months are cut to the period."""
    today, labels, titles = timezone.localdate(), [], []
    for row in rows:
        natural = metrics.next_bucket(row["start"], unit) - timedelta(days=1)
        start = max(row["start"], period.start or row["start"])
        end = min(natural, period.end or natural)
        so_far = start <= today <= natural and (period.end is None or period.end >= today)
        whole = start == row["start"] and (end == natural or so_far)
        end = min(end, today) if so_far else end
        labels.append(f"{start.day} {start:%b}" if unit != "month" else f"{start:%b}" if start.year == today.year else f"{start:%b %Y}")
        if unit == "month" and whole:
            title = f"{start:%B %Y}"
        elif start == end:
            title = f"{start.day} {start:%b %Y}"
        else:
            title = f"{start.day} {start:%b} to {end.day} {end:%b %Y}"
        titles.append(title + (" (so far)" if so_far else ""))
    return labels, titles


def _frames(period, employee, units, rows_for, measures, columns):
    """One frame per unit. columns(rows) gives the table columns."""
    frames = []
    for unit in units:
        rows = rows_for(period, unit, employee)
        labels, titles = _time_labels(rows, period, unit)
        frames.append({
            "key": unit, "name": UNITS[unit], "labels": labels, "titles": titles,
            "values": {key: [row[key] for row in rows] for key, _, _ in measures}, "rows": rows,
            "table": table({"day": "Date", "week": "Week", "month": "Month"}[unit], titles[::-1], [(name, values[::-1]) for name, values in columns(rows)]),
        })
    return frames


def _activity_rows(period, unit, employee, brief=False):
    rows = metrics.trend(period, unit, employee, brief)
    # Today joins the daily charts once something has been recorded: until then nothing is known about it.
    if unit == "day" and len(rows) > 1 and rows[-1]["start"] == timezone.localdate() and not any(v for k, v in rows[-1].items() if k not in ("start", "label")):
        rows.pop()
    for row in rows:
        row["share"] = rate(row["connections"], row["calls"])
    return rows


def _column(rows, key, text=lambda value: value):
    return [text(row[key]) for row in rows]


def activity_charts(period, totals, employee=None):
    """Calls, conversions and the connection rate over time, from one set of figures. totals: the figures of the whole period."""
    share = [("share", "Calls that connected", "connected")]

    def columns(rows):
        return [("Calls", _column(rows, "calls")), ("Connected", _column(rows, "connections")), ("Share connected", _column(rows, "share", percent_text)),
                ("Leads contacted", _column(rows, "contacted")), ("Follow-ups done", _column(rows, "follow_ups_completed")),
                ("Assigned", _column(rows, "assigned")), ("Qualified", _column(rows, "qualified")), ("Converted", _column(rows, "converted"))]

    frames = _frames(period, employee, units_for(period, employee), _activity_rows, CALLS + RESULTS + share, columns)
    sums = [totals["calls"], totals["connections"], percent_text(rate(totals["connections"], totals["calls"])), totals["contacted"],
            totals["follow_ups_completed"], totals["assigned"], totals["qualified"], totals["converted"]]

    def part(measures, shown):
        return {"main": {"series": series(measures), "totals": {key: totals.get(key) for key, _, _ in measures}, "frames": [{
            **{k: v for k, v in frame.items() if k not in ("rows", "table", "values")},
            "values": {key: frame["values"][key] for key, _, _ in measures},
            "table": {**frame["table"], "columns": [frame["table"]["columns"][i] for i in shown], "totals": [sums[i] for i in shown]},
        } for frame in frames]}}

    hint = str(period)
    return {
        "calls": chart("calls", "Call activity", part(CALLS, [0, 1, 2, 3]), ["combo", "columns", "line", "area", "table"], hint=hint, empty=not totals["calls"]),
        "conversions": chart("conversions", "Sales conversions", part(RESULTS, [5, 6, 7]), ["columns", "line", "area", "table"], hint=hint,
                             empty=not (totals["qualified"] or totals["converted"])),
        "team": chart("team", "Share of calls that connected", part(share, range(8)), ["line", "columns", "table"], hint=hint,
                      suffix="%", empty=not any(totals[k] for k in ("calls", "interactions", "assigned", "follow_ups_completed"))),
    }


# --- Follow-ups -----------------------------------------------------------------


def follow_up_chart(period, employee=None, *, over_time=True, by_employee=None, views=None):
    """by_employee: the employees to compare, or None."""
    total = metrics.follow_up_completion(period, employee)
    due, not_due = total["done"] + total["missed"], metrics.follow_ups_not_due(employee)
    sums = [total["on_time"], total["late"], total["missed"], percent_text(total["rate"]) if due else None]
    parts = [{"name": name, "color": color, "value": total[key]} for key, name, color in OUTCOMES]
    data = {"main": {
        "series": [{"key": "n", "name": "Follow-ups", "colors": [p["color"] for p in parts]}],
        "ring": {"value": f"{total['rate']:.0f}%" if due else "–", "label": "completed", "note": f"{total['done']} of {due} due follow-ups",
                 "apart": {"name": "Pending, not due yet", "color": "pending", "value": not_due}},
        "frames": [{"key": "all", "labels": [p["name"] for p in parts], "values": {"n": [p["value"] for p in parts]},
                    "table": table("Result", [p["name"] for p in parts], [("Follow-ups", [p["value"] for p in parts])], [due])}],
    }}
    only, views = views, ["ring"]
    if over_time:
        def columns(rows):
            return [*((name, _column(rows, key)) for key, name, _ in OUTCOMES),
                    ("Completed", [percent_text(rate(r["done"], r["done"] + r["missed"])) for r in rows])]

        frames = _frames(period, employee, units_for(period, employee), metrics.follow_up_trend, OUTCOMES, columns)
        for frame in frames:
            del frame["rows"]
            frame["table"]["totals"] = sums
        data["time"] = {"series": series(OUTCOMES), "frames": frames, "totals": {key: total[key] for key, _, _ in OUTCOMES}}
        views.append(("stacked", "time"))
    if by_employee is not None:
        counts = metrics.follow_up_completion_by_employee(period)
        none = {"on_time": 0, "late": 0, "missed": 0, "done": 0}
        people = [(person, counts.get(person.pk, none)) for person in by_employee]
        data["people"] = {"series": series(OUTCOMES), "totals": {key: total[key] for key, _, _ in OUTCOMES}, "frames": [{
            "key": "all", "labels": [str(p) for p, _ in people], "values": {key: [c[key] for _, c in people] for key, _, _ in OUTCOMES},
        }]}
        views.append(("people", "people"))
    views.append(("table", "time" if over_time else "main"))
    return chart("followups", "Follow-up completion", data, only or views, hint=str(period), empty=not (due or not_due))


# --- Leads ------------------------------------------------------------------------


def lead_list(user, **query):
    """Address of the lead list with these filters."""
    base = reverse("panel:leads" if user.is_admin else "workspace:leads")
    return base + "?" + "&".join(f"{key}={value}" for key, value in query.items())


def stages(counts):
    """Number of leads in each stage, from {status: count}."""
    return [{"key": key, "name": name, "color": STAGE_COLORS[key], "count": sum(counts.get(code, 0) for code in codes)} for key, name, codes in STAGES]


def lead_status_chart(leads, user, employee=None, by_employee=None, views=None, hint="Right now"):
    """Where leads stand now. user: who is looking. employee: whose leads they are, if one person's."""
    found = metrics.status_counts(leads)
    counts = {}
    for (_, status), n in found.items():
        counts[status] = counts.get(status, 0) + n
    total = sum(counts.values())
    only = {"employee": employee.pk} if employee and user.is_admin else {}
    color = {code: STAGE_COLORS[key] for key, _, codes in STAGES for code in codes}
    numbers = [counts.get(status.value, 0) for status in LeadStatus]
    names = [status.label for status in LeadStatus]
    links = [lead_list(user, status=status.value, **only) for status in LeadStatus]
    groups = stages(counts)
    data = {
        "main": {"series": [{"key": "n", "name": "Leads", "colors": [color[status] for status in LeadStatus]}], "frames": [{
            "key": "all", "labels": names, "links": links, "values": {"n": numbers},
            "table": {**table("Status", names, [("Leads", numbers), ("Share", [percent_text(rate(n, total)) for n in numbers])], [total, percent_text(rate(total, total))]), "links": links},
        }]},
        "stages": {"series": [{"key": "n", "name": "Leads", "colors": [s["color"] for s in groups]}], "ring": {"value": f"{total:,}", "label": "leads", "share": True}, "frames": [{
            "key": "all", "labels": [s["name"] for s in groups], "links": [lead_list(user, status=s["key"], **only) for s in groups], "values": {"n": [s["count"] for s in groups]},
        }]},
    }
    options = ["bars", ("ring", "stages"), "table"]
    if by_employee is not None:
        owners = [(person.pk, str(person)) for person in by_employee]
        if any(owner is None for owner, _ in found):
            owners.append((None, "Unassigned"))
        data["people"] = {
            "series": [{"key": s["key"], "name": s["name"], "color": s["color"]} for s in groups], "totals": {s["key"]: s["count"] for s in groups},
            "frames": [{
                "key": "all", "labels": [name for _, name in owners], "links": [lead_list(user, employee=pk or "none") for pk, _ in owners],
                "values": {key: [sum(found.get((pk, code), 0) for code in codes) for pk, _ in owners] for key, _, codes in STAGES},
            }],
        }
        options.insert(2, ("people", "people"))
    return chart("statuses", "Leads by status", data, views or options, hint=hint, empty=not total)


# --- Employees ----------------------------------------------------------------------

# key: (name in the choice, colour, measure it can be shown beside, figures of right now)
COMPARE = {
    "calls": ("Calls attempted", "attempted", "connections", False),
    "connections": ("Successful connections", "connected", "calls", False),
    "qualified": ("Qualified leads", "qualified", "converted", False),
    "converted": ("Converted leads", "converted", "qualified", False),
    "conversion_rate": ("Conversion rate", "converted", None, False),
    "follow_ups_completed": ("Follow-ups completed", "late", "overdue", False),
    "overdue": ("Overdue follow-ups now", "overdue", "follow_ups_completed", True),
    "active_leads": ("Active leads now", "stage-progress", None, True),
}
ORDER = ["calls", "connections", "qualified", "converted", "follow_ups_completed", "overdue"]


def employee_charts(rows, period):
    """One chart per measure, with the employees from highest to lowest. The table is part of the page."""
    result = []
    for key, (name, color, partner, now) in COMPARE.items():
        percentage = key == "conversion_rate"
        people = [row for row in rows if not percentage or row["assigned"]]  # without assigned leads there is no rate
        people = sorted(people, key=lambda row: (-row[key], str(row["employee"])))
        base = {"key": "all", "labels": [str(row["employee"]) for row in people], "links": [reverse("panel:employee_detail", args=[row["employee"].pk]) for row in people]}

        def part(keys, people=people, base=base):
            return {"series": series([(k, COMPARE[k][0], COMPARE[k][1]) for k in keys]), "frames": [{**base, "values": {k: [row[k] for row in people] for k in keys}}]}

        data, views = {"main": part([key])}, ["bars"]
        if partner:
            data["pair"] = part(sorted([key, partner], key=ORDER.index))
            views.append(("grouped", "pair"))
        views.append("table")
        result.append(chart(key, name, data, views, hint="Right now" if now else str(period), suffix="%" if percentage else "", empty=not any(row[key] for row in people)))
    return result


# --- Overview -------------------------------------------------------------------------


def overview_card():
    """The one chart of the admin overview: calls or conversions, for a short recent time."""
    today, first = timezone.localdate(), metrics.first_activity_day()
    month = today.replace(day=1)
    for _ in range(5):
        month = (month - timedelta(days=1)).replace(day=1)
    frames = {"calls": [], "conversions": []}
    for unit, start, hint in (("day", today - timedelta(days=14), "Last 14 days"), ("week", metrics.bucket_start(today, "week") - timedelta(weeks=7), "Last 8 weeks"),
                              ("month", month, "Last 6 months")):
        period = Period(max(start, first or start), today)
        rows, totals = _activity_rows(period, unit, None, brief=True), metrics.activity_results(period)
        labels, titles = _time_labels(rows, period, unit)
        for key, measures in (("calls", CALLS), ("conversions", RESULTS)):
            frames[key].append({
                "key": unit, "name": UNITS[unit], "hint": hint, "labels": labels, "titles": titles,
                "values": {m: _column(rows, m) for m, _, _ in measures}, "totals": {m: totals[m] for m, _, _ in measures},
            })
    return card([
        chart("calls", "Call activity", {"main": {"series": series(CALLS), "frames": frames["calls"]}}, ["combo"], name="Calls", empty=not first),
        chart("conversions", "Sales conversions", {"main": {"series": series(RESULTS), "frames": frames["conversions"]}}, ["columns"], name="Conversions", empty=not first),
    ], label="Chart")
