"""Request handling shared by the admin and employee lead pages."""
from django.contrib import messages
from django.core.exceptions import ValidationError

from .forms import ActivityForm, FollowUpForm
from .services import lead_timeline, log_activity, schedule_follow_up


def handle_lead_post(request, lead):
    """Process the forms on a lead page. Returns (saved, forms) where forms carry any errors."""
    forms = {"activity_form": ActivityForm(lead=lead), "follow_up_form": FollowUpForm()}
    if request.method != "POST":
        return False, forms
    try:
        if request.POST.get("action") == "follow_up":
            form = forms["follow_up_form"] = FollowUpForm(request.POST)
            if form.is_valid():
                schedule_follow_up(lead.pk, user=request.user, **form.cleaned_data)
                messages.success(request, "Follow-up scheduled.")
                return True, forms
        else:
            form = forms["activity_form"] = ActivityForm(request.POST, lead=lead)
            if form.is_valid():
                log_activity(lead.pk, user=request.user, **form.cleaned_data)
                messages.success(request, "Activity saved.")
                return True, forms
    except ValidationError as error:
        form.add_error(None, error)
    return False, forms


def lead_context(lead):
    return {
        "lead": lead,
        "pending": lead.follow_ups.pending().select_related("employee").first(),
        "assignment": lead.assignments.filter(ended_at__isnull=True).select_related("assigned_by").first(),
        "timeline": lead_timeline(lead),
    }
