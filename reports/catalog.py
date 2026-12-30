"""The list of downloadable reports.

Each definition names the filters it uses and a function that turns those filters into rows.
To add a report, write a builder and register it; the page, preview and downloads follow.
"""
from dataclasses import dataclass, field
from itertools import islice

from django import forms
from django.db.models import Count, Max, OuterRef, Q, Subquery
from django.db.models.functions import TruncDate

from accounts.forms import StyledFormMixin
from accounts.models import User
from activities.models import CONNECTED_CALL_OUTCOMES, ActivityType, FollowUp, LeadActivity, Outcome
from leads.forms import NO_SOURCE, source_choices
from leads.models import Lead, LeadImportBatch, LeadImportRow, LeadStatus, Priority

from . import metrics
from .periods import Period, PeriodForm

CATEGORIES = {
    "Employees": "Employee reports", "Leads": "Lead reports", "Activity": "Activity reports", "Follow-ups": "Follow-up reports",
    "Performance": "Performance reports", "Imports": "Import reports",
}


@dataclass
class Filters:
    """What the report covers. `scope` limits everything to one employee's own records."""

    period: Period = field(default_factory=Period)
    employee: User | None = None
    status: str = ""
    source: str = ""
    account: str = ""
    activity_type: str = ""
    outcome: str = ""
    scope: User | None = None

    def summary(self, used):
        parts = []
        if "period" in used:
            parts.append(f"Period: {self.period}")
        if "employee" in used:
            parts.append(f"Employee: {self.employee or 'all'}")
        if "status" in used:
            parts.append(f"Status: {LeadStatus(self.status).label if self.status else 'all'}")
        if "source" in used:
            parts.append(f"Source: {'not recorded' if self.source == NO_SOURCE else self.source or 'all'}")
        if "account" in used:
            parts.append(f"Accounts: {self.account or 'all'}")
        if "activity_type" in used:
            parts.append(f"Type: {ActivityType(self.activity_type).label if self.activity_type else 'all'}")
        if "outcome" in used:
            parts.append(f"Outcome: {Outcome(self.outcome).label if self.outcome else 'all'}")
        return ". ".join(parts)


@dataclass
class Report:
    """A report that is ready to be read. Querysets are streamed, lists are used as they are."""

    title: str
    columns: list
    source: object
    to_row: object = None
    filter_summary: str = ""

    def count(self):
        return len(self.source) if isinstance(self.source, list) else self.source.count()

    def rows(self, limit=None):
        if isinstance(self.source, list):
            items = self.source[:limit]
        elif limit:
            items = self.source[:limit]
        else:
            items = self.source.iterator(chunk_size=1000)
        return (self.to_row(item) for item in items) if self.to_row else iter(items)

    def preview(self, limit=50):
        return list(islice(self.rows(limit), limit))


@dataclass
class Definition:
    key: str
    category: str
    title: str
    description: str
    filters: tuple
    build: object

    def prepare(self, filters):
        columns, source, to_row = self.build(filters)
        return Report(self.title, columns, source, to_row, filters.summary(self.filters))


REPORTS = {}


def report(key, category, title, description, filters=()):
    def register(build):
        REPORTS[key] = Definition(key, category, title, description, filters, build)
        return build

    return register


# --- Leads ----------------------------------------------------------------

LEAD_COLUMNS = ["Lead ID", "Customer name", "Phone", "Email", "Company", "Source", "City", "Product or service",
                "Priority", "Status", "Assigned to", "Employee ID", "Created", "Next follow-up", "Remarks"]


def lead_row(lead):
    return [lead.code, lead.customer_name, lead.phone, lead.email, lead.company_name, lead.source, lead.city,
            lead.product, lead.get_priority_display(), lead.get_status_display(),
            lead.assigned_to.full_name if lead.assigned_to else "", lead.assigned_to.staff_id if lead.assigned_to else "", lead.created_at, lead.next_follow_up_at, lead.remarks]


def lead_export(leads, title="Leads", filter_summary=""):
    """Any lead queryset as a report. Also used by the export buttons on the lead lists."""
    return Report(title, LEAD_COLUMNS, leads.select_related("assigned_to__profile").with_next_follow_up(), lead_row, filter_summary)


def _source(filters):
    """None for all sources, "" for leads without one."""
    return None if not filters.source else "" if filters.source == NO_SOURCE else filters.source


def _leads(filters):
    leads = Lead.objects.filter(filters.period.q("created_at"))
    owner = filters.scope or filters.employee
    if owner:
        leads = leads.filter(assigned_to=owner)
    if filters.status:
        leads = leads.filter(status=filters.status)
    return metrics.of_source(leads, _source(filters))


def _lead_report(key, title, description, filters, narrow=lambda leads: leads):
    @report(key, "Leads", title, description, filters)
    def build(chosen):
        return LEAD_COLUMNS, narrow(_leads(chosen)).select_related("assigned_to__profile").with_next_follow_up(), lead_row


_ALL = ("period", "employee", "status", "source")
_lead_report("leads", "All leads", "Every lead received in the period.", _ALL)
_lead_report("leads-assigned", "Assigned leads", "Leads that currently have an owner.", _ALL,
             lambda leads: leads.filter(assigned_to__isnull=False))
_lead_report("leads-unassigned", "Unassigned leads", "Leads waiting to be distributed.", ("period", "status", "source"),
             lambda leads: leads.unassigned())
_lead_report("leads-by-employee", "Leads by employee", "Assigned leads, grouped by owner.", _ALL,
             lambda leads: leads.filter(assigned_to__isnull=False).order_by("assigned_to__full_name", "-created_at"))
_lead_report("leads-converted", "Converted leads", "Leads that were won.", ("period", "employee", "source"),
             lambda leads: leads.filter(status=LeadStatus.CONVERTED))
_lead_report("leads-lost", "Lost leads", "Leads closed as Lost or Not Interested.", ("period", "employee", "source"),
             lambda leads: leads.filter(status__in=[LeadStatus.LOST, LeadStatus.NOT_INTERESTED]))


@report("leads-by-status", "Leads", "Leads by status", "How many leads stand at each status.", ("period", "employee", "source"))
def _by_status(filters):
    counts = dict(_leads(filters).order_by().values_list("status").annotate(Count("pk")))
    total = sum(counts.values())
    rows = [[s.label, counts.get(s.value, 0), metrics.percent(counts.get(s.value, 0), total)] for s in LeadStatus]
    return ["Status", "Leads", "Share %"], rows, None


def _source_counts(filters):
    rows = _leads(filters).order_by("source").values("source").annotate(
        total=Count("pk"), assigned=Count("pk", filter=Q(assigned_to__isnull=False)),
        qualified=Count("pk", filter=Q(status=LeadStatus.QUALIFIED)),
        converted=Count("pk", filter=Q(status=LeadStatus.CONVERTED)),
        lost=Count("pk", filter=Q(status__in=[LeadStatus.LOST, LeadStatus.NOT_INTERESTED, LeadStatus.INVALID])),
    )
    return [[r["source"] or "(none)", r["total"], r["assigned"], r["qualified"], r["converted"], r["lost"],
             metrics.percent(r["converted"], r["total"])] for r in rows]


@report("leads-by-source", "Leads", "Leads by source", "Volume and results of each lead source.", ("period", "employee"))
def _by_source(filters):
    return ["Source", "Leads", "Assigned", "Qualified", "Converted", "Lost or invalid", "Conversion rate %"], _source_counts(filters), None


def _minutes(seconds):
    return None if seconds is None else round(seconds / 60)


@report("source-quality", "Leads", "Source quality", "How far the leads of each source have come, and how fast they were answered.", ("period",))
def _source_quality(filters):
    return (
        ["Source", "Leads received", "Qualified", "Qualified %", "Converted", "Conversion rate %", "Lost", "Invalid", "Leads answered", "Median first response (minutes)"],
        [[r["source"] or "(none)", r["received"], r["qualified"], r["qualified_rate"], r["converted"], r["conversion_rate"], r["lost"], r["invalid"], r["responded"], _minutes(r["response"])]
         for r in metrics.source_quality(filters.period)], None,
    )


@report("pipeline-times", "Leads", "Time in each status", "How long leads that left a status in the period had been in it.", ("period", "employee", "source"))
def _pipeline_times(filters):
    rows = metrics.stage_times(filters.period, filters.scope or filters.employee, _source(filters))
    return ["Status", "Leads that left it", "Median hours in it"], [
        [LeadStatus(r["status"]).label, r["count"], None if r["median"] is None else round(r["median"] / 3600, 1)] for r in rows], None


@report("pipeline-stagnant", "Leads", "Stagnant leads", "Right now: open leads without a recorded interaction for longer than the limit.", ("employee", "source"))
def _stagnant(filters):
    return LEAD_COLUMNS, _leads(filters).stagnant().select_related("assigned_to__profile").with_next_follow_up(), lead_row


@report("leads-lost-period", "Leads", "Leads lost in the period", "Leads that moved to Lost or Not Interested in the period. Reasons are not recorded.", ("period", "employee", "source"))
def _lost_in_period(filters):
    moves = metrics.of_source(metrics.moves("LOST", filters.period, filters.scope or filters.employee), _source(filters), "lead__source")
    last = moves.filter(lead=OuterRef("lead")).order_by("-interaction_at", "-pk").values("pk")[:1]
    return (
        ["Lead ID", "Customer name", "Source", "Lost on", "Status before", "Status now", "Credited to", "Employee ID", "Remarks"],
        moves.filter(pk=Subquery(last)).select_related("lead", "lead_owner__profile"),
        lambda a: [a.lead.code, a.lead.customer_name, a.lead.source, a.interaction_at, a.get_previous_status_display(), a.lead.get_status_display(),
                   a.lead_owner.full_name if a.lead_owner else "", a.lead_owner.staff_id if a.lead_owner else "", a.remarks],
    )


# --- Imports --------------------------------------------------------------

IMPORT_ROW_COLUMNS = ["Import", "File", "Uploaded", "Row", "Result", "Reason", "Customer name", "Phone", "Email", "Company", "Source", "Lead ID"]


def _import_rows(filters, results):
    rows = LeadImportRow.objects.filter(
        filters.period.q("batch__uploaded_at"), result__in=results,
        batch__status=LeadImportBatch.Status.COMPLETED,
    ).filter(~Q(result=LeadImportRow.Result.IMPORTED) | Q(lead__removed_at__isnull=True)).select_related("batch").order_by("-batch_id", "row_number")

    def to_row(row):
        data = row.cleaned
        return [row.batch_id, row.batch.original_filename, row.batch.uploaded_at, row.row_number, row.get_result_display(),
                row.reason, data.get("customer_name", ""), data.get("phone", ""), data.get("email", ""),
                data.get("company_name", ""), data.get("source", ""), f"LD-{row.lead_id:06d}" if row.lead_id else ""]

    return IMPORT_ROW_COLUMNS, rows, to_row


_R = LeadImportRow.Result
for _key, _category, _title, _description, _results in [
    ("leads-rejected", "Leads", "Duplicate and invalid leads", "Rows that imports did not turn into leads.", [_R.DUPLICATE, _R.INVALID]),
    ("import-records", "Imports", "Imported records", "Rows that became leads, without those deleted from the dashboard.", [_R.IMPORTED]),
    ("import-duplicates", "Imports", "Duplicate records", "Rows skipped because the customer already exists.", [_R.DUPLICATE]),
    ("import-errors", "Imports", "Invalid records and errors", "Rows rejected by validation, with the reason.", [_R.INVALID]),
]:
    report(_key, _category, _title, _description, ("period",))(lambda filters, results=_results: _import_rows(filters, results))


@report("import-batches", "Imports", "Import batch history", "Every uploaded file and its result.", ("period",))
def _batches(filters):
    batches = LeadImportBatch.objects.filter(filters.period.q("uploaded_at")).select_related("uploaded_by")
    return (
        ["Import", "File", "Uploaded by", "Uploaded", "Status", "Total", "Imported", "Duplicates", "Invalid"], batches,
        lambda b: [b.pk, b.original_filename, b.uploaded_by.full_name, b.uploaded_at, b.get_status_display(),
                   b.total_count, b.imported_count, b.duplicate_count, b.invalid_count],
    )


def batch_rows_report(batch, results):
    """The rows of one import with their original columns, ready to be corrected and uploaded again."""
    rows = batch.rows.filter(result__in=results)
    return Report(
        f"Import {batch.pk} errors", ["Row", "Result", "Reason", *batch.headers], rows,
        lambda row: [row.row_number, row.get_result_display(), row.reason, *row.raw], f"File: {batch.original_filename}",
    )


# --- Activity -------------------------------------------------------------


def _activities(filters, narrow=lambda q: q):
    items = LeadActivity.objects.filter(filters.period.q("interaction_at"))
    who = filters.scope or filters.employee
    if who:
        items = items.filter(performed_by=who)
    if filters.status:
        items = items.filter(lead__status=filters.status)
    if filters.activity_type:
        items = items.filter(activity_type=filters.activity_type)
    if filters.outcome:
        items = items.filter(outcome=filters.outcome)
    items = narrow(items).select_related("lead", "performed_by__profile")
    columns = ["Interaction time", "Recorded", "Employee", "Employee ID", "Lead ID", "Customer name", "Phone", "Type", "Outcome",
               "Previous status", "New status", "Next follow-up", "Remarks"]

    def to_row(a):
        return [a.interaction_at, a.recorded_at, a.performed_by.full_name, a.performed_by.staff_id, a.lead.code, a.lead.customer_name, a.lead.phone,
                a.get_activity_type_display(), a.get_outcome_display(), a.get_previous_status_display(),
                a.get_new_status_display(), a.next_follow_up_at, a.remarks]

    if filters.scope:
        # Own history may include leads that were since given to someone else: leave contact details out.
        def without_phone(row):
            return row[:6] + row[7:]

        return without_phone(columns), items, lambda a: without_phone(to_row(a))
    return columns, items, to_row


_A = ("period", "employee", "status")
report("activity", "Activity", "Complete activity history", "Every logged interaction with its remarks.", (*_A, "activity_type", "outcome"))(_activities)
report("activity-calls", "Activity", "Call log", "All call attempts, answered or not.", _A)(
    lambda f: _activities(f, lambda q: q.filter(activity_type=ActivityType.CALL)))
report("activity-connections", "Activity", "Successful connections", "Calls in which the customer was reached.", _A)(
    lambda f: _activities(f, lambda q: q.filter(activity_type=ActivityType.CALL, outcome__in=CONNECTED_CALL_OUTCOMES)))
report("activity-status", "Activity", "Status change history", "Interactions that changed a lead's status.", _A)(
    lambda f: _activities(f, lambda q: q.exclude(new_status="")))


# --- Follow-ups -----------------------------------------------------------


def _follow_ups(filters, bucket=None):
    items = FollowUp.objects.filter(filters.period.q("due_at"))
    if bucket:
        items = items.bucket(bucket)
    who = filters.scope or filters.employee
    if who:
        items = items.filter(employee=who)
    if filters.scope:
        items = items.filter(lead__assigned_to=filters.scope)
    return (
        ["Due", "Employee", "Employee ID", "Lead ID", "Customer name", "Phone", "Lead status", "Follow-up status", "Closed", "Remarks", "Closing remarks"],
        items.select_related("lead", "employee__profile").order_by("due_at"),
        lambda f: [f.due_at, f.employee.full_name, f.employee.staff_id, f.lead.code, f.lead.customer_name, f.lead.phone, f.lead.get_status_display(),
                   "Overdue" if f.is_overdue else f.get_status_display(), f.closed_at, f.remarks, f.closing_remarks],
    )


report("followups-all", "Follow-ups", "All follow-ups", "Every follow-up due in the period, whatever its result.", ("period", "employee"))(_follow_ups)
for _bucket, _title, _description, _filters in [
    ("today", "Today's follow-ups", "Pending follow-ups due today.", ("employee",)),
    ("upcoming", "Upcoming follow-ups", "Pending follow-ups due after today.", ("employee",)),
    ("pending", "Pending follow-ups", "All open follow-ups, including overdue ones.", ("employee",)),
    ("overdue", "Overdue follow-ups", "Open follow-ups whose time has passed.", ("employee",)),
    ("completed", "Completed follow-ups", "Completed follow-ups that were due in the period.", ("period", "employee")),
]:
    report(f"followups-{_bucket}", "Follow-ups", _title, _description, _filters)(lambda f, bucket=_bucket: _follow_ups(f, bucket))


@report("followups-by-employee", "Follow-ups", "Follow-ups by employee", "Completion record of each employee, for follow-ups due in the period.", ("period", "employee"))
def _follow_ups_by_employee(filters):
    rows, found = [], metrics.follow_up_completion_by_employee(filters.period)
    for user in _people(filters):
        done = found.get(user.pk, {"on_time": 0, "late": 0, "missed": 0, "rate": None})
        rows.append([user.profile.employee_id, user.full_name, done["on_time"], done["late"], done["missed"], done["rate"]])
    return ["Employee ID", "Employee", "Completed on the day", "Completed late", "Overdue", "Completion rate %"], rows, None


# --- Employees and performance ---------------------------------------------


def _people(filters):
    users = User.objects.employees().select_related("profile")
    who = filters.scope or filters.employee
    if who:
        users = users.filter(pk=who.pk)
    if filters.account:
        users = users.filter(is_active=filters.account == "active")
    return users


@report("employees", "Employees", "Employee list", "Accounts and contact details, active and inactive.", ("account",))
def _employees(filters):
    users = _people(filters).annotate(last_activity=Max("activities__interaction_at"))
    return (
        ["Employee ID", "Name", "Username", "Email", "Phone", "Department", "Designation", "Joining date", "Status", "Last sign-in", "Last activity"], users,
        lambda u: [u.profile.employee_id, u.full_name, u.username, u.email, u.profile.phone, u.profile.department, u.profile.designation, u.profile.joining_date,
                   {"active": "Active", "invited": "Password not set", "inactive": "Inactive"}[u.state], u.last_login, u.last_activity],
    )


def _metric_report(key, category, title, description, names, filters=("period", "employee", "account")):
    @report(key, category, title, description, filters)
    def build(chosen):
        rows = metrics.employee_metrics(chosen.period, _people(chosen))
        columns = ["Employee ID", "Employee", "Account", *(metrics.COLUMNS[name] for name in names)]
        return columns, [
            [r["employee"].profile.employee_id, r["employee"].full_name, "Active" if r["employee"].is_active else "Inactive",
             *(r[name] for name in names)] for r in rows
        ], None


_metric_report("employees-activity", "Employees", "Activity summary by employee", "Calls, connections and follow-ups per employee.",
               ["calls", "connections", "connect_rate", "interactions", "contacted", "follow_ups_completed", "pending", "overdue"])
_metric_report("performance", "Performance", "Employee performance and comparison", "Every performance figure, side by side or for one employee.",
               list(metrics.COLUMNS))


@report("performance-team", "Performance", "Team performance summary", "Company-wide totals for the period.", ("period",))
def _team(filters):
    totals = metrics.team_metrics(filters.period)
    return ["Measure", "Value"], [[label, totals[name]] for name, label in metrics.COLUMNS.items()], None


for _unit, _title in [("day", "Daily performance"), ("week", "Weekly performance"), ("month", "Monthly performance"), ("quarter", "Quarterly performance")]:
    def _trend(filters, unit=_unit):
        names = ["assigned", "calls", "connections", "interactions", "contacted", "follow_ups_completed", "qualified", "converted"]
        who = filters.scope or filters.employee
        rows = metrics.trend(filters.period, unit, who)
        first = {"day": "Date", "week": "Week starting", "month": "Month", "quarter": "Quarter"}[unit]
        extra = {} if who else {"received": "Leads received"}  # leads come to the company, not to one employee
        return ([first, *(metrics.COLUMNS[name] for name in names), *extra.values()], [[r["label"], *(r[name] for name in [*names, *extra])] for r in rows], None)

    report(f"performance-{_unit}", "Performance", _title, f"Results per {_unit}, for the team or one employee.", ("period", "employee"))(_trend)

_metric_report("performance-conversion", "Performance", "Lead conversion", "Assigned, qualified and converted leads per employee.",
               ["assigned", "contacted", "qualified", "converted", "conversion_rate"])


@report("employee-sources", "Performance", "Sources of the assigned leads", "How many leads of each source every employee was given in the period.", ("period", "employee", "account"))
def _employee_sources(filters):
    mix, rows = metrics.source_mix(filters.period), []
    for user in _people(filters):
        given = mix.get(user.pk, {})
        total = sum(given.values())
        rows += [[user.profile.employee_id, user.full_name, source or "(none)", n, metrics.percent(n, total)]
                 for source, n in sorted(given.items(), key=lambda item: (not item[0], -item[1], item[0]))]
    return ["Employee ID", "Employee", "Source", "Leads assigned", "Share of their leads %"], rows, None


@report("performance-productivity", "Performance", "Activity productivity", "Output per day worked. A day counts when at least one interaction was logged.", ("period", "employee", "account"))
def _productivity(filters):
    rows = []
    days = dict(
        LeadActivity.objects.filter(metrics.IS_INTERACTION, filters.period.q("interaction_at")).order_by().values_list("performed_by")
        .annotate(days=Count(TruncDate("interaction_at"), distinct=True))
    )
    for r in metrics.employee_metrics(filters.period, _people(filters)):
        worked = days.get(r["employee"].pk, 0)

        def per_day(value, worked=worked):
            return round(value / worked, 1) if worked else None

        rows.append([r["employee"].profile.employee_id, r["employee"].full_name, worked, r["calls"], per_day(r["calls"]),
                     r["connect_rate"], r["interactions"], per_day(r["interactions"]), per_day(r["contacted"])])
    return ["Employee ID", "Employee", "Days with activity", "Calls attempted", "Calls per day", "Connection rate %",
            "All interactions", "Interactions per day", "Leads contacted per day"], rows, None


# --- Everything about one employee ------------------------------------------


def employee_report(user, period):
    """The parts of the complete report of one employee, in the order in which they are read."""
    figures, profile, note = metrics.one_employee_metrics(user, period), user.profile, f"{user.full_name}. Period: {period}"
    summary = [
        ["Employee", user.full_name], ["Employee ID", profile.employee_id], ["Email", user.email],
        ["Department", profile.department], ["Designation", profile.designation],
        ["Account", "Active" if user.is_active else "Inactive"], ["Period", str(period)],
        *([label, figures[name]] for name, label in metrics.COLUMNS.items()),
    ]
    parts = [Report("Summary", ["Measure", "Value"], summary, None, note)]
    for key, title in ((f"performance-{metrics.automatic_unit(period)}", ""), ("leads", "Leads received"), ("activity", "Activity history"), ("followups-all", "Follow-ups")):
        part = REPORTS[key].prepare(Filters(period=period, employee=user))
        part.title, part.filter_summary = title or part.title, note
        parts.append(part)
    return parts


# --- Filter form ------------------------------------------------------------


class ReportForm(PeriodForm):
    """Shows only the filters that the chosen report uses."""

    employee = forms.ModelChoiceField(queryset=User.objects.employees(), required=False, empty_label="All employees")
    status = forms.ChoiceField(required=False, choices=[("", "All statuses"), *LeadStatus.choices], label="Lead status")
    source = forms.ChoiceField(required=False, label="Lead source")
    account = forms.ChoiceField(required=False, label="Accounts",
                                choices=[("", "Active and inactive"), ("active", "Active"), ("inactive", "Inactive")])

    activity_type = forms.ChoiceField(required=False, label="Type", choices=[("", "All types"), *ActivityType.choices])
    outcome = forms.ChoiceField(required=False, choices=[("", "All outcomes"), *Outcome.choices])

    def __init__(self, data, *args, definition, **kwargs):
        super().__init__(data, *args, default="all", **kwargs)
        self.fields["source"].choices = [("", "All sources"), *source_choices(), (NO_SOURCE, "Not recorded")]
        used = set(definition.filters)
        if "period" in used:
            used |= {"start", "end"}
        for name in list(self.fields):
            if name not in used:
                del self.fields[name]

    def get_filters(self):
        """Only call on a valid form: a bad filter must never silently widen an export."""
        data = self.cleaned_data
        return Filters(
            period=self.get_period() if "period" in self.fields else Period(),
            employee=data.get("employee"), status=data.get("status", ""),
            source=data.get("source", ""), account=data.get("account", ""),
            activity_type=data.get("activity_type", ""), outcome=data.get("outcome", ""),
        )


# What employees may download about themselves.
PERSONAL_REPORTS = {
    "leads": ("My leads", "leads"),
    "activity": ("My activity history", "activity"),
    "follow-ups": ("My follow-ups", "followups-all"),
    "performance": ("My performance", "performance"),
}
PERSONAL_DESCRIPTIONS = {
    "leads": "The leads assigned to you, received in the period.",
    "activity": "Every interaction you logged, with its remarks.",
    "follow-ups": "Your follow-ups due in the period, whatever their result.",
    "performance": "Your calls, follow-ups, results and conversion rate.",
}
