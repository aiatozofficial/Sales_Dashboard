from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import BigIntegerField, Q
from django.db.models.functions import Coalesce
from django.utils import timezone

from leads.models import LeadStatus, dashboard_manager


class ActivityType(models.TextChoices):
    CALL = "CALL", "Phone Call"
    WHATSAPP = "WHATSAPP", "WhatsApp"
    EMAIL = "EMAIL", "Email"
    MEETING = "MEETING", "Meeting"
    OTHER = "OTHER", "Other"


class Outcome(models.TextChoices):
    CONNECTED = "CONNECTED", "Connected"
    CALLBACK = "CALLBACK", "Connected - asked to call back"
    NO_ANSWER = "NO_ANSWER", "No answer"
    BUSY = "BUSY", "Busy"
    UNREACHABLE = "UNREACHABLE", "Switched off or unreachable"
    WRONG_NUMBER = "WRONG_NUMBER", "Wrong number"
    SENT = "SENT", "Message sent"
    REPLIED = "REPLIED", "Customer replied"
    MEETING_HELD = "MEETING_HELD", "Meeting held"
    NO_SHOW = "NO_SHOW", "Customer did not attend"
    DONE = "DONE", "Completed"
    # Recorded by close_lead only. Nobody was contacted, so it never counts as an interaction.
    CLOSED = "CLOSED", "Closed, no follow-up needed"


OUTCOMES_BY_TYPE = {
    ActivityType.CALL: [
        Outcome.CONNECTED, Outcome.CALLBACK, Outcome.NO_ANSWER, Outcome.BUSY, Outcome.UNREACHABLE, Outcome.WRONG_NUMBER,
    ],
    ActivityType.WHATSAPP: [Outcome.SENT, Outcome.REPLIED],
    ActivityType.EMAIL: [Outcome.SENT, Outcome.REPLIED],
    ActivityType.MEETING: [Outcome.MEETING_HELD, Outcome.NO_SHOW],
    ActivityType.OTHER: [Outcome.DONE],
}
# A "successful connection" is a phone call in which the customer was reached.
CONNECTED_CALL_OUTCOMES = [Outcome.CONNECTED, Outcome.CALLBACK]
REACHED_OUTCOMES = [*CONNECTED_CALL_OUTCOMES, Outcome.REPLIED, Outcome.MEETING_HELD]


class FollowUpQuerySet(models.QuerySet):
    def visible_to(self, user):
        if user.is_admin:
            return self
        if user.is_employee:
            return self.filter(employee=user)
        return self.none()

    def pending(self):
        return self.filter(status=FollowUp.Status.PENDING)

    def overdue(self):
        return self.pending().filter(due_at__lt=timezone.now())

    def _day_bounds(self):
        start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=1)

    def due_today(self):
        start, end = self._day_bounds()
        return self.pending().filter(due_at__gte=start, due_at__lt=end)

    def later_today(self):
        """Due today and not yet late. Overdue, later today and upcoming together are all that is pending."""
        return self.due_today().filter(due_at__gte=timezone.now())

    def upcoming(self):
        return self.pending().filter(due_at__gte=self._day_bounds()[1])

    def completed(self):
        return self.filter(status=FollowUp.Status.COMPLETED)

    def bucket(self, name):
        return {
            "today": self.due_today, "upcoming": self.upcoming, "pending": self.pending,
            "overdue": self.overdue, "completed": self.completed,
        }[name]()


class FollowUp(models.Model):
    """A scheduled follow-up. Rows are closed, never rewritten, so the history stays complete."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        COMPLETED = "COMPLETED", "Completed"
        RESCHEDULED = "RESCHEDULED", "Rescheduled"
        TRANSFERRED = "TRANSFERRED", "Transferred"
        CANCELLED = "CANCELLED", "Cancelled"

    lead = models.ForeignKey("leads.Lead", on_delete=models.CASCADE, related_name="follow_ups")
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="follow_ups")
    due_at = models.DateTimeField()
    remarks = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    closing_remarks = models.TextField(blank=True)

    objects = dashboard_manager(FollowUpQuerySet, "lead__removed_at")

    class Meta:
        ordering = ["due_at"]
        indexes = [
            models.Index(fields=["employee", "status", "due_at"]),
            models.Index(fields=["status", "due_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["lead"], condition=Q(status="PENDING"), name="one_pending_follow_up_per_lead"
            )
        ]

    @property
    def is_overdue(self):
        return self.status == self.Status.PENDING and self.due_at < timezone.now()

    @property
    def is_due_today(self):
        return self.status == self.Status.PENDING and timezone.localdate(self.due_at) == timezone.localdate()


class LeadActivityQuerySet(models.QuerySet):
    def of_lead_by(self, lead, person):
        """One person's interactions with one lead, for subqueries.

        Coalesce keeps the database from looking up all interactions of the person, who can have thousands, instead of
        the few of the lead.
        """
        return self.annotate(who=Coalesce("performed_by", 0, output_field=BigIntegerField())).filter(lead=lead, who=person).exclude(outcome=Outcome.CLOSED)


class LeadActivity(models.Model):
    """One customer interaction. Only its remarks can be corrected, with activities.services.edit_remarks."""

    lead = models.ForeignKey("leads.Lead", on_delete=models.CASCADE, related_name="activities")
    # Who carried out and recorded the interaction. Calls are credited to this person.
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="activities")
    # Who owned the lead at that moment. Qualified and converted leads are credited to this person,
    # even when an administrator records the change.
    lead_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="owned_lead_activities"
    )
    activity_type = models.CharField(max_length=10, choices=ActivityType.choices)
    outcome = models.CharField(max_length=15, choices=Outcome.choices)
    interaction_at = models.DateTimeField()
    recorded_at = models.DateTimeField(default=timezone.now)
    remarks = models.TextField()
    remarks_edited_at = models.DateTimeField(null=True, blank=True)
    # Both are blank when the interaction did not change the status.
    previous_status = models.CharField(max_length=20, choices=LeadStatus.choices, blank=True)
    new_status = models.CharField(max_length=20, choices=LeadStatus.choices, blank=True)
    next_follow_up_at = models.DateTimeField(null=True, blank=True)
    completed_follow_up = models.OneToOneField(
        FollowUp, null=True, blank=True, on_delete=models.PROTECT, related_name="completing_activity"
    )

    objects = dashboard_manager(LeadActivityQuerySet, "lead__removed_at")

    class Meta:
        ordering = ["-interaction_at", "-pk"]
        verbose_name_plural = "lead activities"
        indexes = [
            models.Index(fields=["performed_by", "interaction_at"]),
            models.Index(fields=["lead_owner", "new_status"]),
            models.Index(fields=["interaction_at"]),
            models.Index(fields=["new_status", "interaction_at"]),
        ]

    @property
    def title(self):
        if self.outcome == Outcome.CLOSED:
            return "Lead closed, no follow-up needed"
        return f"{self.get_activity_type_display()}: {self.get_outcome_display()}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise TypeError("Activities cannot be changed. Log a new one instead.")
        super().save(*args, **kwargs)
