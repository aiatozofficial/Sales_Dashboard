"""Chart descriptions handed to static/js/charts.js as JSON.

Colour slots: 1 blue, 2 orange, 3 aqua. Slots are tied to a measure, not to a position:
calls and totals are 1, connections and results are 2.
"""


def chart(kind, title, labels, series, *, hint="", stacked=False, horizontal=False):
    return {
        "kind": kind, "title": title, "hint": hint, "labels": labels, "stacked": stacked, "horizontal": horizontal,
        "series": [{"name": name, "values": values, "slot": slot} for name, values, slot in series],
        "empty": not any(any(values) for _, values, _ in series),
    }


def status_chart(statuses, hint=""):
    return chart("bar", "Leads by status", [s for s, _ in statuses], [("Leads", [n for _, n in statuses], 1)],
                 horizontal=True, hint=hint)


def activity_trend(rows, unit):
    return chart("line", "Sales activity", [r["label"] for r in rows],
                 [("Calls attempted", [r["calls"] for r in rows], 1), ("Successful connections", [r["connections"] for r in rows], 2)],
                 hint=f"Per {unit}")


def results_trend(rows, unit):
    return chart("line", "Results", [r["label"] for r in rows],
                 [("Qualified", [r["qualified"] for r in rows], 1), ("Converted", [r["converted"] for r in rows], 2)],
                 hint=f"Leads qualified and converted per {unit}")


def follow_up_chart(counts):
    return chart("bar", "Follow-up completion", ["Completed on the day", "Completed late", "Overdue"],
                 [("Follow-ups", [counts["on_time"], counts["late"], counts["missed"]], 1)], horizontal=True,
                 hint=f"{counts['rate']}% of follow-ups due in this period were completed")


def employee_charts(rows):
    names = [r["employee"].full_name for r in rows]

    def values(key):
        return [r[key] for r in rows]

    return {
        "allocation": chart("bar", "Leads held by employee", names, [("Active leads", values("active_leads"), 1)],
                            horizontal=True, hint="Open leads right now"),
        "calls": chart("bar", "Calls by employee", names,
                       [("Calls attempted", values("calls"), 1), ("Successful connections", values("connections"), 2)], horizontal=True),
        "conversion": chart("bar", "Converted leads by employee", names, [("Converted", values("converted"), 1)],
                            horizontal=True, hint="Leads converted in this period"),
    }
