"""Every performance figure in the application is calculated here, so all screens agree.

Definitions
  assigned            leads given to the employee in the period
  calls               phone calls logged, whether or not they were answered
  connections         phone calls in which the customer was reached
  contacted           different leads with at least one logged interaction of any type
  qualified           leads that moved to Qualified in the period, credited to the lead's owner
  converted           leads that moved to Converted in the period and are still Converted
  conversion_rate     of the leads assigned in the period, the share the employee has converted
  pending / overdue / total_leads / active_leads
                      the situation right now; these don't depend on the period
"""
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count, Exists, F, OuterRef, Q
from django.db.models.functions import TruncDate, TruncMonth, TruncWeek
from django.utils import timezone

from accounts.models import User
from activities.models import CONNECTED_CALL_OUTCOMES, ActivityType, FollowUp, LeadActivity
from leads.models import CLOSED_STATUSES, Lead, LeadAssignment, LeadStatus

IS_CALL = Q(activity_type=ActivityType.CALL)
IS_CONNECTION = IS_CALL & Q(outcome__in=CONNECTED_CALL_OUTCOMES)
BECAME_QUALIFIED = Q(new_status=LeadStatus.QUALIFIED)
BECAME_CONVERTED = Q(new_status=LeadStatus.CONVERTED, lead__status=LeadStatus.CONVERTED)

COLUMNS = {
    "assigned": "Leads assigned", "total_leads": "Leads held now", "active_leads": "Active leads now",
    "calls": "Calls attempted", "connections": "Successful connections", "connect_rate": "Connection rate %",
    "interactions": "All interactions", "contacted": "Leads contacted",
    "follow_ups_completed": "Follow-ups completed", "pending": "Pending follow-ups now", "overdue": "Overdue follow-ups now",
    "qualified": "Qualified", "converted": "Converted", "conversion_rate": "Conversion rate %",
}


def percent(part, whole):
    return round(100 * part / whole, 1) if whole else 0.0


def _activity_counts():
    return {
        "calls": Count("pk", filter=IS_CALL),
        "connections": Count("pk", filter=IS_CONNECTION),
        "interactions": Count("pk"),
        "contacted": Count("lead", distinct=True),
    }


def _result_counts():
    return {
        "qualified": Count("lead", distinct=True, filter=BECAME_QUALIFIED),
        "converted": Count("lead", distinct=True, filter=BECAME_CONVERTED),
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
    return dict.fromkeys([*COLUMNS, "cohort_converted"], 0)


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


def status_breakdown(leads):
    """How many of these leads are in each status right now, including empty statuses."""
    counts = dict(leads.order_by().values_list("status").annotate(Count("pk")))
    return [{"status": s.value, "label": s.label, "count": counts.get(s.value, 0)} for s in LeadStatus]


def activity_totals(activities):
    """Calls, connections, interactions and leads contacted in any set of activities."""
    return activities.order_by().aggregate(**_activity_counts())


def follow_up_note(completion):
    due = completion["done"] + completion["missed"]
    return f"{completion['rate']}% of {due} due" if due else ""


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


def trend(period, unit, employee=None):
    """Activity per day, week or month, with empty buckets filled in. Oldest first."""
    rows = defaultdict(lambda: dict.fromkeys(
        ["assigned", "calls", "connections", "interactions", "contacted", "follow_ups_completed", "qualified", "converted"], 0
    ))

    def merge(queryset, date_field, annotations):
        found = queryset.filter(period.q(date_field)).order_by().annotate(bucket=TRUNCATE[unit](date_field))
        for row in found.values("bucket").annotate(**annotations):
            bucket = row.pop("bucket")
            rows[bucket.date() if hasattr(bucket, "date") else bucket].update(row)

    def owned(queryset, field):
        return queryset.filter(**{field: employee}) if employee else queryset

    merge(owned(LeadAssignment.objects, "employee"), "assigned_at", {"assigned": Count("lead", distinct=True)})
    merge(owned(LeadActivity.objects, "performed_by"), "interaction_at", _activity_counts())
    merge(owned(LeadActivity.objects, "lead_owner"), "interaction_at", _result_counts())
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


def follow_up_completion(period, employee=None):
    """What became of the follow-ups that fell due in the period (up to now)."""
    due = FollowUp.objects.filter(period.q("due_at"))
    if employee:
        due = due.filter(employee=employee)
    now = timezone.now()
    done = Q(status=FollowUp.Status.COMPLETED)
    counts = due.aggregate(
        on_time=Count("pk", filter=done & Q(closed_at__date__lte=F("due_at__date"))),
        done=Count("pk", filter=done),
        missed=Count("pk", filter=Q(status=FollowUp.Status.PENDING, due_at__lt=now)),
    )
    counts["late"] = counts["done"] - counts["on_time"]
    counts["rate"] = percent(counts["done"], counts["done"] + counts["missed"])
    return counts
