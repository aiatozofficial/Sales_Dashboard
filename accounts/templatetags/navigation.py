"""The sidebar menu, which also provides the first step of the breadcrumbs.

This decides only what is shown. Access is enforced by the role checks on the views.
"""
from django import template
from django.urls import reverse

register = template.Library()

# label, icon, page it opens, other pages that belong to it (by the start of their name), query
ADMIN = [
    ("Overview", "grid-1x2", "panel:dashboard", (), ""),
    ("Employees", "people", "panel:employees", ("panel:employee",), ""),
    ("Lead management", "person-lines-fill", "panel:leads", ("panel:lead_",), ""),
    ("Lead import", "upload", "panel:imports", ("panel:import",), ""),
    ("Lead distribution", "diagram-3", "panel:distribution", ("panel:distribution_",), ""),
    ("Activity monitoring", "telephone", "panel:activity", (), ""),
    ("Follow-ups", "calendar-check", "panel:follow_ups", (), ""),
    ("Performance analytics", "graph-up", "panel:performance", (), ""),
    ("Reports & downloads", "download", "panel:reports", ("panel:report",), ""),
    ("Settings", "gear", "panel:settings", ("panel:administrator", "panel:audit_log"), ""),
]
EMPLOYEE = [
    ("My overview", "grid-1x2", "workspace:dashboard", (), ""),
    ("My leads", "person-lines-fill", "workspace:leads", ("workspace:lead_",), ""),
    ("Today's follow-ups", "calendar-check", "workspace:follow_ups", (), "today"),
    ("Upcoming follow-ups", "calendar-week", "workspace:follow_ups", (), "upcoming"),
    ("Activity history", "clock-history", "workspace:activity", (), ""),
    ("My performance", "graph-up", "workspace:performance", (), ""),
    ("Downloads", "download", "workspace:downloads", (), ""),
]


@register.simple_tag(takes_context=True)
def navigation(context):
    """{"items": menu entries, "section": the entry being viewed, "is_section_page": whether it is that entry's own page}"""
    request = context["request"]
    view = request.resolver_match.view_name if request.resolver_match else ""
    tab = request.GET.get("show")
    items, section = [], None
    for label, icon, target, related, show in ADMIN if request.user.is_admin else EMPLOYEE:
        here = view == target or view.startswith(related)
        # Both follow-up entries open the same page. Overdue work belongs to "today"; its other tabs highlight neither.
        active = here and (not show or show == ("today" if tab == "overdue" else tab))
        item = {
            "label": label, "icon": icon, "active": active, "show": show, "is_follow_ups": target.endswith("follow_ups") and show != "upcoming",
            "url": reverse(target) + (f"?show={show}" if show else ""),
        }
        items.append(item)
        if here:
            section = {**item, "label": "Follow-ups" if show else label, "is_page": view == target}
    return {"items": items, "section": section}
