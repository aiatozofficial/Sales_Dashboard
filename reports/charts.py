"""Chart descriptions, handed to static/js/charts.js as JSON.

A chart holds its figures once and offers several views of them, so changing the view can never change a figure.

  chart  = title, hint, views, data, empty
  view   = key (also its name in the address), name, icon, and the part of `data` it shows
  data   = series (key, name, colour of static/css/app.css) and frames
  frame  = the labels with their values; charts over time have one frame each for days, weeks and months
  table  = the same figures as text, with a total row; None is shown as a dash, because unknown is not zero
"""
from datetime import timedelta
from urllib.parse import quote

from django.urls import reverse
from django.utils import timezone

from activities.models import CONNECTED_CALL_OUTCOMES, ActivityType, Outcome
from leads.models import STAGES, LeadStatus

from . import metrics
from .periods import Period

UNITS = {"day": "Daily", "week": "Weekly", "month": "Monthly", "quarter": "Quarterly"}
VIEWS = {  # key: (name, icon)
    "funnel": ("Funnel", "funnel"), "combo": ("Combined", "bar-chart-line"), "columns": ("Columns", "bar-chart"), "line": ("Line", "graph-up"), "area": ("Area", "graph-up-arrow"),
    "stacked": ("Stacked", "layers"), "bars": ("Bars", "bar-chart-steps"), "grouped": ("Grouped bars", "bar-chart-steps"),
    "people": ("By employee", "people"), "pie": ("Pie", "pie-chart-fill"), "ring": ("Doughnut", "pie-chart"), "table": ("Table", "table"),
}
CALLS = [("calls", "Calls attempted", "attempted"), ("connections", "Successful connections", "connected")]
RESULTS = [("qualified", "Qualified leads", "qualified"), ("converted", "Converted leads", "converted")]
LOSSES = [("lost", "Lost leads", "type-meeting"), ("invalid", "Invalid leads", "type-other")]
OUTCOMES = [("on_time", "Completed on time", "ontime"), ("late", "Completed late", "late"), ("missed", "Overdue", "overdue")]
STAGE_COLORS = {"NEW": "stage-new", "IN_PROGRESS": "stage-progress", "QUALIFIED": "stage-qualified", "CONVERTED": "stage-converted", "CLOSED": "stage-closed"}


TYPE_COLORS = {"CALL": "type-call", "WHATSAPP": "type-whatsapp", "EMAIL": "type-email", "MEETING": "type-meeting", "OTHER": "type-other"}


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


def percent_text(value):
    return None if value is None else f"{value:g}%"


# --- Over time ----------------------------------------------------------------


def units_for(period, employee=None):
    """Only the groupings that make sense: no single column, and no more columns than a screen can show."""
    today = timezone.localdate()
    start = period.start or metrics.records_began(employee) or today
    days = (min(period.end or today, today) - start).days + 1
    return [unit for unit, fits in (("day", days <= 124), ("week", days >= 8), ("month", days >= 32), ("quarter", days >= 184)) if fits]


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
        year = "" if start.year == today.year else f" {start:%Y}"
        labels.append({"month": f"{start:%b}{year}", "quarter": f"{row['start']:%b} to {natural:%b}{year}"}.get(unit, f"{start.day} {start:%b}"))
        if unit == "month" and whole:
            title = f"{start:%B %Y}"
        elif start == end:
            title = f"{start.day} {start:%b %Y}"
        else:
            title = f"{start.day} {start:%b} to {end.day} {end:%b %Y}"
        titles.append(title + (" (so far)" if so_far else ""))
    return labels, titles


def _frames(period, employee, units, rows_for, measures, columns):
    """One frame per unit. columns(rows) gives the table columns. Before the first record nothing is known: that is not zero."""
    frames, began = [], metrics.records_began(employee)
    for unit in units:
        rows = rows_for(period, unit, employee)
        labels, titles = _time_labels(rows, period, unit)
        unknown = sum(began is None or metrics.next_bucket(row["start"], unit) <= began for row in rows)

        def known(values, unknown=unknown):
            return [None] * unknown + values[unknown:]

        frames.append({
            "key": unit, "name": UNITS[unit], "labels": labels, "titles": titles,
            "values": {key: known([row[key] for row in rows]) for key, _, _ in measures}, "rows": rows,
            "table": table({"day": "Date", "week": "Week", "month": "Month", "quarter": "Quarter"}[unit], titles[::-1], [(name, known(values)[::-1]) for name, values in columns(rows)]),
        })
    return frames


def _activity_rows(period, unit, employee, only=None):
    rows = metrics.trend(period, unit, employee, only)
    # Today joins the daily charts once something has been recorded: until then nothing is known about it.
    if unit == "day" and len(rows) > 1 and rows[-1]["start"] == timezone.localdate() and not any(v for k, v in rows[-1].items() if k not in ("start", "label", "received")):
        rows.pop()
    for row in rows:
        row["share"] = metrics.percent(row["connections"], row["calls"])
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
    sums = [totals["calls"], totals["connections"], percent_text(metrics.percent(totals["connections"], totals["calls"])), totals["contacted"],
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
                      suffix="%", missing="no calls", empty=not any(totals[k] for k in ("calls", "interactions", "assigned", "follow_ups_completed"))),
    }


def result_chart(period, totals, measures, title, employee=None, source=None, key="results", views=("columns", "line", "area", "table")):
    """Leads received, or leads that moved to a result, over time."""
    def rows_for(period, unit, employee):
        return metrics.trend(period, unit, employee, only=[k for k, _, _ in measures], source=source)

    frames = _frames(period, employee, units_for(period, employee), rows_for, measures, lambda rows: [(name, _column(rows, k)) for k, name, _ in measures])
    for frame in frames:
        del frame["rows"]
        frame["table"]["totals"] = [totals[k] for k, _, _ in measures]
    return chart(key, title, {"main": {"series": series(measures), "totals": {k: totals[k] for k, _, _ in measures}, "frames": frames}}, list(views),
                 hint=str(period), empty=not any(totals[k] for k, _, _ in measures))


def follow_up_rate_chart(period, employee=None):
    """The completion rate by the time the follow-ups were due. Without any due there is no rate."""
    measures, total = [("rate", "Follow-ups completed", "late")], metrics.follow_up_completion(period, employee)

    def columns(rows):
        return [("Due", [r["done"] + r["missed"] for r in rows]), ("Completed", _column(rows, "done")), ("Completion rate", _column(rows, "rate", percent_text))]

    def rows_for(period, unit, employee):
        return [row for row in metrics.follow_up_trend(period, unit, employee) if row["start"] <= timezone.localdate()]

    frames = _frames(period, employee, units_for(period, employee), rows_for, measures, columns)
    for frame in frames:
        del frame["rows"]
        frame["table"]["totals"] = [total["done"] + total["missed"], total["done"], percent_text(total["rate"])]
    return chart("followups", "Follow-up completion rate", {"main": {"series": series(measures), "frames": frames}}, ["line", "columns", "table"],
                 hint=str(period), suffix="%", missing="none due", empty=total["rate"] is None)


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
                    ("Completed", [percent_text(metrics.percent(r["done"], r["done"] + r["missed"])) for r in rows])]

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


# --- Interactions -----------------------------------------------------------------


def _parts(names, numbers, colors, *, first, what, **extra):
    """The parts of one total, for a pie, a doughnut, bars and a table."""
    total = sum(numbers)
    return {"main": {
        "series": [{"key": "n", "name": what, "colors": colors}], "ring": {"value": f"{total:,}", "label": what.lower(), "share": True}, **extra,
        "frames": [{"key": "all", "labels": names, "values": {"n": numbers}, "table": table(
            first, names, [(what, numbers), ("Share", [percent_text(metrics.percent(n, total)) for n in numbers])], [total, percent_text(metrics.percent(total, total))])}],
    }}


def contact_chart(period, employee=None):
    """How customers were contacted."""
    counts = metrics.contact_types(period, employee)
    data = _parts([t.label for t in ActivityType], [counts[t.value] for t in ActivityType], [TYPE_COLORS[t.value] for t in ActivityType], first="Type", what="Interactions")
    return chart("contact", "Contact types", data, ["pie", "ring", "bars", "table"], hint=str(period), empty=not any(counts.values()))


def call_outcome_chart(period, employee=None):
    """What became of the phone calls. Those that reached the customer have the colour of connections."""
    counts = metrics.call_outcomes(period, employee)
    reached = set(CONNECTED_CALL_OUTCOMES)
    data = _parts([Outcome(code).label for code in counts], list(counts.values()), ["connected" if code in reached else "attempted" for code in counts], first="Result", what="Calls")
    return chart("outcomes", "Results of phone calls", data, ["bars", "table"], hint=str(period), empty=not any(counts.values()))


# --- Leads ------------------------------------------------------------------------


def lead_list(user, **query):
    """Address of the lead list with these filters."""
    base = reverse("panel:leads" if user.is_admin else "workspace:leads")
    return base + "?" + "&".join(f"{key}={value}" for key, value in query.items())


def stages(counts):
    """Number of leads in each stage, from {status: count}."""
    return [{"key": key, "name": name, "color": STAGE_COLORS[key], "count": sum(counts.get(code, 0) for code in codes)} for key, name, codes in STAGES]


def lead_status_chart(leads, user, employee=None, by_employee=None, views=None, hint="Right now", extra=None):
    """Where leads stand now. user: who is looking. employee: whose leads they are, if one person's. extra: filters for the links."""
    found = metrics.status_counts(leads)
    counts = {}
    for (_, status), n in found.items():
        counts[status] = counts.get(status, 0) + n
    total = sum(counts.values())
    extra = {key: quote(str(value)) for key, value in (extra or {}).items()}
    only = {**extra, **({"employee": employee.pk} if employee and user.is_admin else {})}
    color = {code: STAGE_COLORS[key] for key, _, codes in STAGES for code in codes}
    numbers = [counts.get(status.value, 0) for status in LeadStatus]
    names = [status.label for status in LeadStatus]
    links = [lead_list(user, status=status.value, **only) for status in LeadStatus]
    groups = stages(counts)
    data = {
        "main": {"series": [{"key": "n", "name": "Leads", "colors": [color[status] for status in LeadStatus]}], "frames": [{
            "key": "all", "labels": names, "links": links, "values": {"n": numbers},
            "table": {**table("Status", names, [("Leads", numbers), ("Share", [percent_text(metrics.percent(n, total)) for n in numbers])], [total, percent_text(metrics.percent(total, total))]), "links": links},
        }]},
        "stages": {"series": [{"key": "n", "name": "Leads", "colors": [s["color"] for s in groups]}], "ring": {"value": f"{total:,}", "label": "leads", "share": True}, "frames": [{
            "key": "all", "labels": [s["name"] for s in groups], "links": [lead_list(user, status=s["key"], **only) for s in groups], "values": {"n": [s["count"] for s in groups]},
        }]},
    }
    options = ["bars", ("pie", "stages"), ("ring", "stages"), "table"]
    if by_employee is not None:
        owners = [(person.pk, str(person)) for person in by_employee]
        if any(owner is None for owner, _ in found):
            owners.append((None, "Unassigned"))
        data["people"] = {
            "series": [{"key": s["key"], "name": s["name"], "color": s["color"]} for s in groups], "totals": {s["key"]: s["count"] for s in groups},
            "frames": [{
                "key": "all", "labels": [name for _, name in owners], "links": [lead_list(user, employee=pk or "none", **extra) for pk, _ in owners],
                "values": {key: [sum(found.get((pk, code), 0) for code in codes) for pk, _ in owners] for key, _, codes in STAGES},
            }],
        }
        options.insert(3, ("people", "people"))
    return chart("statuses", "Leads by status", data, views or options, hint=hint, empty=not total)


def brief(made, period, *views):
    """The same chart for a small card: a short hint and only these views."""
    return {**made, "hint": period.label, "views": [view for view in made["views"] if view["key"] in views]}


def rows_chart(key, title, names, measures, values, *, first, hint, links=None, colors=None, columns=None, totals=None, suffix="", views=("bars", "table")):
    """One row per name. values: {measure: numbers}. columns: the table, if it shows more than the bars."""
    shown = series(measures)
    if colors:
        shown[0] = {"key": measures[0][0], "name": measures[0][1], "colors": colors}
    columns = columns or [(name, values[k]) for k, name, _ in measures]
    made = {**table(first, names, columns, totals), **({"links": links} if links else {})}
    frame = {"key": "all", "labels": names, "values": values, "table": made, **({"links": links} if links else {})}
    return chart(key, title, {"main": {"series": shown, "frames": [frame]}}, list(views), hint=hint, suffix=suffix, empty=not any(v for numbers in values.values() for v in numbers))


def funnel_chart(period):
    """Leads received in the period, and how many of them were contacted, qualified and converted so far."""
    from urllib.parse import urlencode

    steps = metrics.funnel(period)
    names, numbers = ["Received", "Contacted", "Qualified", "Converted"], [steps[k] for k in ("received", "contacted", "qualified", "converted")]
    shares = [metrics.percent(n, steps["received"]) for n in numbers]
    step_shares = [None, *(metrics.percent(numbers[i], numbers[i - 1]) for i in range(1, len(numbers)))]
    dropoffs = [None, *(max(0, numbers[i - 1] - numbers[i]) for i in range(1, len(numbers)))]

    def link(name, **query):
        clean = {k: v for k, v in query.items() if v}
        return reverse(name) + (f"?{urlencode(clean)}" if clean else "")

    start = period.start.isoformat() if period.start else ""
    end = period.end.isoformat() if period.end else ""
    activity_query = {"period": "custom", "start": start, "end": end} if start or end else {}
    links = [
        link("panel:leads", created_from=start, created_to=end),
        link("panel:activity", **activity_query),
        link("panel:leads", became="QUALIFIED", since=start, until=end),
        link("panel:leads", became="CONVERTED", since=start, until=end),
    ]
    data = {"main": {"series": [{"key": "n", "name": "Leads", "colors": ["stage-new", "stage-progress", "stage-qualified", "stage-converted"]}], "frames": [{
        "key": "all", "labels": names, "links": links, "values": {"n": numbers}, "notes": [percent_text(share) for share in shares],
        "steps": [percent_text(share) for share in step_shares], "dropoffs": dropoffs,
        "table": {**table("Step", names, [
            ("Leads", numbers),
            ("Of those received", [percent_text(share) for share in shares]),
            ("From previous step", [percent_text(share) for share in step_shares]),
        ]), "links": links},
    }]}}
    return chart("funnel", "Sales funnel", data, ["funnel", "bars", "table"], hint=f"Leads received: {str(period).lower() if period.start is None else period}", empty=not steps["received"])


def source_chart(period, most=8):
    """Where the leads received in the period came from."""
    rows = metrics.lead_sources(period)
    named = [row for row in rows if row[0]]
    shown, rest = (named, []) if len(named) <= most else (named[:most - 1], named[most - 1:])
    if rest:
        shown.append((f"{len(rest)} other sources", sum(r[1] for r in rest), sum(r[2] for r in rest)))
    shown += [("Not recorded", n, won) for source, n, won in rows if not source]
    names, received, converted = [r[0] for r in shown], [r[1] for r in shown], [r[2] for r in shown]
    data = {"main": {
        "series": [{"key": "received", "name": "Leads received", "color": "stage-progress"}, {"key": "converted", "name": "Converted so far", "color": "converted"}],
        "totals": {"received": sum(received), "converted": sum(converted)},
        "frames": [{"key": "all", "labels": names, "values": {"received": received, "converted": converted}, "table": table(
            "Source", names, [("Received", received), ("Converted", converted), ("Conversion", [percent_text(metrics.percent(c, n)) for n, c in zip(received, converted)])],
            [sum(received), sum(converted), percent_text(metrics.percent(sum(converted), sum(received)))])}],
    }}
    return chart("sources", "Lead sources", data, ["grouped", "table"], hint=str(period), empty=not rows)


# --- Employees ----------------------------------------------------------------------

# key: (name in the choice, colour, measure it can be shown beside, figures of right now)
COMPARE = {
    "calls": ("Calls attempted", "attempted", "connections", False),
    "connections": ("Successful connections", "connected", "calls", False),
    "qualified": ("Qualified leads", "qualified", "converted", False),
    "converted": ("Converted leads", "converted", "qualified", False),
    "conversion_rate": ("Conversion rate", "converted", None, False),
    "follow_ups_completed": ("Follow-ups completed", "late", "overdue", False),
    "follow_up_rate": ("Follow-up completion rate", "late", None, False),
    "overdue": ("Overdue follow-ups now", "overdue", "follow_ups_completed", True),
    "active_leads": ("Active leads now", "stage-progress", None, True),
}
ORDER = ["calls", "connections", "qualified", "converted", "follow_ups_completed", "overdue"]


def employee_charts(rows, period):
    """One chart per measure, with the employees from highest to lowest. The table is part of the page."""
    result = []
    for key, (name, color, partner, now) in COMPARE.items():
        percentage = key.endswith("_rate")
        people = [row for row in rows if row.get(key) is not None]  # without assigned leads or due follow-ups there is no rate
        if percentage and not people:
            continue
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


def team_card(rows, period, most=8):
    """The employee comparison of the overview: the first few, with bars and table views."""
    made = employee_charts(rows, period)
    for item in made:
        item["hint"] = item["hint"] if item["hint"] == "Right now" else period.label
        percentage = item["key"].endswith("_rate")
        for part in item["data"].values():
            keys = [s["key"] for s in part["series"]]
            for frame in part["frames"]:
                frame.update(labels=frame["labels"][:most], links=frame["links"][:most], values={key: values[:most] for key, values in frame["values"].items()})
                frame["table"] = {
                    **table("Employee", frame["labels"], [(COMPARE[k][0], [percent_text(v) if percentage else v for v in frame["values"][k]]) for k in keys]),
                    "links": frame["links"],
                }
    return card(made, choose="Compare")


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
        rows, totals = _activity_rows(period, unit, None, only=["calls", "qualified"]), metrics.activity_results(period)
        labels, titles = _time_labels(rows, period, unit)
        first_col = {"day": "Date", "week": "Week", "month": "Month"}[unit]
        for key, measures in (("calls", CALLS), ("conversions", RESULTS)):
            columns = [(name, _column(rows, m)[::-1]) for m, name, _ in measures]
            foot = [totals[m] for m, _, _ in measures]
            if key == "calls":
                columns.append(("Share connected", _column(rows, "share", percent_text)[::-1]))
                foot.append(percent_text(metrics.percent(totals["connections"], totals["calls"])))
            frames[key].append({
                "key": unit, "name": UNITS[unit], "hint": hint, "labels": labels, "titles": titles,
                "values": {m: _column(rows, m) for m, _, _ in measures},
                "totals": {m: totals[m] for m, _, _ in measures},
                "table": table(first_col, titles[::-1], columns, foot),
            })
    return card([
        chart("calls", "Call activity", {"main": {"series": series(CALLS), "frames": frames["calls"]}}, ["combo", "line", "area", "table"], name="Calls", empty=not first),
        chart("conversions", "Sales conversions", {"main": {"series": series(RESULTS), "frames": frames["conversions"]}}, ["columns", "line", "area", "table"], name="Conversions", empty=not first),
    ], label="Chart")
