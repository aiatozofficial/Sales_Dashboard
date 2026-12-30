from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone


class LeadStatus(models.TextChoices):
    NEW = "NEW", "New"
    CALL_ATTEMPTED = "CALL_ATTEMPTED", "Call Attempted"
    CONNECTED = "CONNECTED", "Connected"
    INTERESTED = "INTERESTED", "Interested"
    FOLLOW_UP = "FOLLOW_UP", "Follow-up Required"
    QUALIFIED = "QUALIFIED", "Qualified"
    CONVERTED = "CONVERTED", "Converted"
    NOT_INTERESTED = "NOT_INTERESTED", "Not Interested"
    INVALID = "INVALID", "Invalid"
    LOST = "LOST", "Lost"


# Closed leads need no more work, so they don't count towards an employee's workload.
CLOSED_STATUSES = [LeadStatus.CONVERTED, LeadStatus.NOT_INTERESTED, LeadStatus.INVALID, LeadStatus.LOST]


# The ten statuses in five stages, for short summaries and the lead filter. A stage with one status has that status's code.
STAGES = [
    ("NEW", "New", [LeadStatus.NEW]),
    ("IN_PROGRESS", "In progress", [LeadStatus.CALL_ATTEMPTED, LeadStatus.CONNECTED, LeadStatus.INTERESTED, LeadStatus.FOLLOW_UP]),
    ("QUALIFIED", "Qualified", [LeadStatus.QUALIFIED]),
    ("CONVERTED", "Converted", [LeadStatus.CONVERTED]),
    ("CLOSED", "Closed without sale", [LeadStatus.NOT_INTERESTED, LeadStatus.INVALID, LeadStatus.LOST]),
]


class Priority(models.TextChoices):
    HIGH = "HIGH", "High"
    MEDIUM = "MEDIUM", "Medium"
    LOW = "LOW", "Low"


def dashboard_manager(queryset_class, removed_at="removed_at"):
    """A manager that leaves out leads the Super Admin removed from the dashboard, or the records that belong to them.

    It is the default manager, so related lookups such as batch.leads follow it too. Joins don't: a Count("leads") of
    another model has to filter leads__removed_at itself.
    """
    class DashboardManager(models.Manager.from_queryset(queryset_class)):
        def get_queryset(self):
            return super().get_queryset().filter(**{f"{removed_at}__isnull": True})

    return DashboardManager()


class LeadQuerySet(models.QuerySet):
    def visible_to(self, user):
        """The single rule for lead access. Every lead lookup in a view starts here."""
        if user.is_admin:
            return self
        if user.is_employee:
            return self.filter(assigned_to=user)
        return self.none()

    def open(self):
        return self.exclude(status__in=CLOSED_STATUSES)

    def unassigned(self):
        return self.filter(assigned_to__isnull=True)

    def with_next_follow_up(self):
        from activities.models import FollowUp

        pending = FollowUp.objects.filter(lead=OuterRef("pk"), status=FollowUp.Status.PENDING)
        return self.annotate(next_follow_up_at=Subquery(pending.values("due_at")[:1]))

    # The assignment cycle of a lead starts when its current owner received it. Only what this owner recorded since then
    # counts, by the time of recording: an interaction that is dated back cannot make somebody look faster.

    def with_held_since(self):
        current = LeadAssignment.objects.filter(lead=OuterRef("pk"), ended_at__isnull=True)
        return self.annotate(held_since=Subquery(current.values("assigned_at")[:1]))

    def _recorded_by_owner(self, since):
        from activities.models import LeadActivity

        return LeadActivity.objects.of_lead_by(OuterRef("pk"), OuterRef("assigned_to")).filter(recorded_at__gte=since)

    def with_first_response(self):
        """held_since, first_recorded (None: no response yet) and first_interaction, when that interaction took place."""
        own = self._recorded_by_owner(OuterRef("held_since")).order_by("recorded_at", "pk")
        return self.with_held_since().annotate(
            first_recorded=Subquery(own.values("recorded_at")[:1]), first_interaction=Subquery(own.values("interaction_at")[:1]),
        )

    def with_last_recorded(self):
        own = self._recorded_by_owner(OuterRef("held_since")).order_by("-recorded_at")
        return self.with_held_since().annotate(last_recorded=Subquery(own.values("recorded_at")[:1]))

    def without_first_contact(self):
        """Open leads on which the current owner has recorded nothing since receiving them."""
        own = self._recorded_by_owner(OuterRef("held_since"))
        return self.open().with_held_since().filter(~Exists(own), held_since__isnull=False)

    def stagnant(self):
        """Open leads whose owner has recorded nothing for more than STAGNANT_LEAD_DAYS, counted from the assignment at the earliest."""
        limit = timezone.now() - timedelta(days=settings.STAGNANT_LEAD_DAYS)
        return self.open().with_held_since().filter(~Exists(self._recorded_by_owner(limit)), held_since__lt=limit)


class LeadImportBatch(models.Model):
    class Status(models.TextChoices):
        MAPPING = "MAPPING", "Waiting for column mapping"
        PREVIEW = "PREVIEW", "Waiting for confirmation"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    original_filename = models.CharField(max_length=255)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="import_batches")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.MAPPING)
    default_source = models.CharField(max_length=100, blank=True)
    headers = models.JSONField(default=list)
    column_mapping = models.JSONField(default=dict)
    total_count = models.PositiveIntegerField(default=0)
    imported_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    invalid_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"#{self.pk} {self.original_filename}"


class Lead(models.Model):
    customer_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=30)
    # Digits only, without the home country code. This is what makes two numbers "the same".
    phone_key = models.CharField(max_length=20, unique=True, editable=False)
    email = models.EmailField(blank=True)
    company_name = models.CharField("company", max_length=150, blank=True)
    source = models.CharField("lead source", max_length=100, blank=True, db_index=True)
    city = models.CharField(max_length=100, blank=True)
    product = models.CharField("product or service", max_length=150, blank=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=20, choices=LeadStatus.choices, default=LeadStatus.NEW)
    remarks = models.TextField(blank=True)
    # The current owner. LeadAssignment holds the history; both are written in one transaction.
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="leads"
    )
    import_batch = models.ForeignKey(
        LeadImportBatch, null=True, blank=True, on_delete=models.PROTECT, related_name="leads"
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Set when the Super Admin deletes the lead from the dashboard. The record itself, with its history, is kept as it was.
    removed_at = models.DateTimeField(null=True, blank=True, editable=False)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, editable=False, on_delete=models.PROTECT, related_name="+"
    )

    objects = dashboard_manager(LeadQuerySet)
    all_objects = LeadQuerySet.as_manager()  # with removed leads: for duplicates and restoring

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["assigned_to", "status"]),
            models.Index(fields=["status"]),
            models.Index(fields=["email"]),
        ]

    def __str__(self):
        return f"{self.code} {self.customer_name}"

    @property
    def code(self):
        return f"LD-{self.pk:06d}"

    @property
    def is_closed(self):
        return self.status in CLOSED_STATUSES

    @property
    def follow_up_is_overdue(self):
        """Needs with_next_follow_up()."""
        return bool(self.next_follow_up_at and self.next_follow_up_at < timezone.now())


class LeadImportRow(models.Model):
    """One spreadsheet row, kept so that duplicates and errors can always be reported."""

    class Result(models.TextChoices):
        PENDING = "PENDING", "Not checked"
        VALID = "VALID", "Ready to import"
        IMPORTED = "IMPORTED", "Imported"
        DUPLICATE = "DUPLICATE", "Duplicate"
        INVALID = "INVALID", "Invalid"

    batch = models.ForeignKey(LeadImportBatch, on_delete=models.CASCADE, related_name="rows")
    row_number = models.PositiveIntegerField()
    raw = models.JSONField()
    cleaned = models.JSONField(default=dict)
    result = models.CharField(max_length=10, choices=Result.choices, default=Result.PENDING)
    reason = models.TextField(blank=True)
    lead = models.ForeignKey(Lead, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["row_number"]
        constraints = [models.UniqueConstraint(fields=["batch", "row_number"], name="import_row_unique")]
        indexes = [models.Index(fields=["batch", "result"])]


class LeadAssignment(models.Model):
    class Method(models.TextChoices):
        AUTO = "AUTO", "Automatic"
        MANUAL = "MANUAL", "Manual"

    lead = models.ForeignKey(Lead, on_delete=models.CASCADE, related_name="assignments")
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assignments")
    previous_employee = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    method = models.CharField(max_length=10, choices=Method.choices)
    note = models.CharField(max_length=255, blank=True)
    assigned_at = models.DateTimeField(db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    objects = dashboard_manager(models.QuerySet, "lead__removed_at")

    class Meta:
        ordering = ["-assigned_at", "-pk"]
        indexes = [models.Index(fields=["employee", "assigned_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["lead"], condition=Q(ended_at__isnull=True), name="one_current_assignment_per_lead"
            )
        ]
