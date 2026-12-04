from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import pluralize
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from accounts.forms import AdminAccountForm, EmployeeForm
from accounts.models import User
from accounts.permissions import admin_required, super_admin_required
from accounts.services import create_account, end_password, set_active, setup_link, update_account
from activities.models import ActivityType, LeadActivity
from config.web import active_filter_chips, apply_sort, paginate, render_results
from leads.models import CLOSED_STATUSES, Lead
from leads.services import unassign_leads
from reports import charts, metrics
from reports.periods import PeriodForm

EMPLOYEE_SORTS = {
    "name": "full_name",
    "joined": "profile__joining_date",
    "status": "is_active",
    "leads": "open_leads",
}


@admin_required
def employees(request):
    people = User.objects.employees().select_related("profile")
    query, status = request.GET.get("q", "").replace("\x00", "").strip(), request.GET.get("status", "")
    if query:
        people = people.filter(
            Q(full_name__icontains=query) | Q(email__icontains=query) | Q(username__icontains=query) | Q(profile__employee_id__icontains=query)
            | Q(profile__phone__icontains=query) | Q(profile__department__icontains=query)
        )
    if status in ("active", "inactive"):
        people = people.filter(is_active=status == "active")
    people = people.annotate(
        open_leads=Count("leads", filter=~Q(leads__status__in=CLOSED_STATUSES)),
    )
    people, sort = apply_sort(request, people, EMPLOYEE_SORTS, default="name")
    chips = active_filter_chips(request, [
        ("q", "Search", query),
        ("status", "Account", {"active": "Active", "inactive": "Inactive"}.get(status, "")),
    ])
    return render_results(request, "panel/employees.html", {
        "page": paginate(request, people), "q": query, "status": status, "sort": sort, "chips": chips,
    })


def _setup_page(request, user, created=False):
    """Show the link with which the owner of the account chooses a password. Only its signature is checked later, it is not stored."""
    return render(request, "panel/setup_link.html", {"account": user, "link": setup_link(user, request), "created": created})


@admin_required
@never_cache
def employee_create(request):
    form = EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        return _setup_page(request, create_account(form, role=User.Role.EMPLOYEE, actor=request.user, request=request), created=True)
    return render(request, "panel/form.html", {
        "form": form, "title": "Add employee", "back": "panel:employees", "submit": "Create account",
        "note": "You then get a link to send to the employee. They use it to choose their own password.",
    })


@admin_required
def employee_edit(request, pk):
    user = get_object_or_404(User.objects.employees(), pk=pk)
    form = EmployeeForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        update_account(form, actor=request.user, request=request)
        messages.success(request, "Employee details saved.")
        return redirect("panel:employee_detail", pk=pk)
    return render(request, "panel/form.html", {"form": form, "title": "Edit employee", "back": "panel:employees", "submit": "Save changes"})


@admin_required
def employee_detail(request, pk):
    user = get_object_or_404(User.objects.employees().select_related("profile"), pk=pk)
    form = PeriodForm(request.GET)
    period = form.get_period()
    held, m = metrics.held_leads(user), metrics.one_employee_metrics(user, period)
    activity, unit = charts.activity_charts(period, m, user), metrics.automatic_unit(period)
    type_counts = dict(
        LeadActivity.objects.filter(performed_by=user).filter(period.q("interaction_at"))
        .order_by().values_list("activity_type").annotate(Count("pk"))
    )
    activity_breakdown = [
        {"label": label, "count": type_counts.get(code, 0)}
        for code, label in ActivityType.choices
    ]
    return render(request, "panel/employee_detail.html", {
        "person": user, "form": form, "period": period, "held": held, "m": m,
        "activity_breakdown": activity_breakdown,
        "follow_up_rate": metrics.follow_up_note(metrics.follow_up_completion(period, user)),
        "charts": [
            charts.card(activity["calls"], unit=unit), charts.card(activity["conversions"], unit=unit),
            charts.card(charts.lead_status_chart(Lead.objects.filter(assigned_to=user), request.user, user)),
            charts.card(charts.follow_up_chart(period, user)),
        ],
        "recent": LeadActivity.objects.filter(performed_by=user).select_related("lead", "performed_by")[:10],
        "leads": Lead.objects.filter(assigned_to=user).open().with_next_follow_up()[:10],
    })


@admin_required
@require_POST
def employee_release(request, pk):
    user = get_object_or_404(User.objects.employees(), pk=pk)
    ids = list(Lead.objects.filter(assigned_to=user).open().values_list("pk", flat=True))
    moved = unassign_leads(ids, actor=request.user, request=request)
    messages.success(request, f"{moved} open lead{pluralize(moved)} returned to the unassigned pool.")
    return redirect("panel:employee_detail", pk=pk)


@super_admin_required
def administrators(request):
    people = User.objects.admins().annotate(last_action=Max("audit_entries__created_at"))
    return render(request, "panel/administrators.html", {"people": people})


@super_admin_required
@never_cache
def administrator_create(request):
    form = AdminAccountForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        return _setup_page(request, create_account(form, role=form.cleaned_data["role"], actor=request.user, request=request), created=True)
    return render(request, "panel/form.html", {"form": form, "title": "Add administrator", "back": "panel:administrators", "submit": "Create account"})


@super_admin_required
def administrator_edit(request, pk):
    user = get_object_or_404(User.objects.admins(), pk=pk)
    form = AdminAccountForm(request.POST or None, instance=user)
    if user == request.user:
        form.fields["role"].disabled = True  # nobody can lock the last Super Admin out by accident
    if request.method == "POST" and form.is_valid():
        update_account(form, actor=request.user, request=request)
        messages.success(request, "Administrator details saved.")
        return redirect("panel:administrators")
    return render(request, "panel/form.html", {"form": form, "title": "Edit administrator", "back": "panel:administrators", "submit": "Save changes"})


def _manageable_account(request, pk):
    """Admins manage employees. Only a Super Admin manages other administrators. Nobody manages themselves here."""
    user = get_object_or_404(User, pk=pk)
    if user == request.user or not (user.is_employee or request.user.is_super_admin):
        raise PermissionDenied
    return user


def _back_to(user):
    return redirect("panel:employee_detail", pk=user.pk) if user.is_employee else redirect("panel:administrators")


@admin_required
@require_POST
def account_status(request, pk):
    user = _manageable_account(request, pk)
    active = request.POST.get("active") == "1"
    set_active(user, active, actor=request.user, request=request)
    messages.success(request, f"{user} is now {'active' if active else 'inactive and signed out'}.")
    return _back_to(user)


@admin_required
@require_POST
@never_cache
def account_reset(request, pk):
    user = _manageable_account(request, pk)
    end_password(user, actor=request.user, request=request)
    return _setup_page(request, user)
