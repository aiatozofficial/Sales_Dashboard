from django.shortcuts import render

from accounts.models import User
from accounts.permissions import admin_required, super_admin_required
from activities.filters import ActivityFilterForm, bucket_tabs, chosen_bucket
from activities.models import FollowUp, LeadActivity
from audit.models import AuditLog
from config.web import paginate, render_results
from leads.models import Lead
from reports import charts, metrics
from reports.periods import PeriodForm


@admin_required
def dashboard(request):
    form = PeriodForm(request.GET)
    period = form.get_period()
    unit = metrics.automatic_unit(period)
    rows = metrics.employee_metrics(period)
    shown = [row for row in rows if row["employee"].is_active or row["active_leads"] or row["interactions"]]
    trend = metrics.trend(period, unit)
    follow_ups = metrics.follow_up_completion(period)
    people = charts.employee_charts(shown)
    active = User.objects.employees().active().count()
    total = User.objects.employees().count()
    return render(request, "panel/dashboard.html", {
        "form": form, "period": period, "pipeline": (pipeline := metrics.pipeline(period)),
        "team": metrics.team_metrics(period), "people": {"total": total, "active": active, "inactive": total - active},
        "waiting": Lead.objects.unassigned().open().count(),
        "charts": [
            charts.activity_trend(trend, unit), charts.results_trend(trend, unit),
            charts.status_chart(pipeline["statuses"], "Leads received in this period, by current status"),
            charts.follow_up_chart(follow_ups), people["allocation"], people["calls"], people["conversion"],
        ],
    })


@admin_required
def activity(request):
    form = ActivityFilterForm(request.GET, user=request.user)
    rows = form.apply(LeadActivity.objects.select_related("lead", "performed_by"))
    return render_results(request, "panel/activity.html", {"form": form, "page": paginate(request, rows, 40)})


@admin_required
def follow_ups(request):
    show, employee = chosen_bucket(request), request.GET.get("employee", "")
    items = FollowUp.objects.all()
    if employee.isdecimal():
        items = items.filter(employee=employee)
    tabs, rows = bucket_tabs(items, show)
    return render_results(request, "panel/follow_ups.html", {
        "tabs": tabs, "show": show, "page": paginate(request, rows), "employee": employee,
        "employees": User.objects.employees(), "by_employee": metrics.employee_metrics(PeriodForm(request.GET).get_period()),
    })


@admin_required
def performance(request):
    form = PeriodForm(request.GET)
    period = form.get_period()
    unit = metrics.automatic_unit(period)
    rows = metrics.employee_metrics(period)
    trend = metrics.trend(period, unit)
    people = charts.employee_charts([row for row in rows if row["employee"].is_active or row["interactions"]])
    return render(request, "panel/performance.html", {
        "form": form, "period": period, "rows": rows, "team": metrics.team_metrics(period),
        "charts": [charts.activity_trend(trend, unit), charts.results_trend(trend, unit), people["calls"], people["conversion"]],
    })


@super_admin_required
def audit_log(request):
    entries = AuditLog.objects.select_related("actor")
    query = request.GET.get("q", "").strip()
    if query:
        entries = entries.filter(description__icontains=query) | entries.filter(action__icontains=query) | entries.filter(actor__full_name__icontains=query)
    return render_results(request, "panel/audit_log.html", {"page": paginate(request, entries, 50), "q": query})
