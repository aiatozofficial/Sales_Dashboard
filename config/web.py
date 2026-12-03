"""Small helpers for views."""
from django.core.paginator import Paginator
from django.shortcuts import render


def paginate(request, items, per_page=25):
    return Paginator(items, per_page).get_page(request.GET.get("page"))


def render_results(request, template, context):
    """Render the page, or only its "results" partial when HTMX is updating the list."""
    if request.headers.get("HX-Target") == "results":
        template += "#results"
    response = render(request, template, context)
    response.headers["Vary"] = "HX-Request, HX-Target, Cookie"
    return response
