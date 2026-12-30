from datetime import timedelta

from django import forms
from django.utils import timezone

from accounts.forms import DateTimeInput, StyledFormMixin
from leads.models import CLOSED_STATUSES, LeadStatus

from .models import OUTCOMES_BY_TYPE, ActivityType, Outcome
from .services import CLOSE_REASONS

CLOSING_HELP = "Invalid, Not Interested and Lost close the lead. It then needs no next follow-up."


class ActivityForm(StyledFormMixin, forms.Form):
    activity_type = forms.ChoiceField(label="Type", choices=ActivityType.choices)
    outcome = forms.ChoiceField(choices=Outcome.choices)
    interaction_at = forms.DateTimeField(label="When it happened", widget=DateTimeInput())
    new_status = forms.ChoiceField(label="Lead status", choices=LeadStatus.choices, help_text=CLOSING_HELP)
    remarks = forms.CharField(
        label="Conversation remarks", max_length=2000, widget=forms.Textarea(attrs={"rows": 3})
    )
    next_follow_up_at = forms.DateTimeField(label="Next follow-up", required=False, widget=DateTimeInput())
    complete_follow_up = forms.BooleanField(label="This completes the pending follow-up", required=False)

    def __init__(self, *args, lead, **kwargs):
        self.lead = lead
        self.pending = lead.follow_ups.pending().first()
        initial = {"interaction_at": timezone.localtime(), "new_status": lead.status}
        if self.pending:
            initial["complete_follow_up"] = self.pending.is_overdue or self.pending.is_due_today
        kwargs["initial"] = {**initial, **kwargs.get("initial", {})}
        super().__init__(*args, **kwargs)
        if not self.pending:
            del self.fields["complete_follow_up"]
        # Read by app.js to show only the outcomes that fit the chosen type.
        self.outcomes_by_type = {str(key): [str(item) for item in items] for key, items in OUTCOMES_BY_TYPE.items()}

    def clean_interaction_at(self):
        value = self.cleaned_data["interaction_at"]
        if value > timezone.now() + timedelta(minutes=2):
            raise forms.ValidationError("An interaction can't be in the future.")
        return min(value, timezone.now())

    def clean(self):
        data = super().clean()
        kind, outcome = data.get("activity_type"), data.get("outcome")
        if kind and outcome and outcome not in OUTCOMES_BY_TYPE[kind]:
            self.add_error("outcome", f"This outcome doesn't apply to “{ActivityType(kind).label}”.")
        due, status = data.get("next_follow_up_at"), data.get("new_status")
        if due and due <= timezone.now():
            self.add_error("next_follow_up_at", "Choose a time in the future.")
        if due and status in CLOSED_STATUSES:
            self.add_error("next_follow_up_at", "A closed lead can't have a next follow-up.")
        if due and not self.lead.assigned_to_id:
            self.add_error("next_follow_up_at", "Assign the lead to an employee first.")
        remains = self.pending and not data.get("complete_follow_up")
        if status == LeadStatus.FOLLOW_UP and not due and not remains and "next_follow_up_at" not in self.errors:
            self.add_error("next_follow_up_at", "“Follow-up Required” needs a date and time.")
        return data


class FollowUpForm(StyledFormMixin, forms.Form):
    due_at = forms.DateTimeField(label="Follow up on", widget=DateTimeInput())
    remarks = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))

    def clean_due_at(self):
        value = self.cleaned_data["due_at"]
        if value <= timezone.now():
            raise forms.ValidationError("Choose a time in the future.")
        return value


class CloseLeadForm(StyledFormMixin, forms.Form):
    reason = forms.ChoiceField(label="Why is it closed?", choices=[
        ("", "Choose a reason"), *((status.value, "Invalid - not a genuine lead" if status == LeadStatus.INVALID else status.label) for status in CLOSE_REASONS),
    ])
    remarks = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))


class EditRemarksForm(forms.Form):
    activity = forms.IntegerField()
    remarks = forms.CharField(max_length=2000, error_messages={"required": "Remarks can't be empty."})


class QuickCompleteFollowUpForm(StyledFormMixin, forms.Form):
    """Compact form for completing a pending follow-up directly from a listing or dashboard."""

    activity_type = forms.ChoiceField(label="Type", choices=ActivityType.choices)
    outcome = forms.ChoiceField(choices=Outcome.choices)
    new_status = forms.ChoiceField(label="Lead status", choices=LeadStatus.choices, help_text=CLOSING_HELP)
    remarks = forms.CharField(label="Outcome remarks", max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))
    next_follow_up_at = forms.DateTimeField(label="Schedule next follow-up", required=False, widget=DateTimeInput())

    def clean(self):
        data = super().clean()
        kind, outcome = data.get("activity_type"), data.get("outcome")
        if kind and outcome and outcome not in OUTCOMES_BY_TYPE[kind]:
            self.add_error("outcome", f"This outcome doesn't apply to “{ActivityType(kind).label}”.")
        due, status = data.get("next_follow_up_at"), data.get("new_status")
        if due and due <= timezone.now():
            self.add_error("next_follow_up_at", "Choose a time in the future.")
        if due and status in CLOSED_STATUSES:
            self.add_error("next_follow_up_at", "A closed lead can't have a next follow-up.")
        if status == LeadStatus.FOLLOW_UP and not due and "next_follow_up_at" not in self.errors:
            self.add_error("next_follow_up_at", "“Follow-up Required” needs a next follow-up date and time.")
        return data
