from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import pluralize
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from accounts.forms import AdminAccountForm, EmployeeForm, NewAdminAccountForm, NewEmployeeForm, ResetPasswordForm
from accounts.models import User
from accounts.permissions import admin_required, super_admin_required
from accounts.services import create_account, end_password, password_details, set_active, setup_link, team_url, update_account
from activities.models import LeadActivity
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
        open_leads=Count("leads", filter=Q(leads__removed_at__isnull=True) & ~Q(leads__status__in=CLOSED_STATUSES)),
    )
    people, sort = apply_sort(request, people, EMPLOYEE_SORTS, default="name")
    chips = active_filter_chips(request, [
        ("q", "Search", query),
        ("status", "Account", {"active": "Active", "inactive": "Inactive"}.get(status, "")),
    ])
    return render_results(request, "panel/employees.html", {
        "page": paginate(request, people), "q": query, "status": status, "sort": sort, "chips": chips,
    })


def _sign_in_page(request, user, password="", created=False):
    """Show, once, what its owner needs to sign in: the temporary password, or the link to choose one. Neither is stored."""
    login_url = team_url(request, reverse("login"))
    return render(request, "panel/sign_in_details.html", {
        "account": user, "password": password, "link": "" if password else setup_link(user, request), "created": created,
        "login_url": login_url, "details": password_details(user),
        "expires": timezone.now() + timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT),
        "only_here": urlsplit(login_url).hostname in ("localhost", "127.0.0.1", "::1"),
        "network_urls": [f"http://{address}:{request.get_port()}" for address in settings.ALLOWED_HOSTS if address[:1].isdigit() and not address.startswith("127.")],
    })


@sensitive_post_parameters("password1", "password2")
@admin_required
@never_cache
def employee_create(request):
    form = NewEmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = create_account(form, role=User.Role.EMPLOYEE, actor=request.user, request=request)
        return _sign_in_page(request, user, form.cleaned_data["password"], created=True)
    return render(request, "panel/form.html", {
        "form": form, "title": "Add employee", "back": "panel:employees", "submit": "Create account",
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
    return render(request, "panel/employee_detail.html", {
        "person": user, "password": password_details(user), "form": form, "period": period, "held": held, "m": m,
        "follow_up_rate": metrics.follow_up_note(metrics.follow_up_completion(period, user)),
        "charts": [
            charts.card(activity["calls"], unit=unit), charts.card(activity["conversions"], unit=unit),
            charts.card(charts.lead_status_chart(Lead.objects.filter(assigned_to=user), request.user, user)),
            charts.card(charts.follow_up_chart(period, user)),
            charts.card(charts.contact_chart(period, user)), charts.card(charts.call_outcome_chart(period, user)),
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


@sensitive_post_parameters("password1", "password2")
@super_admin_required
@never_cache
def administrator_create(request):
    form = NewAdminAccountForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = create_account(form, role=form.cleaned_data["role"], actor=request.user, request=request)
        return _sign_in_page(request, user, form.cleaned_data["password"], created=True)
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


def _password_page(request, user, form):
    return render(request, "panel/reset_password.html", {"account": user, "form": form})


@admin_required
def account_password(request, pk):
    """Choose how somebody gets a new password. Nothing changes before account_reset."""
    user = _manageable_account(request, pk)
    return _password_page(request, user, ResetPasswordForm(user=user))


@admin_required
def account_password_status(request, pk):
    """The part of a page that shows whether somebody has chosen their password yet."""
    user = _manageable_account(request, pk)
    return render(request, "partials/password_status.html", {"person": user, "password": password_details(user)})


@sensitive_post_parameters("password1", "password2")
@admin_required
@require_POST
@never_cache
def account_reset(request, pk):
    user = _manageable_account(request, pk)
    form = ResetPasswordForm(request.POST, user=user)
    if not form.is_valid():
        return _password_page(request, user, form)
    end_password(user, temporary=form.cleaned_data["password"], actor=request.user, request=request)
    return _sign_in_page(request, user, form.cleaned_data["password"])
