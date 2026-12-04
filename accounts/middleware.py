from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import patch_cache_control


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


class PrivatePagesMiddleware:
    """Keep customer data out of every browser and proxy cache, so Back shows nothing after signing out."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        signed_in = request.user.is_authenticated
        response = self.get_response(request)
        if signed_in:
            patch_cache_control(response, private=True, no_store=True)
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
