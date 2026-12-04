"""Request handling shared by the admin and employee lead pages."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import ActivityForm, FollowUpForm, QuickCompleteFollowUpForm
from .models import OUTCOMES_BY_TYPE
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


def quick_complete_context():
    """Shared form and outcome mapping for the quick-complete follow-up modal."""
    return {
        "quick_complete_form": QuickCompleteFollowUpForm(),
        "quick_outcomes_by_type": {str(key): [str(item) for item in items] for key, items in OUTCOMES_BY_TYPE.items()},
    }


def complete_follow_up_post(request, follow_up, fallback):
    """Complete a pending follow-up from a modal post and return a safe redirect target."""
    form = QuickCompleteFollowUpForm(request.POST)
    if form.is_valid():
        try:
            log_activity(
                follow_up.lead_id,
                user=request.user,
                interaction_at=timezone.now(),
                complete_follow_up=True,
                **form.cleaned_data,
            )
            messages.success(request, f"Follow-up completed for {follow_up.lead.customer_name}.")
        except ValidationError as error:
            messages.error(request, error.messages[0])
    else:
        first_error = next(iter(form.errors.values()))[0]
        messages.error(request, first_error)
    next_url = request.POST.get("next", "")
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return next_url
    return fallback


def lead_context(lead):
    return {
        "lead": lead,
        "pending": lead.follow_ups.pending().select_related("employee").first(),
        "assignment": lead.assignments.filter(ended_at__isnull=True).select_related("assigned_by").first(),
        "timeline": lead_timeline(lead),
    }
