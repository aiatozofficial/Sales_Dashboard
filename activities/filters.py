from django import forms

from accounts.models import User
from reports.periods import PeriodForm

from .models import ActivityType, Outcome

BUCKETS = [("overdue", "Overdue"), ("today", "Today"), ("upcoming", "Upcoming"), ("pending", "All pending"), ("completed", "Completed")]


class ActivityFilterForm(PeriodForm):
    activity_type = forms.ChoiceField(required=False, label="Type", choices=[("", "All types"), *ActivityType.choices])
    outcome = forms.ChoiceField(required=False, choices=[("", "All outcomes"), *Outcome.choices])
    employee = forms.ModelChoiceField(queryset=User.objects.employees(), required=False, empty_label="Everyone")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if not user.is_admin:
            del self.fields["employee"]

    def apply(self, activities):
        activities = activities.filter(self.get_period().q("interaction_at"))
        data = self.cleaned_data
        if data.get("activity_type"):
            activities = activities.filter(activity_type=data["activity_type"])
        if data.get("outcome"):
            activities = activities.filter(outcome=data["outcome"])
        if data.get("employee"):
            activities = activities.filter(performed_by=data["employee"])
        return activities


def bucket_tabs(follow_ups, active):
    """Tabs with counts, and the follow-ups of the chosen tab. A late one is under Overdue, not also under Today."""
    def bucket(key):
        return follow_ups.later_today() if key == "today" else follow_ups.bucket(key)

    tabs = [{"key": key, "label": label, "count": bucket(key).count(), "active": key == active} for key, label in BUCKETS]
    tabs[0]["alert"] = tabs[0]["count"] > 0
    rows = bucket(active).select_related("lead", "employee")
    return tabs, rows.order_by("-closed_at" if active == "completed" else "due_at")


def chosen_bucket(request, follow_ups):
    """The chosen tab. Without a choice, the first one with something to do."""
    value = request.GET.get("show", "")
    if value in dict(BUCKETS):
        return value
    return next((key for key in ("overdue", "today", "upcoming") if follow_ups.bucket(key).exists()), "today")
