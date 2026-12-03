from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse


class HtmxRedirectMiddleware:
    """Turn redirects on HTMX requests into full page navigations.

    Without this an expired session would load the login page inside a table.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.headers.get("HX-Request") and response.status_code in (301, 302, 303):
            replacement = HttpResponse(headers={"HX-Redirect": response["Location"]})
            replacement.cookies = response.cookies
            return replacement
        return response


class ForcePasswordChangeMiddleware:
    """Hold users with a temporary password on the change-password page."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated and user.must_change_password:
            if request.path not in (reverse("password_change"), reverse("logout")):
                return redirect("password_change")
        return self.get_response(request)
