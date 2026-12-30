"""The sidebar menu, breadcrumbs, and shared UI template helpers.

This decides only what is shown. Access is enforced by the role checks on the views.
"""
import re

from django import template
from django.conf import settings
from django.urls import reverse

from leads.models import LeadStatus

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
        ("Employees", "people", "panel:employees", ("panel:employee", "panel:account_")),
        ("Employee productivity", "speedometer2", "panel:productivity", ("panel:productivity_",)),
        ("Advanced Analytics", "graph-up", "panel:analytics", ()),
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
    ("Account", [("Settings", "gear", "workspace:settings", ())]),
]

STAGE_STEPS = [
    ("NEW", "New"),
    ("CONTACTED", "Contacted"),
    ("QUALIFIED", "Qualified"),
    ("CONVERTED", "Converted"),
]
_STATUS_TO_STEP = {
    LeadStatus.NEW: 0,
    LeadStatus.CALL_ATTEMPTED: 1,
    LeadStatus.CONNECTED: 1,
    LeadStatus.INTERESTED: 1,
    LeadStatus.FOLLOW_UP: 1,
    LeadStatus.QUALIFIED: 2,
    LeadStatus.CONVERTED: 3,
    LeadStatus.NOT_INTERESTED: -1,
    LeadStatus.INVALID: -1,
    LeadStatus.LOST: -1,
}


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
                "active": view == target or view.startswith(related),
                "is_follow_ups": target.endswith("follow_ups"),
                "is_distribution": target == "panel:distribution",
            }
            items.append(item)
            if item["active"]:
                section = item
        groups.append({"heading": heading, "items": items})
    return {"groups": groups, "section": section}


@register.filter
def avatar_tone(user_id):
    """Deterministic avatar color class (0..5) for visual distinction across lists."""
    try:
        return f"avatar-{int(user_id) % 6}"
    except (TypeError, ValueError):
        return "avatar-0"


@register.filter
def clock(seconds):
    """A length of time in clock minutes or hours. Unknown is a dash."""
    if seconds is None:
        return "–"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes / 60
    return f"{hours:,.0f} h" if hours >= 100 else f"{round(hours, 1):g} h"


@register.filter
def share(value):
    """A percentage. A share of nothing is a dash."""
    return "–" if value is None else f"{value:g}%"


@register.filter
def response_note(first):
    return f"Clock hours, {first['responded']} of {first['held']} leads" if first["held"] else "No leads assigned"


@register.filter
def follow_up_note(completion):
    return f"{completion['done']} of {completion['done'] + completion['missed']} due"


@register.filter
def conversion_note(m):
    return f"{m['cohort_converted']} of {m['assigned']} assigned"


@register.filter
def whatsapp_url(phone):
    """Build a wa.me link from a lead phone number, adding DEFAULT_COUNTRY_CODE for local numbers."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == settings.NATIONAL_NUMBER_LENGTH + 1:
        digits = f"{settings.DEFAULT_COUNTRY_CODE}{digits[1:]}"
    elif len(digits) == settings.NATIONAL_NUMBER_LENGTH and settings.DEFAULT_COUNTRY_CODE:
        digits = f"{settings.DEFAULT_COUNTRY_CODE}{digits}"
    return f"https://wa.me/{digits}"


@register.simple_tag
def lead_steps(status):
    """Return the 4-stage pipeline progress steps for a lead status."""
    current = _STATUS_TO_STEP.get(status, 0)
    closed_lost = current == -1
    steps = []
    for index, (key, label) in enumerate(STAGE_STEPS):
        if closed_lost:
            state = "done" if index == 0 else "muted"
        elif index < current:
            state = "done"
        elif index == current:
            state = "current"
        else:
            state = "upcoming"
        steps.append({"key": key, "label": label, "state": state})
    return {"steps": steps, "closed_lost": closed_lost}


@register.filter
def audit_changes(metadata):
    """Return [(field, before, after)] when an audit entry stores a changes dict."""
    if not isinstance(metadata, dict):
        return []
    changes = metadata.get("changes")
    if not isinstance(changes, dict):
        return []
    rows = []
    for field, values in changes.items():
        if isinstance(values, (list, tuple)) and len(values) == 2:
            rows.append((field, values[0] or "–", values[1] or "–"))
    return rows
