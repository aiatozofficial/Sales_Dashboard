"""Plain statements about what the records show, made by fixed rules.

Nothing is predicted and no cause is claimed. A comparison needs MIN_CASES on both sides and a difference that chance
alone would rarely produce (two proportions, 95%), so a handful of records never becomes a conclusion.
"""
from math import sqrt

from django.conf import settings
from django.urls import reverse

from accounts.models import User
from leads.models import Lead

from . import metrics

MIN_CASES = 20
MIN_POINTS = 10  # percentage points; smaller differences are not worth acting on
MIN_OPEN = 10  # pending follow-ups one employee needs before the overdue share is compared


def clearly_different(part, whole, other_part, other_whole):
    if min(whole, other_whole) < 1:
        return False
    a, b, both = part / whole, other_part / other_whole, (part + other_part) / (whole + other_whole)
    spread = sqrt(both * (1 - both) * (1 / whole + 1 / other_whole))
    return 100 * abs(a - b) >= MIN_POINTS and spread > 0 and abs(a - b) / spread >= 1.96


def _share(part, whole):
    return f"{metrics.percent(part, whole):g}% ({part} of {whole})"


def _insight(good, title, data, period, link, action):
    return {"good": good, "title": title, "data": data, "period": period, "link": link, "action": action}


def _earlier(period):
    """The period before, if records cover all of it."""
    before, began = period.previous(), metrics.records_began()
    return before if before and began and before.start >= began else None


def _follow_ups(period, before, query):
    if not before:
        return
    now, then = metrics.follow_up_completion(period), metrics.follow_up_completion(before)
    due, was_due = now["done"] + now["missed"], then["done"] + then["missed"]
    if min(due, was_due) >= MIN_CASES and clearly_different(now["done"], due, then["done"], was_due):
        better = now["rate"] > then["rate"]
        yield _insight(better, f"Follow-up completion is {'higher' if better else 'lower'} than in the period before",
                       f"{_share(now['done'], due)} of the due follow-ups were completed, after {_share(then['done'], was_due)} before.",
                       f"{period}, compared with {before}", f"{reverse('panel:report', args=['followups-all'])}?{query}", "Show the follow-ups")


def _results(period, before, query):
    if not before:
        return
    now, then = metrics.results(period), metrics.results(before)
    closed, was_closed = now["converted"] + now["lost"], then["converted"] + then["lost"]
    if min(closed, was_closed) >= MIN_CASES and clearly_different(now["converted"], closed, then["converted"], was_closed):
        better = metrics.won_share(now) > metrics.won_share(then)
        yield _insight(better, f"A {'larger' if better else 'smaller'} share of the closed leads was converted than in the period before",
                       f"{_share(now['converted'], closed)} of the leads closed as converted or lost, after {_share(then['converted'], was_closed)} before.",
                       f"{period}, compared with {before}", f"{reverse('panel:analytics')}?view=trends&compare=conversions&{query}", "Show the trend")


def _sources(period, before, query):
    rows = [row for row in metrics.source_quality(period) if row["source"]]
    received, converted = sum(r["received"] for r in rows), sum(r["converted"] for r in rows)
    for row in sorted(rows, key=lambda r: -r["conversion_rate"]):
        rest, rest_converted = received - row["received"], converted - row["converted"]
        if min(row["received"], rest) < MIN_CASES or row["converted"] * rest <= rest_converted * row["received"]:
            continue
        if clearly_different(row["converted"], row["received"], rest_converted, rest):
            most = max(rows, key=lambda r: r["received"])
            note = "" if most is row else f" The largest source is {most['source']}, with {_share(most['converted'], most['received'])}."
            yield _insight(True, f"Leads from {row['source']} convert more often than those of the other sources",
                           f"{_share(row['converted'], row['received'])} converted so far, against {_share(rest_converted, rest)} for the other recorded sources.{note}",
                           f"Leads received: {period}", f"{reverse('panel:analytics')}?view=sources&{query}", "Compare the sources")


def _overdue(period, before, query):
    """Workload counts: the overdue share of somebody's pending follow-ups, beside that of everybody else together."""
    rows, names = metrics.open_follow_ups(), {user.pk: user for user in User.objects.employees()}
    pending, overdue = sum(r["pending"] for r in rows.values()), sum(r["overdue"] for r in rows.values())
    for pk, row in sorted(rows.items(), key=lambda item: -item[1]["overdue"]):
        rest, rest_overdue = pending - row["pending"], overdue - row["overdue"]
        if pk not in names or row["pending"] < MIN_OPEN or rest < MIN_CASES or row["overdue"] * rest <= rest_overdue * row["pending"]:
            continue
        if clearly_different(row["overdue"], row["pending"], rest_overdue, rest):
            yield _insight(False, f"{names[pk]} has a larger share of overdue follow-ups than the rest of the team",
                           f"{_share(row['overdue'], row['pending'])} of the pending follow-ups are overdue, against {_share(rest_overdue, rest)} for everybody else together.",
                           "Right now", f"{reverse('panel:follow_ups')}?employee={pk}&show=overdue", f"Show the {row['overdue']} overdue follow-ups")


def _stagnant(period, before, query):
    """A count, not a comparison, so it needs no minimum."""
    stagnant, held = Lead.objects.stagnant().count(), Lead.objects.open().filter(assigned_to__isnull=False).count()
    if stagnant:
        yield _insight(False, f"{stagnant} open lead{'s have' if stagnant > 1 else ' has'} had no recorded interaction for more than {settings.STAGNANT_LEAD_DAYS} days",
                       f"{_share(stagnant, held)} of the open leads with an owner. The days count from the assignment at the earliest.",
                       "Right now", f"{reverse('panel:leads')}?attention=stagnant", "Show these leads")


RULES = [_follow_ups, _results, _sources, _overdue, _stagnant]


def build(period, query):
    """query: the period as part of an address, for the links."""
    before = _earlier(period)
    return {"found": [insight for rule in RULES for insight in rule(period, before, query)], "before": before,
            "min_cases": MIN_CASES, "min_points": MIN_POINTS, "min_open": MIN_OPEN}
