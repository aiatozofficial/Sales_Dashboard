"""Every performance figure in the application is calculated here, so all screens agree.

Definitions
  assigned            leads given to the employee in the period
  calls               phone calls logged, whether or not they were answered
  connections         phone calls in which the customer was reached
  contacted           different leads with at least one logged interaction of any type
  qualified           leads that moved to Qualified in the period, credited to the lead's owner
  converted           leads that moved to Converted in the period and are still Converted
  conversion_rate     of the leads assigned in the period, the share the employee has converted
  connected_leads     different leads reached by phone (connections counts the calls)
  lost                leads that moved to Lost or Not Interested in the period and are still there, credited to the owner
  invalid             the same for Invalid
  first response      from the assignment to the first interaction its present owner recorded, in clock hours;
                      only leads still held, so after a reassignment the time of the new owner starts again
  pending / overdue / total_leads / active_leads
                      the situation right now; these don't depend on the period
"""
from collections import defaultdict
from datetime import timedelta
from statistics import median

from django.db.models import Count, Exists, F, Min, OuterRef, Q
from django.db.models.functions import TruncDate, TruncMonth, TruncWeek
from django.utils import timezone

from accounts.models import User
from activities.models import CONNECTED_CALL_OUTCOMES, OUTCOMES_BY_TYPE, ActivityType, FollowUp, LeadActivity
from leads.models import CLOSED_STATUSES, Lead, LeadAssignment, LeadStatus

IS_CALL = Q(activity_type=ActivityType.CALL)
IS_CONNECTION = IS_CALL & Q(outcome__in=CONNECTED_CALL_OUTCOMES)
BECAME_QUALIFIED = Q(new_status=LeadStatus.QUALIFIED)
BECAME_CONVERTED = Q(new_status=LeadStatus.CONVERTED, lead__status=LeadStatus.CONVERTED)

LOST_STATUSES = [LeadStatus.LOST, LeadStatus.NOT_INTERESTED]
BECAME_LOST = Q(new_status__in=LOST_STATUSES, lead__status__in=LOST_STATUSES)
BECAME_INVALID = Q(new_status=LeadStatus.INVALID, lead__status=LeadStatus.INVALID)

COLUMNS = {
    "assigned": "Leads assigned", "total_leads": "Leads held now", "active_leads": "Active leads now",
    "calls": "Calls attempted", "connections": "Successful connections", "connect_rate": "Connection rate %",
    "interactions": "All interactions", "contacted": "Leads contacted",
    "follow_ups_completed": "Follow-ups completed", "pending": "Pending follow-ups now", "overdue": "Overdue follow-ups now",
    "qualified": "Qualified", "converted": "Converted", "conversion_rate": "Conversion rate %",
}


def percent(part, whole):
    """A share of nothing is unknown (None), not 0%."""
    return round(100 * part / whole, 1) if whole else None


def _activity_counts():
    return {
        "calls": Count("pk", filter=IS_CALL),
        "connections": Count("pk", filter=IS_CONNECTION),
        "interactions": Count("pk"),
        "contacted": Count("lead", distinct=True),
        "connected_leads": Count("lead", distinct=True, filter=IS_CONNECTION),
    }


def _result_counts():
    return {
        "qualified": Count("lead", distinct=True, filter=BECAME_QUALIFIED),
        "converted": Count("lead", distinct=True, filter=BECAME_CONVERTED),
        "lost": Count("lead", distinct=True, filter=BECAME_LOST),
        "invalid": Count("lead", distinct=True, filter=BECAME_INVALID),
    }


def _follow_up_counts(period):
    pending = Q(status=FollowUp.Status.PENDING)
    return {
        "follow_ups_completed": Count("pk", filter=Q(status=FollowUp.Status.COMPLETED) & period.q("closed_at")),
        "pending": Count("pk", filter=pending),
        "overdue": Count("pk", filter=pending & Q(due_at__lt=timezone.now())),
    }


def _lead_counts():
    return {"total_leads": Count("pk"), "active_leads": Count("pk", filter=~Q(status__in=CLOSED_STATUSES))}


def _assignment_counts(by_owner):
    won = LeadActivity.objects.filter(
        lead=OuterRef("lead"), new_status=LeadStatus.CONVERTED, lead__status=LeadStatus.CONVERTED
    )
    if by_owner:
        won = won.filter(lead_owner=OuterRef("employee"))
    return {
        "assigned": Count("lead", distinct=True),
        "cohort_converted": Count("lead", distinct=True, filter=Q(Exists(won))),
    }


def _finish(row):
    row["connect_rate"] = percent(row["connections"], row["calls"])
    row["conversion_rate"] = percent(row["cohort_converted"], row["assigned"])
    return row


def _empty():
    return dict.fromkeys([*COLUMNS, "cohort_converted", "connected_leads", "lost", "invalid"], 0)


def employee_metrics(period, employees=None):
    """One dict per employee, including inactive ones, ordered by name."""
    if employees is None:
        employees = User.objects.employees()
    employees = list(employees.select_related("profile"))
    ids = [user.pk for user in employees]
    rows = {user.pk: {**_empty(), "employee": user} for user in employees}

    def merge(queryset, key, annotations):
        queryset = queryset.filter(**{f"{key}__in": ids}).order_by().values(key).annotate(**annotations)
        for found in queryset:
            rows[found.pop(key)].update(found)

    merge(LeadAssignment.objects.filter(period.q("assigned_at")), "employee", _assignment_counts(by_owner=True))
    merge(Lead.objects.all(), "assigned_to", _lead_counts())
    activities = LeadActivity.objects.filter(period.q("interaction_at"))
    merge(activities, "performed_by", _activity_counts())
    merge(activities, "lead_owner", _result_counts())
    merge(FollowUp.objects.all(), "employee", _follow_up_counts(period))
    return [_finish(row) for row in rows.values()]


def one_employee_metrics(user, period):
    return employee_metrics(period, User.objects.filter(pk=user.pk))[0]


def team_metrics(period):
    """Totals for the whole company. Not a sum of the employees: shared leads are counted once."""
    row = _empty()
    activities = LeadActivity.objects.filter(period.q("interaction_at"))
    row.update(LeadAssignment.objects.filter(period.q("assigned_at")).aggregate(**_assignment_counts(by_owner=False)))
    row.update(Lead.objects.filter(assigned_to__isnull=False).aggregate(**_lead_counts()))
    row.update(activities.aggregate(**_activity_counts(), **_result_counts()))
    row.update(FollowUp.objects.aggregate(**_follow_up_counts(period)))
    return _finish(row)


def pipeline(period, leads=None):
    """Leads received in the period, by where they stand now."""
    leads = (Lead.objects.all() if leads is None else leads).filter(period.q("created_at"))
    counts = leads.aggregate(
        received=Count("pk"), assigned=Count("pk", filter=Q(assigned_to__isnull=False)),
        in_follow_up=Count("pk", filter=Exists(FollowUp.objects.pending().filter(lead=OuterRef("pk")))),
        **{status.value: Count("pk", filter=Q(status=status)) for status in LeadStatus},
    )
    statuses = [(status.label, counts[status.value]) for status in LeadStatus]
    return {
        "received": counts["received"], "assigned": counts["assigned"],
        "unassigned": counts["received"] - counts["assigned"], "in_follow_up": counts["in_follow_up"],
        "new": counts["NEW"], "interested": counts["INTERESTED"], "qualified": counts["QUALIFIED"],
        "converted": counts["CONVERTED"], "conversion_rate": percent(counts["CONVERTED"], counts["received"]),
        "statuses": statuses,
    }


def held_leads(user):
    """Current status counts of the leads an employee holds."""
    counts = dict(Lead.objects.filter(assigned_to=user).order_by().values_list("status").annotate(Count("pk")))
    return {
        "total": sum(counts.values()), "by_status": {status.value: counts.get(status.value, 0) for status in LeadStatus},
        "statuses": [(status.label, counts.get(status.value, 0)) for status in LeadStatus],
    }


def activity_results(period):
    """Only the calls and results of the whole team."""
    return LeadActivity.objects.filter(period.q("interaction_at")).aggregate(**_activity_counts(), **_result_counts())


def activity_totals(activities):
    """Calls, connections, interactions and leads contacted in any set of activities."""
    return activities.order_by().aggregate(**_activity_counts())


def follow_up_note(completion):
    due = completion["done"] + completion["missed"]
    return f"{completion['done']} of {due} due ({completion['rate']}%)" if due else ""


def status_counts(leads):
    """{(owner, status): number of leads} right now. Leads without an owner have None."""
    return {(owner, status): n for owner, status, n in leads.order_by().values_list("assigned_to", "status").annotate(Count("pk"))}


def first_activity_day(employee=None):
    """The day records begin. Charts don't start earlier, because nothing is known about the time before."""
    activities = LeadActivity.objects.filter(performed_by=employee) if employee else LeadActivity.objects
    first = activities.aggregate(first=Min("interaction_at"))["first"]
    return timezone.localdate(first) if first else None


def contact_types(period, employee=None):
    """{type: interactions logged in the period}, with every type."""
    found = _logged(period, employee).order_by().values_list("activity_type").annotate(Count("pk"))
    return {**dict.fromkeys(ActivityType.values, 0), **dict(found)}


def call_outcomes(period, employee=None):
    """{outcome: phone calls}, with every outcome a call can have."""
    found = _logged(period, employee).filter(IS_CALL).order_by().values_list("outcome").annotate(Count("pk"))
    return {**dict.fromkeys([o.value for o in OUTCOMES_BY_TYPE[ActivityType.CALL]], 0), **dict(found)}


def _logged(period, employee):
    activities = LeadActivity.objects.filter(period.q("interaction_at"))
    return activities.filter(performed_by=employee) if employee else activities


def funnel(period):
    """How far the leads received in the period have come until now. Every step is part of the one before it."""
    history = LeadActivity.objects.filter(lead=OuterRef("pk"))
    return Lead.objects.filter(period.q("created_at")).aggregate(
        received=Count("pk"),
        contacted=Count("pk", filter=Exists(history)),
        qualified=Count("pk", filter=Exists(history.filter(BECAME_QUALIFIED)) | Exists(history.filter(BECAME_CONVERTED))),
        converted=Count("pk", filter=Exists(history.filter(BECAME_CONVERTED))),
    )


def lead_sources(period):
    """[(source, leads received, of which converted now)], the largest first. Leads without a source come last, as ""."""
    rows = Lead.objects.filter(period.q("created_at")).order_by().values_list("source").annotate(
        received=Count("pk"), won=Count("pk", filter=Q(status=LeadStatus.CONVERTED)))
    return sorted(rows, key=lambda row: (not row[0], -row[1], row[0]))


# --- Employee productivity --------------------------------------------------


def first_responses(period, employee=None):
    """{owner: {median in seconds, responded, held}} of the leads assigned in the period and still held. None is the whole team."""
    leads = Lead.objects.filter(assigned_to=employee) if employee else Lead.objects.filter(assigned_to__isnull=False)
    times, held = defaultdict(list), defaultdict(int)
    rows = leads.with_first_response().filter(period.q("held_since"), held_since__isnull=False).order_by()
    for owner, since, first in rows.values_list("assigned_to", "held_since", "first_recorded"):
        for key in (owner, None):
            held[key] += 1
            if first:
                times[key].append((first - since).total_seconds())
    return {key: {"median": median(times[key]) if times[key] else None, "responded": len(times[key]), "held": held[key]} for key in held}


NO_RESPONSES = {"median": None, "responded": 0, "held": 0}


def neglected_leads(employee):
    """Right now: open leads without a first contact, and stagnant ones. A lead can be both."""
    leads = Lead.objects.filter(assigned_to=employee)
    return {"no_contact": leads.without_first_contact().count(), "stagnant": leads.stagnant().count()}


def follow_up_history(period, employee=None):
    """Every follow-up due in the period by its present state. The states add up to total.

    A rescheduled follow-up leaves the completion rate, so those rescheduled only after their time are counted as well.
    """
    status = FollowUp.Status
    counts = _due_in(period, employee).aggregate(
        total=Count("pk"), not_due=Count("pk", filter=Q(status=status.PENDING, due_at__gte=timezone.now())),
        **{name: Count("pk", filter=Q(status=name.upper())) for name in ("rescheduled", "transferred", "cancelled")},
        rescheduled_late=Count("pk", filter=Q(status=status.RESCHEDULED, closed_at__gt=F("due_at"))), **_outcome_counts(),
    )
    return _with_rate(counts)


MIN_INTERVALS = 5


def interaction_interval(period, employee):
    """Median time between one interaction and the next on the same day: {median in seconds or None, count}."""
    times = [timezone.localtime(t) for t in _logged(period, employee).order_by("interaction_at").values_list("interaction_at", flat=True)]
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:]) if a.date() == b.date()]
    return {"median": median(gaps) if len(gaps) >= MIN_INTERVALS else None, "count": len(gaps)}


def conversion_by_source(period, employee=None):
    """{source: {assigned, cohort_converted, conversion_rate}} of the leads assigned in the period. "" is not recorded."""
    given = LeadAssignment.objects.filter(period.q("assigned_at"))
    if employee:
        given = given.filter(employee=employee)
    rows = given.order_by().values("lead__source").annotate(**_assignment_counts(by_owner=True))
    return {row["lead__source"]: {**row, "conversion_rate": percent(row["cohort_converted"], row["assigned"])} for row in rows}


def records_began(employee):
    """The first day on which something is known about an employee's work."""
    first = LeadAssignment.objects.filter(employee=employee).aggregate(first=Min("assigned_at"))["first"]
    days = [day for day in (first and timezone.localdate(first), first_activity_day(employee)) if day]
    return min(days, default=None)


# --- Trends ---------------------------------------------------------------

TRUNCATE = {"day": TruncDate, "week": TruncWeek, "month": TruncMonth}


def bucket_start(day, unit):
    if unit == "week":
        return day - timedelta(days=day.weekday())
    return day.replace(day=1) if unit == "month" else day


def next_bucket(day, unit):
    if unit == "month":
        return (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return day + timedelta(days=7 if unit == "week" else 1)


def bucket_label(day, unit):
    return f"{day:%b %Y}" if unit == "month" else f"{day:%d %b %Y}"


def automatic_unit(period):
    if period.start is None:
        return "month"
    days = ((period.end or timezone.localdate()) - period.start).days
    return "day" if days <= 45 else "week" if days <= 200 else "month"


def trend(period, unit, employee=None, brief=False):
    """Activity per day, week or month, with empty buckets filled in. Oldest first. brief: only calls and results."""
    rows = defaultdict(lambda: dict.fromkeys(
        ["assigned", "calls", "connections", "interactions", "contacted", "follow_ups_completed", "qualified", "converted",
         "connected_leads", "lost", "invalid"], 0
    ))

    def merge(queryset, date_field, annotations):
        found = queryset.filter(period.q(date_field)).order_by().annotate(bucket=TRUNCATE[unit](date_field))
        for row in found.values("bucket").annotate(**annotations):
            bucket = row.pop("bucket")
            rows[bucket.date() if hasattr(bucket, "date") else bucket].update(row)

    def owned(queryset, field):
        return queryset.filter(**{field: employee}) if employee else queryset

    merge(owned(LeadActivity.objects, "performed_by"), "interaction_at", _activity_counts())
    merge(owned(LeadActivity.objects, "lead_owner"), "interaction_at", _result_counts())
    if not brief:
        merge(owned(LeadAssignment.objects, "employee"), "assigned_at", {"assigned": Count("lead", distinct=True)})
        merge(owned(FollowUp.objects.completed(), "employee"), "closed_at", {"follow_ups_completed": Count("pk")})

    if period.start is None and not rows:
        return []
    today = timezone.localdate()
    first = bucket_start(period.start or min(rows), unit)
    last = min(period.end or today, today)
    result, day = [], first
    while day <= last:
        result.append({"start": day, "label": bucket_label(day, unit), **rows[day]})
        day = next_bucket(day, unit)
    return result


# --- What became of the follow-ups ------------------------------------------


def _outcome_counts():
    done = Q(status=FollowUp.Status.COMPLETED)
    return {
        "on_time": Count("pk", filter=done & Q(closed_at__date__lte=F("due_at__date"))),
        "done": Count("pk", filter=done),
        "missed": Count("pk", filter=Q(status=FollowUp.Status.PENDING, due_at__lt=timezone.now())),
    }


def _with_rate(counts):
    counts["late"] = counts["done"] - counts["on_time"]
    counts["rate"] = percent(counts["done"], counts["done"] + counts["missed"])
    return counts


def _due_in(period, employee=None):
    due = FollowUp.objects.filter(period.q("due_at"))
    return due.filter(employee=employee) if employee else due


def follow_ups_not_due(employee=None):
    """Pending follow-ups whose time has not come yet."""
    pending = FollowUp.objects.pending().filter(due_at__gte=timezone.now())
    return (pending.filter(employee=employee) if employee else pending).count()


def follow_up_completion(period, employee=None):
    """What became of the follow-ups that fell due in the period (up to now)."""
    return _with_rate(_due_in(period, employee).aggregate(**_outcome_counts()))


def follow_up_completion_by_employee(period):
    """The same for each employee: {employee pk: counts}."""
    rows = _due_in(period).order_by().values("employee").annotate(**_outcome_counts())
    return {row.pop("employee"): _with_rate(row) for row in rows}


def follow_up_trend(period, unit, employee=None):
    """The same per day, week or month in which the follow-ups were due. Oldest first, empty ones filled in."""
    found = {}
    for row in _due_in(period, employee).order_by().annotate(bucket=TRUNCATE[unit]("due_at")).values("bucket").annotate(**_outcome_counts()):
        bucket = row.pop("bucket")
        if row["done"] or row["missed"]:
            found[bucket.date() if hasattr(bucket, "date") else bucket] = row
    if not found:
        return []
    today = timezone.localdate()
    day, last = bucket_start(period.start, unit) if period.start else min(found), max(min(period.end or today, today), *found)
    rows = []
    while day <= last:
        rows.append({"start": day, **_with_rate(found.get(day) or {"on_time": 0, "done": 0, "missed": 0})})
        day = next_bucket(day, unit)
    return rows
