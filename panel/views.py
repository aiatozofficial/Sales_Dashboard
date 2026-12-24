from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings as django_settings
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import admin_required, super_admin_required
from activities import feed
from activities.actions import complete_follow_up_post, quick_complete_context
from activities.filters import ActivityFilterForm, bucket_tabs, chosen_bucket
from activities.models import OUTCOMES_BY_TYPE, ActivityType, FollowUp, LeadActivity
from audit.models import AuditLog
from config.web import active_filter_chips, apply_sort, paginate, render_results
from leads.models import CLOSED_STATUSES, STAGES, Lead, LeadStatus
from reports import analytics, charts, metrics, productivity
from reports.periods import PeriodForm, preset_period

OVERVIEW_PERIODS = [("today", "Today"), ("7d", "Last 7 days"), ("30d", "Last 30 days"), ("month", "This month")]
ACTIVITY_SORTS = {
    "time": "interaction_at",
    "customer": "lead__customer_name",
    "employee": "performed_by__full_name",
    "type": "activity_type",
}
FOLLOW_UP_SORTS = {
    "due": "due_at",
    "customer": "lead__customer_name",
    "employee": "employee__full_name",
    "status": "lead__status",
}


@admin_required
def dashboard(request):
    """The situation now, recent results and the way to everything else. Details are on their own pages."""
    period_key = request.GET.get("period", "30d")
    if period_key not in dict(OVERVIEW_PERIODS):
        period_key = "30d"
    month = preset_period(period_key)
    counts = metrics.status_counts(Lead.objects.all())
    statuses = {}
    for (_, status), n in counts.items():
        statuses[status] = statuses.get(status, 0) + n
    rows = [row for row in metrics.employee_metrics(month) if row["interactions"] or row["qualified"] or row["converted"]]
    rows.sort(key=lambda row: (-row["converted"], -row["qualified"], -row["calls"], row["employee"].full_name))
    follow_ups = FollowUp.objects.all()
    team = metrics.team_metrics(month)
    since_until = {k: d.isoformat() for k, d in (("since", month.start), ("until", month.end)) if d}
    return render(request, "panel/dashboard.html", {
        "employees": User.objects.employees().count(),
        "active_employees": User.objects.employees().active().count(),
        "total_leads": sum(statuses.values()),
        "active_leads": Lead.objects.open().count(),
        "converted_leads": statuses.get("CONVERTED", 0),
        "pending": follow_ups.pending().count(),
        "overdue": follow_ups.overdue().count(),
        "today_due": follow_ups.later_today().count(),
        "waiting": Lead.objects.unassigned().open().count(),
        "stages": charts.stages(statuses),
        "rows": rows,
        "team": team,
        "period_key": period_key,
        "period_choices": OVERVIEW_PERIODS,
        "period_label": month.label,
        "links": {
            "calls": f"{reverse('panel:activity')}?{urlencode({'period': period_key, 'activity_type': 'CALL'})}",
            "activity": f"{reverse('panel:activity')}?{urlencode({'period': period_key})}",
            "qualified": f"{reverse('panel:leads')}?{urlencode({'became': 'QUALIFIED', **since_until})}",
        },
        **_feed(12),
        "activity": charts.overview_card(),
        "follow_ups": charts.card({**charts.follow_up_chart(month, over_time=False, views=["ring", "table"]), "hint": month.label}),
        "stages_chart": charts.card({**charts.lead_status_chart(Lead.objects.all(), request.user, views=[("pie", "stages"), ("bars", "main"), "table"]), "title": "Lead stages"}),
        "funnel": {**charts.card({**charts.funnel_chart(month), "hint": f"Leads received: {month.label.lower()}"}), "title_dropdown": True},
        "team_chart": charts.team_card(rows, month),
    })


def _feed(limit):
    return {"updates": feed.team_updates(limit), "today": f"{timezone.localdate():%Y%m%d}"}


@admin_required
def updates(request):
    """Asked every few seconds by open admin pages (static/js/app.js): has the team recorded anything?"""
    return JsonResponse({"position": feed.position(), "unseen": feed.unseen(request)})


@admin_required
def updates_list(request):
    """The list under the Team updates button. Opening it makes everything in it seen."""
    feed.mark_seen(request)  # first: what is recorded in between then still counts as new
    context = _feed(15)
    return render(request, "partials/updates.html", context)


@admin_required
def activity(request):
    form = ActivityFilterForm(request.GET, user=request.user)
    rows = form.apply(LeadActivity.objects.select_related("lead", "performed_by"))
    totals = metrics.activity_totals(rows)
    rows, sort = apply_sort(request, rows, ACTIVITY_SORTS, default="-time")
    form.is_valid()
    data = form.cleaned_data
    chips = active_filter_chips(request, [
        ("period", "Period", form.get_period().label if request.GET.get("period") not in (None, "", "30d") else ""),
        ("employee", "Employee", data.get("employee")),
        ("activity_type", "Type", ActivityType(data["activity_type"]).label if data.get("activity_type") else ""),
        ("outcome", "Outcome", dict(form.fields["outcome"].choices).get(data.get("outcome"), "") if data.get("outcome") else ""),
    ])
    return render_results(request, "panel/activity.html", {
        "form": form, "page": paginate(request, rows), "totals": totals, "sort": sort, "chips": chips,
    })


@admin_required
def follow_ups(request):
    employee = request.GET.get("employee", "")
    items = FollowUp.objects.all()
    selected_employee = None
    if employee.isdecimal():
        items = items.filter(employee=employee)
        selected_employee = User.objects.employees().filter(pk=employee).first()
    show = chosen_bucket(request, items)
    tabs, rows = bucket_tabs(items, show)
    rows, sort = apply_sort(request, rows, FOLLOW_UP_SORTS)
    chips = active_filter_chips(request, [("employee", "Employee", selected_employee)])
    return render_results(request, "panel/follow_ups.html", {
        "tabs": tabs, "show": show, "page": paginate(request, rows), "employee": employee,
        "employees": User.objects.employees(), "by_employee": metrics.employee_metrics(PeriodForm(request.GET).get_period()),
        "sort": sort, "chips": chips, "complete_url": reverse("panel:follow_up_complete"), **quick_complete_context(),
    })


@admin_required
@require_POST
def follow_up_complete(request):
    follow_up = get_object_or_404(FollowUp.objects.pending().select_related("lead"), pk=request.POST.get("follow_up"))
    target = complete_follow_up_post(request, follow_up, reverse("panel:follow_ups"))
    return redirect(target)


@admin_required
def advanced_analytics(request):
    return render(request, "panel/analytics.html", analytics.build(request))


@admin_required
def performance(request):
    """The former address of the analytics."""
    query = request.META.get("QUERY_STRING", "")
    return redirect(reverse("panel:analytics") + (f"?{query}" if query else ""))


@admin_required
def productivity_team(request):
    return render_results(request, "panel/productivity.html", productivity.team(request))


@admin_required
def productivity_person(request, pk):
    person = get_object_or_404(User.objects.employees().select_related("profile"), pk=pk)
    return productivity.respond(request, "panel/productivity_person.html", person)


@super_admin_required
def audit_log(request):
    entries = AuditLog.objects.select_related("actor")
    query = request.GET.get("q", "").replace("\x00", "").strip()
    category = request.GET.get("category", "").strip()
    actor_id = request.GET.get("actor", "").strip()
    period_form = PeriodForm(request.GET, default="all")
    entries = entries.filter(period_form.get_period().q("created_at"))
    if query:
        entries = entries.filter(Q(description__icontains=query) | Q(action__icontains=query) | Q(actor__full_name__icontains=query))
    if category in ("auth", "account", "lead", "leads", "report"):
        if category == "leads":
            entries = entries.filter(Q(action__startswith="lead.") | Q(action__startswith="leads."))
        else:
            entries = entries.filter(action__startswith=f"{category}.")
    selected_actor = None
    if actor_id.isdecimal():
        entries = entries.filter(actor_id=actor_id)
        selected_actor = User.objects.filter(pk=actor_id).first()
    chips = active_filter_chips(request, [
        ("q", "Search", query),
        ("category", "Category", {"auth": "Sign-in & security", "account": "Accounts", "leads": "Leads & imports", "report": "Exports"}.get(category, "")),
        ("actor", "Actor", selected_actor),
        ("period", "Period", period_form.get_period().label if request.GET.get("period") not in (None, "", "all") else ""),
    ])
    return render_results(request, "panel/audit_log.html", {
        "page": paginate(request, entries, 50), "q": query, "category": category, "actor": actor_id,
        "actors": User.objects.all(), "period_form": period_form, "chips": chips,
    })


@admin_required
def settings(request):
    stages = [
        {"name": name, "closed": any(code in CLOSED_STATUSES for code in codes),
         "statuses": [LeadStatus(code).label for code in codes]}
        for _, name, codes in STAGES
    ]
    activity_types = [
        {"name": label, "outcomes": [o.label for o in OUTCOMES_BY_TYPE[ActivityType(code)]]}
        for code, label in ActivityType.choices
    ]
    return render(request, "panel/settings.html", {
        "stages": stages,
        "activity_types": activity_types,
        "config": {
            "country_code": django_settings.DEFAULT_COUNTRY_CODE,
            "number_length": django_settings.NATIONAL_NUMBER_LENGTH,
            "import_mb": django_settings.IMPORT_MAX_BYTES // 1024 // 1024,
            "import_rows": django_settings.IMPORT_MAX_ROWS,
            "pdf_rows": django_settings.PDF_MAX_ROWS,
            "lockout_attempts": django_settings.LOGIN_MAX_FAILURES,
            "lockout_minutes": django_settings.LOGIN_LOCKOUT_SECONDS // 60,
            "time_zone": django_settings.TIME_ZONE,
            "stagnant_days": django_settings.STAGNANT_LEAD_DAYS,
        },
    })
