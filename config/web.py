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


def apply_sort(request, queryset, allowed, default=""):
    """Sort queryset by ?sort=key or ?sort=-key when key is in allowed. Returns (queryset, active_sort)."""
    raw = request.GET.get("sort", "").strip()
    desc = raw.startswith("-")
    key = raw[1:] if desc else raw
    if key not in allowed:
        if not default:
            return queryset, ""
        desc = default.startswith("-")
        key = default[1:] if desc else default
        if key not in allowed:
            return queryset, ""
        active = default
    else:
        active = raw
    fields = allowed[key]
    if isinstance(fields, str):
        fields = (fields,)
    order = [f"-{f}" if desc else f for f in fields]
    if "pk" not in fields and "-pk" not in fields:
        order.append("-pk")
    return queryset.order_by(*order), active


def active_filter_chips(request, items):
    """Build removable filter chip dicts from (param_name, label, display_value) tuples."""
    chips = []
    for name, label, display in items:
        if not display:
            continue
        params = request.GET.copy()
        params.pop(name, None)
        params.pop("page", None)
        if name == "period":
            params.pop("start", None)
            params.pop("end", None)
        if name == "became":
            for part in ("since", "until", "credited"):
                params.pop(part, None)
        chips.append({
            "name": name,
            "label": label,
            "value": str(display),
            "query": params.urlencode(),
        })
    return chips
