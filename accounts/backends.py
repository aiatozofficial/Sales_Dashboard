from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .models import User


def find_account(name):
    """The one account with this email address, username or employee ID."""
    name = (name or "").replace("\x00", "").strip()
    matches = list(User.objects.filter(Q(email__iexact=name) | Q(username__iexact=name) | Q(profile__employee_id__iexact=name))[:2]) if name else []
    return matches[0] if len(matches) == 1 else None


class AccountNameBackend(ModelBackend):
    """Sign in with the email address, the username or the employee ID."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        username = username or kwargs.get("email")
        if not username or password is None:
            return None
        user = find_account(username)
        if user is None:
            User().set_password(password)  # keep timing the same as a real check
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
