"""Recording interactions and follow-ups. A lead's status changes only through log_activity."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import record
from leads.models import CLOSED_STATUSES, Lead, LeadStatus

from .models import CONNECTED_CALL_OUTCOMES, REACHED_OUTCOMES, ActivityType, FollowUp, LeadActivity, Outcome


def _lock_lead(lead_id, user):
    """Lock the lead and re-check access, in case it was reassigned after the page was opened."""
    lead = Lead.objects.select_for_update().filter(pk=lead_id).first()
    if lead is None or not (user.is_admin or (user.is_employee and lead.assigned_to_id == user.pk)):
        raise PermissionDenied
    return lead


def _close(follow_up, status, user, remarks=""):
    follow_up.status = status
    follow_up.closed_at = timezone.now()
    follow_up.closed_by = user
    follow_up.closing_remarks = remarks
    follow_up.save(update_fields=["status", "closed_at", "closed_by", "closing_remarks"])


def _schedule(lead, due_at, user, remarks=""):
    if lead.assigned_to_id is None:
        raise ValidationError("Assign the lead to an employee before scheduling a follow-up.")
    if lead.status in CLOSED_STATUSES:
        raise ValidationError("This lead is closed, so a follow-up can't be scheduled.")
    if due_at <= timezone.now():
        raise ValidationError("Choose a follow-up time in the future.")
    current = lead.follow_ups.pending().first()
    if current:
        _close(current, FollowUp.Status.RESCHEDULED, user, remarks)
    return FollowUp.objects.create(
        lead=lead, employee_id=lead.assigned_to_id, due_at=due_at, remarks=remarks, created_by=user
    )


@transaction.atomic
def schedule_follow_up(lead_id, *, user, due_at, remarks=""):
    """Schedule a follow-up, replacing (and keeping the history of) any pending one."""
    return _schedule(_lock_lead(lead_id, user), due_at, user, remarks)


@transaction.atomic
def log_activity(
    lead_id, *, user, activity_type, outcome, interaction_at, remarks,
    new_status="", next_follow_up_at=None, complete_follow_up=False,
):
    lead = _lock_lead(lead_id, user)
    previous = lead.status
    status = new_status or previous
    if previous == LeadStatus.NEW and status == LeadStatus.NEW:
        # A lead that has been worked is no longer new.
        if outcome in REACHED_OUTCOMES:
            status = LeadStatus.CONNECTED
        elif activity_type == ActivityType.CALL:
            status = LeadStatus.CALL_ATTEMPTED

    pending = lead.follow_ups.pending().first()
    closing = status in CLOSED_STATUSES
    if closing and next_follow_up_at:
        raise ValidationError("A closed lead can't have a next follow-up.")
    will_remain = pending and not complete_follow_up
    if status == LeadStatus.FOLLOW_UP and not next_follow_up_at and not will_remain:
        raise ValidationError("“Follow-up Required” needs a next follow-up date and time.")

    completed = None
    if pending and complete_follow_up:
        _close(pending, FollowUp.Status.COMPLETED, user, remarks)
        completed = pending
    elif pending and closing:
        _close(pending, FollowUp.Status.CANCELLED, user, f"Lead closed as {LeadStatus(status).label}")

    if status != previous:
        lead.status = status
    lead.save(update_fields=["status", "updated_at"])
    activity = LeadActivity.objects.create(
        lead=lead, performed_by=user, lead_owner_id=lead.assigned_to_id, activity_type=activity_type,
        outcome=outcome, interaction_at=interaction_at, remarks=remarks,
        previous_status=previous if status != previous else "", new_status=status if status != previous else "",
        next_follow_up_at=next_follow_up_at, completed_follow_up=completed,
    )
    if next_follow_up_at:
        _schedule(lead, next_follow_up_at, user, remarks)
    return activity


# Why a lead needs no more work. Converted is a result of a conversation, so it is logged with one.
CLOSE_REASONS = [LeadStatus.INVALID, LeadStatus.NOT_INTERESTED, LeadStatus.LOST]


@transaction.atomic
def close_lead(lead_id, *, user, reason, remarks=""):
    """End the work on a lead without an interaction: no call is counted and a pending follow-up is cancelled."""
    if reason not in CLOSE_REASONS:
        raise ValidationError("Choose why the lead is closed.")
    if _lock_lead(lead_id, user).status in CLOSED_STATUSES:
        raise ValidationError("This lead is already closed.")
    return log_activity(lead_id, user=user, activity_type=ActivityType.OTHER, outcome=Outcome.CLOSED,
                        interaction_at=timezone.now(), remarks=remarks, new_status=reason)


@transaction.atomic
def edit_remarks(activity_id, *, lead_id, user, remarks, request=None):
    """Correct the remarks of an interaction in place. Nothing else changes; the audit log keeps the old wording."""
    lead = _lock_lead(lead_id, user)
    activity = lead.activities.filter(pk=activity_id).first()
    if activity is None or not (user.is_admin or activity.performed_by_id == user.pk):
        raise PermissionDenied
    old = activity.remarks
    if remarks == old:
        return False
    lead.activities.filter(pk=activity.pk).update(remarks=remarks, remarks_edited_at=timezone.now())
    if old:
        # log_activity copied the remarks to the follow-ups it planned and closed.
        lead.follow_ups.filter(remarks=old, due_at=activity.next_follow_up_at).update(remarks=remarks)
        around = (activity.recorded_at - timedelta(minutes=1), activity.recorded_at + timedelta(minutes=1))
        lead.follow_ups.filter(closing_remarks=old, closed_by=activity.performed_by_id, closed_at__range=around).update(closing_remarks=remarks)
    record(user, "lead.remarks_edited", lead, f"Edited the remarks of an interaction with {lead}",
           metadata={"changes": {"Remarks": [old, remarks]}}, request=request)
    return True


@dataclass
class TimelineEvent:
    at: datetime
    kind: str  # created, assigned, unassigned, activity, follow_up, follow_up_closed
    icon: str
    title: str
    actor: object = None
    body: str = ""
    activity: LeadActivity | None = None


ACTIVITY_ICONS = {
    ActivityType.CALL: "telephone", ActivityType.WHATSAPP: "whatsapp", ActivityType.EMAIL: "envelope",
    ActivityType.MEETING: "people", ActivityType.OTHER: "journal-text",
}


def lead_timeline(lead):
    """Everything that ever happened to a lead, newest first."""
    origin = f"Imported from {lead.import_batch.original_filename}" if lead.import_batch_id else "Lead created"
    events = [TimelineEvent(lead.created_at, "created", "plus-circle", origin, lead.created_by)]

    assignments = list(lead.assignments.select_related("employee", "previous_employee", "assigned_by", "ended_by"))
    # A reassignment ends one assignment and starts the next at the same instant.
    starts = {item.assigned_at for item in assignments}
    for item in assignments:
        title = (
            f"Reassigned from {item.previous_employee} to {item.employee}"
            if item.previous_employee_id else f"Assigned to {item.employee}"
        )
        method = "Automatic distribution" if item.method == item.Method.AUTO else ""
        events.append(
            TimelineEvent(item.assigned_at, "assigned", "person-check", title, item.assigned_by, item.note or method)
        )
        if item.ended_at and item.ended_at not in starts:
            events.append(
                TimelineEvent(item.ended_at, "unassigned", "person-dash", "Returned to the unassigned pool", item.ended_by)
            )

    for item in lead.activities.select_related("performed_by", "completed_follow_up"):
        events.append(
            TimelineEvent(item.interaction_at, "activity", "x-circle" if item.outcome == Outcome.CLOSED else ACTIVITY_ICONS[item.activity_type], item.title,
                          item.performed_by, item.remarks, item)
        )

    for item in lead.follow_ups.select_related("created_by", "closed_by", "employee"):
        due = timezone.localtime(item.due_at).strftime("%d %b %Y, %I:%M %p")
        events.append(
            TimelineEvent(item.created_at, "follow_up", "calendar-plus", f"Follow-up scheduled for {due}",
                          item.created_by, item.remarks)
        )
        if item.closed_at:
            events.append(
                TimelineEvent(item.closed_at, "follow_up_closed", "calendar-check",
                              f"Follow-up for {due} {item.get_status_display().lower()}", item.closed_by,
                              item.closing_remarks)
            )
    return sorted(events, key=lambda event: event.at, reverse=True)
