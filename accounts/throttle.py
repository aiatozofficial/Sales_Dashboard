"""Slows down password guessing. Failures are counted from the audit log, so they survive a restart and several processes share them."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from django.utils.crypto import salted_hmac

from audit.models import AuditLog
from audit.services import client_ip, record

from .backends import find_account


def _key(name, account):
    """One key per person, whichever name is typed. Hashed, because people sometimes type their password in the wrong field."""
    return salted_hmac("sign-in", f"account:{account.pk}" if account else f"name:{name.strip().lower()}", algorithm="sha256").hexdigest()[:32]


def is_blocked(request, name):
    recent = AuditLog.objects.filter(ip_address=client_ip(request), created_at__gte=timezone.now() - timedelta(seconds=settings.LOGIN_LOCKOUT_SECONDS))
    failures = recent.filter(action="auth.login_failed")
    if failures.count() >= settings.LOGIN_MAX_FAILURES_PER_ADDRESS:
        return True
    account = find_account(name)
    key = _key(name, account)
    last_success = recent.filter(action="auth.login", metadata__key=key).first()
    if last_success:
        failures = failures.filter(created_at__gt=last_success.created_at)
    if account:  # a new password starts afresh: the failures were made with the old one
        renewed = AuditLog.objects.filter(object_type="user", object_id=str(account.pk), action__in=["account.password_reset", "account.password_set"]).first()
        if renewed:
            failures = failures.filter(created_at__gt=renewed.created_at)
    return failures.filter(metadata__key=key).count() >= settings.LOGIN_MAX_FAILURES


def record_failure(request, name):
    account = find_account(name)
    record(None, "auth.login_failed", account, f"Failed sign-in for {account}" if account else "Failed sign-in with an unknown name", metadata={"key": _key(name, account)}, request=request)


def record_success(request, user):
    record(user, "auth.login", user, "Signed in", metadata={"key": _key("", user)}, request=request)
