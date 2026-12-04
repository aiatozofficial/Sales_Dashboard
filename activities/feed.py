"""What the team just did, newest first, for the admin pages: every interaction and every follow-up planned without one.

Ordered by when something was recorded, so a call entered an hour later still appears at the top.
"""
from dataclasses import dataclass
from datetime import datetime

from django.db.models import Exists, Max, OuterRef, Q, Subquery
from django.utils import timezone

from .models import FollowUp, LeadActivity
from .services import ACTIVITY_ICONS


@dataclass
class Update:
    key: str
    at: datetime
    icon: str
    person: object
    lead: object
    text: str
    detail: str = ""
    change: tuple = ()  # (old status, new status)
    due_at: datetime | None = None


def _planned():
    """Follow-ups planned or moved by somebody. Not those that came with an interaction or with a new owner of the lead."""
    previous = FollowUp.objects.filter(lead=OuterRef("lead"), pk__lt=OuterRef("pk")).order_by("-pk")
    with_interaction = LeadActivity.objects.filter(lead=OuterRef("lead"), performed_by=OuterRef("created_by"), next_follow_up_at=OuterRef("due_at"))
    return (
        FollowUp.objects.annotate(replaced=Subquery(previous.values("status")[:1]))
        .filter(Q(replaced=None) | ~Q(replaced=FollowUp.Status.TRANSFERRED), ~Exists(with_interaction))
    )


def team_updates(limit=12):
    updates = [
        Update(f"a{a.pk}", a.recorded_at, ACTIVITY_ICONS[a.activity_type], a.performed_by, a.lead,
               f"{a.get_activity_type_display()}: {a.get_outcome_display()}{', follow-up completed' if a.completed_follow_up_id else ''}", a.remarks,
               (a.get_previous_status_display(), a.get_new_status_display()) if a.new_status else (), a.next_follow_up_at)
        for a in LeadActivity.objects.select_related("performed_by", "lead").order_by("-recorded_at", "-pk")[:limit]
    ]
    updates += [
        Update(f"f{f.pk}", f.created_at, "calendar-plus", f.created_by, f.lead,
               "Follow-up rescheduled" if f.replaced == FollowUp.Status.RESCHEDULED else "Follow-up scheduled", f.remarks, due_at=f.due_at)
        for f in _planned().select_related("created_by", "lead").order_by("-created_at", "-pk")[:limit]
    ]
    return sorted(updates, key=lambda update: update.at, reverse=True)[:limit]


# --- What is new for one administrator --------------------------------------------


def position():
    """The last recorded rows, as "interaction-follow-up". It changes with everything the team records."""
    last = LeadActivity.objects.aggregate(n=Max("pk"))["n"], FollowUp.objects.aggregate(n=Max("pk"))["n"]
    return "-".join(str(n or 0) for n in last)


def unseen(request):
    """How much others recorded since this administrator last opened the updates, or today if they have not yet."""
    activities = LeadActivity.objects.exclude(performed_by=request.user)
    planned = _planned().exclude(created_by=request.user)
    seen = request.session.get("updates_seen")
    if seen:
        activity, follow_up = seen.split("-")
        return activities.filter(pk__gt=activity).count() + planned.filter(pk__gt=follow_up).count()
    today = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return activities.filter(recorded_at__gte=today).count() + planned.filter(created_at__gte=today).count()


def mark_seen(request):
    request.session["updates_seen"] = position()
