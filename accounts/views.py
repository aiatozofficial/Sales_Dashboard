from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from django.urls import reverse_lazy

from audit.services import record
from leads.forms import search_leads
from leads.models import Lead

from . import throttle
from .forms import LoginForm, StyledPasswordChangeForm, StyledSetPasswordForm


def home(request):
    return redirect("panel:dashboard" if request.user.is_admin else "workspace:dashboard")


def reminders(request):
    """The reminder bell, refreshed every two minutes by HTMX."""
    return render(request, "partials/bell.html")


def quick_search(request):
    """Global topbar lead search, strictly scoped to leads visible to the signed-in user."""
    query = request.GET.get("q", "").replace("\x00", "").strip()
    leads = []
    if len(query) >= 2:
        leads = list(
            search_leads(Lead.objects.visible_to(request.user), query)
            .select_related("assigned_to")[:8]
        )
    return render(request, "partials/quick_search_results.html", {"query": query, "leads": leads})


class LoginView(auth_views.LoginView):
    """Signing in, with a pause after repeated failures (accounts/throttle.py)."""

    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        if throttle.is_blocked(request, request.POST.get("username", "")):
            return self.render_to_response(self.get_context_data(form=self.get_form_class()(request), locked=True), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        response = super().form_valid(form)
        throttle.record_success(self.request, self.request.user)
        return response

    def form_invalid(self, form):
        throttle.record_failure(self.request, self.request.POST.get("username", ""))
        return super().form_invalid(form)


class LogoutView(auth_views.LogoutView):
    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            record(request.user, "auth.logout", request.user, "Signed out", request=request)
        return super().post(request, *args, **kwargs)


class PasswordChangeView(auth_views.PasswordChangeView):
    template_name = "accounts/password_change.html"
    form_class = StyledPasswordChangeForm
    success_url = reverse_lazy("home")

    def form_valid(self, form):
        form.user.must_change_password = False
        response = super().form_valid(form)
        record(form.user, "account.password_changed", form.user, "Changed their password", request=self.request)
        messages.success(self.request, "Your password has been changed.")
        return response


class PasswordSetupView(auth_views.PasswordResetConfirmView):
    """Opened with the one-time link of accounts.services.setup_link."""

    template_name = "accounts/password_setup.html"
    form_class = StyledSetPasswordForm
    success_url = reverse_lazy("login")

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        return user if user and user.is_active else None

    def form_valid(self, form):
        form.user.must_change_password = False
        response = super().form_valid(form)
        record(form.user, "account.password_set", form.user, "Set their password with a setup link", request=self.request)
        if self.request.user.is_authenticated:  # somebody else is signed in here, such as the administrator trying out the link
            messages.success(self.request, f"The password of {form.user} is saved. You are still signed in as {self.request.user}.")
        else:
            messages.success(self.request, "Your password is saved. You can sign in now.")
        return response
