from django.shortcuts import render
from django.utils import timezone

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
    statuses = metrics.status_breakdown(Lead.objects.all())
    rows = [r for r in metrics.employee_metrics(period) if r["employee"].is_active or r["active_leads"] or r["interactions"]]
    rows.sort(key=lambda r: (-r["converted"], -r["calls"], r["employee"].full_name))
    employees = User.objects.employees()
    return render(request, "panel/dashboard.html", {
        "form": form, "period": period,
        # Right now
        "people": {"total": employees.count(), "active": employees.active().count()},
        "total_leads": sum(s["count"] for s in statuses), "active_leads": Lead.objects.open().count(),
        "statuses": statuses, "largest": max(s["count"] for s in statuses),
        "waiting": Lead.objects.unassigned().open().count(),
        "upcoming": FollowUp.objects.pending().filter(due_at__gte=timezone.now()).select_related("lead", "employee")[:6],
        "recent": LeadActivity.objects.select_related("lead", "performed_by")[:6],
        # In the period (pending and overdue in "team" are always right now)
        "team": metrics.team_metrics(period), "leads_added": metrics.pipeline(period)["received"], "rows": rows[:8],
        "activity_chart": charts.activity_trend(metrics.trend(period, unit), unit),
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
        "pipeline": (pipeline := metrics.pipeline(period)),
        "charts": [
            charts.activity_trend(trend, unit), charts.results_trend(trend, unit),
            charts.status_chart(pipeline["statuses"], "Leads received in this period, by current status"),
            charts.follow_up_chart(metrics.follow_up_completion(period)), people["calls"], people["conversion"], people["allocation"],
        ],
    })


@super_admin_required
def audit_log(request):
    entries = AuditLog.objects.select_related("actor")
    query = request.GET.get("q", "").strip()
    if query:
        entries = entries.filter(description__icontains=query) | entries.filter(action__icontains=query) | entries.filter(actor__full_name__icontains=query)
    return render_results(request, "panel/audit_log.html", {"page": paginate(request, entries, 50), "q": query})


@admin_required
def settings(request):
    return render(request, "panel/settings.html")
