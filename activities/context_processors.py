from django.db.models import Count, Q
from django.utils import timezone

from leads.models import Lead

from .models import FollowUp


def follow_up_counts(request):
    """Reminder counts for the bell in the top bar and sidebar badges."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or user.must_change_password:
        return {}
    now = timezone.now()
    end_of_day = timezone.localtime().replace(hour=23, minute=59, second=59, microsecond=999999)
    counts = FollowUp.objects.visible_to(user).pending().aggregate(
        overdue=Count("pk", filter=Q(due_at__lt=now)),
        later_today=Count("pk", filter=Q(due_at__gte=now, due_at__lte=end_of_day)),
    )
    waiting_leads = Lead.objects.unassigned().open().count() if user.is_admin else 0
    return {
        "reminders": {**counts, "total": counts["overdue"] + counts["later_today"]},
        "waiting_leads": waiting_leads,
    }
