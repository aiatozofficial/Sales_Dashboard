"""The employee's own workspace. Every query starts from request.user."""
from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from accounts.permissions import employee_required
from activities.actions import handle_lead_post, lead_context
from activities.filters import ActivityFilterForm, bucket_tabs, chosen_bucket
from activities.models import FollowUp, LeadActivity
from audit.services import record
from config.web import paginate, render_results
from leads.forms import LeadFilterForm
from leads.models import Lead
from reports import charts, metrics
from reports.catalog import PERSONAL_DESCRIPTIONS, PERSONAL_REPORTS, REPORTS, Filters
from reports.exporters import FORMATS, TooManyRows, export
from reports.periods import PeriodForm


def _my_leads(request):
    return Lead.objects.visible_to(request.user)


def _my_follow_ups(request):
    return FollowUp.objects.visible_to(request.user).filter(lead__assigned_to=request.user)


@employee_required
def dashboard(request):
    form = PeriodForm(request.GET)
    period = form.get_period()
    mine = _my_follow_ups(request).select_related("lead")
    due = mine.overdue() | mine.due_today()  # a follow-up missed earlier today is in both, but listed once
    return render(request, "workspace/dashboard.html", {
        "form": form, "period": period, "held": metrics.held_leads(request.user), "m": metrics.one_employee_metrics(request.user, period),
        "due": due.order_by("due_at")[:10], "due_count": due.count(), "today_count": mine.later_today().count(),
        "new_leads": _my_leads(request).filter(status="NEW")[:8],
        "recent": LeadActivity.objects.filter(performed_by=request.user).select_related("lead", "performed_by")[:6],
    })


@employee_required
def leads(request):
    form = LeadFilterForm(request.GET, user=request.user)
    items = form.apply(_my_leads(request)).with_next_follow_up()
    return render_results(request, "workspace/leads.html", {
        "form": form, "page": paginate(request, items), "tabs": form.tabs(_my_leads(request)),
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
    show = chosen_bucket(request)
    tabs, rows = bucket_tabs(_my_follow_ups(request), show)
    return render_results(request, "workspace/follow_ups.html", {"tabs": tabs, "show": show, "page": paginate(request, rows)})


@employee_required
def activity(request):
    form = ActivityFilterForm(request.GET, user=request.user)
    rows = form.apply(LeadActivity.objects.filter(performed_by=request.user).select_related("lead", "performed_by"))
    return render_results(request, "workspace/activity.html", {
        "form": form, "page": paginate(request, rows), "totals": metrics.activity_totals(rows),
    })


@employee_required
def performance(request):
    form = PeriodForm(request.GET)
    period = form.get_period()
    unit = metrics.automatic_unit(period)
    trend = metrics.trend(period, unit, request.user)
    completion = metrics.follow_up_completion(period, request.user)
    return render(request, "workspace/performance.html", {
        "form": form, "period": period, "m": metrics.one_employee_metrics(request.user, period),
        "follow_up_rate": metrics.follow_up_note(completion),
        "charts": [
            charts.activity_trend(trend, unit), charts.results_trend(trend, unit),
            charts.follow_up_chart(completion),
            charts.status_chart(metrics.held_leads(request.user)["statuses"], "Your leads right now"),
        ],
    })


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
