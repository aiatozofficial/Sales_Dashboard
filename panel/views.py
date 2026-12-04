from django.shortcuts import render

from accounts.models import User
from accounts.permissions import admin_required, super_admin_required
from activities.filters import ActivityFilterForm, bucket_tabs, chosen_bucket
from activities.models import FollowUp, LeadActivity
from audit.models import AuditLog
from config.web import paginate, render_results
from leads.models import Lead
from reports import analytics, charts, metrics
from reports.periods import PeriodForm, preset_period


@admin_required
def dashboard(request):
    """The situation now, recent results and the way to everything else. Details are on their own pages."""
    month = preset_period("30d")
    counts = metrics.status_counts(Lead.objects.all())
    statuses = {}
    for (_, status), n in counts.items():
        statuses[status] = statuses.get(status, 0) + n
    rows = [row for row in metrics.employee_metrics(month) if row["interactions"] or row["qualified"] or row["converted"]]
    rows.sort(key=lambda row: (-row["converted"], -row["qualified"], -row["calls"], row["employee"].full_name))
    follow_ups = FollowUp.objects.all()
    return render(request, "panel/dashboard.html", {
        "employees": User.objects.employees().count(), "total_leads": sum(statuses.values()), "active_leads": Lead.objects.open().count(),
        "converted_leads": statuses.get("CONVERTED", 0), "pending": follow_ups.pending().count(), "overdue": follow_ups.overdue().count(),
        "waiting": Lead.objects.unassigned().open().count(), "stages": charts.stages(statuses), "rows": rows[:4],
        "activity": charts.overview_card(), "follow_ups": charts.card({**charts.follow_up_chart(month, over_time=False, views=["ring"]), "hint": month.label}),
    })


@admin_required
def activity(request):
    form = ActivityFilterForm(request.GET, user=request.user)
    rows = form.apply(LeadActivity.objects.select_related("lead", "performed_by"))
    return render_results(request, "panel/activity.html", {
        "form": form, "page": paginate(request, rows), "totals": metrics.activity_totals(rows),
    })


@admin_required
def follow_ups(request):
    employee = request.GET.get("employee", "")
    items = FollowUp.objects.all()
    if employee.isdecimal():
        items = items.filter(employee=employee)
    show = chosen_bucket(request, items)
    tabs, rows = bucket_tabs(items, show)
    return render_results(request, "panel/follow_ups.html", {
        "tabs": tabs, "show": show, "page": paginate(request, rows), "employee": employee,
        "employees": User.objects.employees(), "by_employee": metrics.employee_metrics(PeriodForm(request.GET).get_period()),
    })


@admin_required
def performance(request):
    return render(request, "panel/performance.html", analytics.build(request))


@super_admin_required
def audit_log(request):
    entries = AuditLog.objects.select_related("actor")
    query = request.GET.get("q", "").replace("\x00", "").strip()
    if query:
        entries = entries.filter(description__icontains=query) | entries.filter(action__icontains=query) | entries.filter(actor__full_name__icontains=query)
    return render_results(request, "panel/audit_log.html", {"page": paginate(request, entries, 50), "q": query})


@admin_required
def settings(request):
    return render(request, "panel/settings.html")
