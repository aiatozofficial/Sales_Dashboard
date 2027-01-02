"""The employee's own workspace. Every query starts from request.user."""
from datetime import timedelta

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.permissions import employee_required
from activities.actions import complete_follow_up_post, handle_lead_post, lead_context, quick_complete_context
from activities.filters import ActivityFilterForm, bucket_tabs, chosen_bucket
from activities.models import ActivityType, FollowUp, LeadActivity
from audit.services import record
from config.web import active_filter_chips, apply_sort, paginate, render_results
from leads.forms import LeadFilterForm
from leads.models import Lead, LeadStatus, Priority
from reports import charts, metrics, productivity
from reports.catalog import PERSONAL_DESCRIPTIONS, PERSONAL_REPORTS, REPORTS, Filters
from reports.exporters import FORMATS, TooManyRows, export
from reports.periods import PeriodForm, preset_period

LEAD_SORTS = {
    "name": "customer_name",
    "status": "status",
    "priority": "priority",
    "created": "created_at",
    "follow_up": "next_follow_up_at",
}
ACTIVITY_SORTS = {
    "time": "interaction_at",
    "customer": "lead__customer_name",
    "type": "activity_type",
}
FOLLOW_UP_SORTS = {
    "due": "due_at",
    "customer": "lead__customer_name",
    "status": "lead__status",
}


def _my_leads(request):
    return Lead.objects.visible_to(request.user)


def _my_follow_ups(request):
    return FollowUp.objects.visible_to(request.user).filter(lead__assigned_to=request.user)


@employee_required
def dashboard(request):
    mine = _my_follow_ups(request).select_related("lead")
    due = mine.overdue() | mine.due_today()  # a follow-up missed earlier today is in both, but listed once
    held, month = metrics.held_leads(request.user), preset_period("30d")
    m = metrics.one_employee_metrics(request.user, month)
    activity = charts.activity_charts(month, m, request.user)
    recent_activities = LeadActivity.objects.filter(performed_by=request.user).select_related("lead")[:5]
    return render(request, "workspace/dashboard.html", {
        "held": held,
        "stages": charts.stages(held["by_status"]),
        "m": m,
        "activity": charts.card([
            {**charts.brief(activity["calls"], month, "combo", "line", "area", "table"), "name": "Calls"},
            {**charts.brief(activity["conversions"], month, "columns", "line", "area", "table"), "name": "Conversions"},
        ], label="Chart", unit="day"),
        "stages_chart": charts.card({**charts.lead_status_chart(_my_leads(request), request.user, request.user, views=[("pie", "stages"), ("bars", "main"), "table"]), "title": "My lead stages"}),
        "due": due.order_by("due_at")[:6], "due_count": due.count(), "today_count": mine.later_today().count(),
        "new_leads": _my_leads(request).filter(status="NEW")[:6],
        "recent_activities": recent_activities,
        "complete_url": reverse("workspace:follow_up_complete"),
        **quick_complete_context(),
    })


@employee_required
def leads(request):
    form = LeadFilterForm(request.GET, user=request.user)
    items = form.apply(_my_leads(request)).with_next_follow_up()
    items, sort = apply_sort(request, items, LEAD_SORTS)
    form.is_valid()
    data = form.cleaned_data
    chips = active_filter_chips(request, [
        ("q", "Search", data.get("q")),
        ("status", "Status", dict(form.fields["status"].choices).get(data.get("status"), "") if data.get("status") else ""),
        ("priority", "Priority", Priority(data["priority"]).label if data.get("priority") else ""),
        ("created_from", "From", data.get("created_from")),
        ("created_to", "To", data.get("created_to")),
    ])
    return render_results(request, "workspace/leads.html", {
        "form": form, "page": paginate(request, items), "tabs": form.tabs(_my_leads(request)),
        "sort": sort, "chips": chips,
    })


@employee_required
def lead_detail(request, pk):
    lead = get_object_or_404(_my_leads(request).select_related("assigned_to", "import_batch", "created_by"), pk=pk)
    saved, forms = handle_lead_post(request, lead)
    if saved:
        return redirect("workspace:lead_detail", pk=pk)
    return render(request, "workspace/lead_detail.html", {**lead_context(lead), **forms})


@employee_required
def follow_ups(request):
    mine = _my_follow_ups(request)
    show = chosen_bucket(request, mine)
    tabs, rows = bucket_tabs(mine, show)
    rows, sort = apply_sort(request, rows, FOLLOW_UP_SORTS)
    return render_results(request, "workspace/follow_ups.html", {
        "tabs": tabs, "show": show, "page": paginate(request, rows), "sort": sort,
        "complete_url": reverse("workspace:follow_up_complete"), **quick_complete_context(),
    })


@employee_required
@require_POST
def follow_up_complete(request):
    follow_up = get_object_or_404(_my_follow_ups(request).pending().select_related("lead"), pk=request.POST.get("follow_up"))
    target = complete_follow_up_post(request, follow_up, reverse("workspace:follow_ups"))
    return redirect(target)


@employee_required
def alarms(request):
    """Asked every 30 seconds by open employee pages (static/js/alarms.js): which follow-ups are due about now?

    Those of the last hour are included for somebody who was away. Older ones are only in the Overdue list.
    """
    now = timezone.now()
    due = _my_follow_ups(request).pending().filter(due_at__gt=now - timedelta(hours=1), due_at__lte=now + timedelta(minutes=2))
    return JsonResponse({"follow_ups": [
        {"id": item.pk, "name": item.lead.customer_name, "seconds": (item.due_at - now).total_seconds(),
         "time": f"{timezone.localtime(item.due_at):%I:%M %p}".lstrip("0"), "url": reverse("workspace:lead_detail", args=[item.lead_id])}
        for item in due.select_related("lead").order_by("due_at")[:20]
    ]})


@employee_required
def activity(request):
    form = ActivityFilterForm(request.GET, user=request.user)
    rows = form.apply(LeadActivity.objects.filter(performed_by=request.user).select_related("lead", "performed_by"))
    totals = metrics.activity_totals(rows)
    rows, sort = apply_sort(request, rows, ACTIVITY_SORTS, default="-time")
    form.is_valid()
    data = form.cleaned_data
    chips = active_filter_chips(request, [
        ("period", "Period", form.get_period().label if request.GET.get("period") not in (None, "", "30d") else ""),
        ("activity_type", "Type", ActivityType(data["activity_type"]).label if data.get("activity_type") else ""),
        ("outcome", "Outcome", dict(form.fields["outcome"].choices).get(data.get("outcome"), "") if data.get("outcome") else ""),
    ])
    return render_results(request, "workspace/activity.html", {
        "form": form, "page": paginate(request, rows), "totals": totals, "sort": sort, "chips": chips,
    })


@employee_required
def performance(request):
    return productivity.respond(request, "workspace/performance.html", request.user, own=True)


@employee_required
def downloads(request):
    return render(request, "workspace/downloads.html", {
        "form": PeriodForm(request.GET, default="all"), "formats": FORMATS,
        "reports": [(key, title, PERSONAL_DESCRIPTIONS[key]) for key, (title, _) in PERSONAL_REPORTS.items()],
    })


@employee_required
def download(request, key):
    if key not in PERSONAL_REPORTS:
        raise Http404
    form = PeriodForm(request.GET, default="all")
    file_format = request.GET.get("format")
    if file_format not in FORMATS or not form.is_valid():
        messages.error(request, "Check the dates and choose a download format.")
        return redirect("workspace:downloads")
    title, source = PERSONAL_REPORTS[key]
    prepared = REPORTS[source].prepare(Filters(period=form.get_period(), scope=request.user))
    prepared.title = title
    prepared.filter_summary = f"{request.user.full_name}. Period: {form.get_period()}"
    try:
        response = export(prepared, file_format)
    except TooManyRows as error:
        messages.error(request, str(error))
        return redirect("workspace:downloads")
    record(request.user, "report.downloaded", None, f"Downloaded “{title}” ({file_format})", request=request)
    return response


@employee_required
def settings(request):
    """Only what employees decide for themselves: their password, the theme and alerts."""
    return render(request, "workspace/settings.html")
