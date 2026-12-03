import secrets

from django.db import transaction

from audit.services import record

from .models import EmployeeProfile, User

# No look-alike characters, because these are read out or typed by hand.
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_password():
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(4)) for _ in range(3))


@transaction.atomic
def create_account(form, *, role, actor, request=None):
    """Create an account from a valid form. Returns (user, temporary password)."""
    password = generate_password()
    user = form.save(commit=False)
    user.role = role
    user.is_superuser = role == User.Role.SUPER_ADMIN
    user.must_change_password = True
    user.set_password(password)
    user.save()
    if role == User.Role.EMPLOYEE:
        EmployeeProfile.objects.create(user=user, **{f: form.cleaned_data[f] for f in form.PROFILE_FIELDS})
    record(actor, "account.created", user, f"Created {user.get_role_display()} account for {user}", request=request)
    return user, password


@transaction.atomic
def update_account(form, *, actor, request=None):
    changed = list(form.changed_data)
    user = form.save(commit=False)
    if not user.is_employee:
        user.is_superuser = user.role == User.Role.SUPER_ADMIN
    user.save()
    if user.is_employee:
        for name in form.PROFILE_FIELDS:
            setattr(user.profile, name, form.cleaned_data[name])
        user.profile.save(update_fields=form.PROFILE_FIELDS)
    record(actor, "account.updated", user, f"Updated {user}: {', '.join(changed) or 'no changes'}", request=request)
    return user


def set_active(user, active, *, actor, request=None):
    user.is_active = active
    user.save(update_fields=["is_active"])
    verb = "activated" if active else "deactivated"
    record(actor, f"account.{verb}", user, f"{verb.capitalize()} {user}", request=request)


def reset_password(user, *, actor, request=None):
    """Issue a temporary password. Existing sessions end because the hash changes."""
    password = generate_password()
    user.set_password(password)
    user.must_change_password = True
    user.save(update_fields=["password", "must_change_password"])
    record(actor, "account.password_reset", user, f"Reset the password of {user}", request=request)
    return password
