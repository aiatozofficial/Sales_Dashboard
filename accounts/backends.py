from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .models import User


class AccountNameBackend(ModelBackend):
    """Sign in with the email address, the username or the employee ID."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        username = (username or kwargs.get("email") or "").strip()
        if not username or password is None:
            return None
        matches = list(
            User.objects.filter(Q(email__iexact=username) | Q(username__iexact=username) | Q(profile__employee_id__iexact=username))[:2]
        )
        if len(matches) != 1:
            User().set_password(password)  # keep timing the same as a real check
            return None
        user = matches[0]
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
