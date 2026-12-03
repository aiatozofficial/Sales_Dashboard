import ipaddress

from django.conf import settings

from .models import AuditLog


def client_ip(request):
    value = request.META.get("REMOTE_ADDR", "")
    if settings.BEHIND_PROXY and request.META.get("HTTP_X_FORWARDED_FOR"):
        # The last entry is the one added by our own proxy; earlier ones can be forged.
        value = request.META["HTTP_X_FORWARDED_FOR"].split(",")[-1].strip()
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def record(actor, action, obj, description, *, metadata=None, request=None):
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        object_type=obj._meta.model_name if obj is not None else "",
        object_id=str(obj.pk) if obj is not None else "",
        description=description,
        metadata=metadata or {},
        ip_address=client_ip(request) if request is not None else None,
    )
