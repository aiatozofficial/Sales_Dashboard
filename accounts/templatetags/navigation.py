"""The sidebar menu, which also provides the first step of the breadcrumbs.

This decides only what is shown. Access is enforced by the role checks on the views.
"""
from django import template
from django.urls import reverse

register = template.Library()

# Groups of: label, icon, page it opens, other pages that belong to it (by the start of their name)
ADMIN = [
    ("", [("Overview", "grid-1x2", "panel:dashboard", ())]),
    ("Leads", [
        ("Lead management", "person-lines-fill", "panel:leads", ("panel:lead_",)),
        ("Lead import", "upload", "panel:imports", ("panel:import",)),
        ("Lead distribution", "diagram-3", "panel:distribution", ("panel:distribution_",)),
    ]),
    ("Daily work", [
        ("Follow-ups", "calendar-check", "panel:follow_ups", ()),
        ("Activity monitoring", "telephone", "panel:activity", ()),
    ]),
    ("Team and results", [
        ("Employees", "people", "panel:employees", ("panel:employee",)),
        ("Performance analytics", "graph-up", "panel:performance", ()),
        ("Reports & downloads", "download", "panel:reports", ("panel:report",)),
    ]),
    ("System", [("Settings", "gear", "panel:settings", ("panel:administrator", "panel:audit_log"))]),
]
EMPLOYEE = [
    ("", [("My overview", "grid-1x2", "workspace:dashboard", ())]),
    ("My work", [
        ("My leads", "person-lines-fill", "workspace:leads", ("workspace:lead_",)),
        ("My follow-ups", "calendar-check", "workspace:follow_ups", ()),
        ("Activity history", "clock-history", "workspace:activity", ()),
    ]),
    ("My results", [
        ("My performance", "graph-up", "workspace:performance", ()),
        ("Downloads", "download", "workspace:downloads", ()),
    ]),
]


@register.simple_tag(takes_context=True)
def navigation(context):
    """{"groups": the menu, "section": the entry being viewed, with "is_page" when it is that entry's own page}"""
    request = context["request"]
    view = request.resolver_match.view_name if request.resolver_match else ""
    groups, section = [], None
    for heading, entries in ADMIN if request.user.is_admin else EMPLOYEE:
        items = []
        for label, icon, target, related in entries:
            item = {
                "label": label, "icon": icon, "url": reverse(target), "is_page": view == target,
                "active": view == target or view.startswith(related), "is_follow_ups": target.endswith("follow_ups"),
            }
            items.append(item)
            if item["active"]:
                section = item
        groups.append({"heading": heading, "items": items})
    return {"groups": groups, "section": section}
