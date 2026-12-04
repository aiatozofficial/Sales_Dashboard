from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.urls import reverse_lazy

from audit.services import client_ip, record

from .forms import LoginForm, StyledPasswordChangeForm, StyledSetPasswordForm


def home(request):
    return redirect("panel:dashboard" if request.user.is_admin else "workspace:dashboard")


def reminders(request):
    """The reminder bell, refreshed every two minutes by HTMX."""
    return render(request, "partials/bell.html")


class LoginView(auth_views.LoginView):
    """Login with a lockout after repeated failures for the same account from the same address."""

    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def _key(self):
        username = self.request.POST.get("username", "").strip().lower()[:254]
        return f"login-failures:{client_ip(self.request)}:{hash(username)}"

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(), 0) >= settings.LOGIN_MAX_FAILURES:
            form = self.get_form_class()(request)
            return self.render_to_response(self.get_context_data(form=form, locked=True), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        cache.delete(self._key())
        response = super().form_valid(form)
        record(self.request.user, "auth.login", self.request.user, "Signed in", request=self.request)
        return response

    def form_invalid(self, form):
        key = self._key()
        cache.add(key, 0, settings.LOGIN_LOCKOUT_SECONDS)
        cache.incr(key)
        username = self.request.POST.get("username", "")[:100]
        record(None, "auth.login_failed", None, f"Failed sign-in for “{username}”", request=self.request)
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
        messages.success(self.request, "Your password is saved. You can sign in now.")
        return response
