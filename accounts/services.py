"""Creating and changing accounts. Nobody but the owner of an account knows the password it is used with:
administrators hand out a link, or a temporary password that must be replaced at the first sign-in."""
import re
import unicodedata

from django.contrib.auth.tokens import default_token_generator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from audit.services import record

from .models import EmployeeProfile, User


def next_employee_id():
    numbers = [int(value[3:]) for value in EmployeeProfile.objects.values_list("employee_id", flat=True) if re.fullmatch(r"EMP[0-9]+", value, re.IGNORECASE)]
    number = max(numbers, default=0) + 1
    while name_in_use(f"EMP{number:03d}"):  # as the username of somebody else
        number += 1
    return f"EMP{number:03d}"


def name_in_use(value, except_user=None):
    """Whether somebody already signs in with this username or employee ID."""
    return bool(value) and User.objects.filter(Q(username__iexact=value) | Q(profile__employee_id__iexact=value)).exclude(pk=except_user).exists()


def make_username(full_name, email):
    """aarav.sharma, or aarav.sharma2 when that is taken."""
    plain = unicodedata.normalize("NFKD", full_name).encode("ascii", "ignore").decode().lower()
    base = ".".join(re.findall(r"[a-z0-9]+", plain))[:36].strip(".")
    if len(base) < 3:  # for example a name in another script
        base = ("user." + "".join(re.findall(r"[a-z0-9]+", email.split("@")[0].lower())))[:36].strip(".")
    name, number = base, 2
    while name_in_use(name):
        name, number = f"{base}{number}", number + 1
    return name


def setup_link(user, request):
    """A link to choose a password. It works once, for a few days, until the password or the last sign-in changes."""
    path = reverse("password_setup", args=[urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user)])
    return request.build_absolute_uri(path)


def _save_employee(user, details):
    """Save a new employee, filling in an empty employee ID and username."""
    given = user.username
    for attempt in range(5):
        user.username = given or make_username(user.full_name, user.email)
        try:
            with transaction.atomic():
                user.save()
                EmployeeProfile.objects.create(user=user, **{**details, "employee_id": details["employee_id"] or next_employee_id()})
                return
        except IntegrityError:  # somebody else was given the same one a moment ago
            user.pk, user._state.adding = None, True
            if attempt == 4:
                raise


def _give_password(user, temporary=""):
    user.set_password(temporary or None)  # None: a password nobody can sign in with
    user.must_change_password = bool(temporary)


@transaction.atomic
def create_account(form, *, role, actor, request=None):
    """Create an account from a valid form, with a temporary password or, until its owner opens the setup link, with none."""
    user = form.save(commit=False)
    user.role = role
    user.is_superuser = role == User.Role.SUPER_ADMIN
    _give_password(user, form.cleaned_data.get("password"))
    if role == User.Role.EMPLOYEE:
        user.is_active = form.cleaned_data["is_active"]
        _save_employee(user, {name: form.cleaned_data[name] for name in form.PROFILE_FIELDS})
    else:
        user.save()
    details = {"role": user.role, "email": user.email, "active": user.is_active, "password": "temporary" if user.must_change_password else "setup link"}
    if user.is_employee:
        details.update(employee_id=user.staff_id, username=user.username)
    record(actor, "account.created", user, f"Created {user.get_role_display()} account for {user}{f' ({user.staff_id})' if user.staff_id else ''}", metadata=details, request=request)
    return user


@transaction.atomic
def update_account(form, *, actor, request=None):
    """Save an edited account. The audit entry keeps the old and the new values."""
    before = {name: form.get_initial_for_field(form.fields[name], name) for name in form.changed_data}
    user = form.save(commit=False)
    if not user.is_employee:
        user.is_superuser = user.role == User.Role.SUPER_ADMIN
    user.save()
    if user.is_employee:
        for name in form.PROFILE_FIELDS:
            setattr(user.profile, name, form.cleaned_data[name])
        user.profile.save(update_fields=form.PROFILE_FIELDS)
        if form.cleaned_data["is_active"] != user.is_active:
            set_active(user, form.cleaned_data["is_active"], actor=actor, request=request)
    changes = {str(form[name].label): [str(before[name] or ""), str(form.cleaned_data[name] or "")] for name in form.changed_data if name != "is_active"}
    if changes:
        record(actor, "account.updated", user, f"Updated {user}: {', '.join(changes)}", metadata={"changes": changes}, request=request)
    return user


def set_active(user, active, *, actor, request=None):
    """Deactivating ends every session at once. Leads, activities and follow-ups stay as they are."""
    user.is_active = active
    user.save(update_fields=["is_active"])
    verb = "activated" if active else "deactivated"
    record(actor, f"account.{verb}", user, f"{verb.capitalize()} {user}", request=request)


def end_password(user, *, actor, temporary="", request=None):
    """Make the old password, every session and every earlier setup link useless. temporary: the password to use instead."""
    waiting = not user.has_usable_password()
    _give_password(user, temporary)
    user.save(update_fields=["password", "must_change_password"])
    if temporary:
        text = f"Set a temporary password for {user}"
    else:
        text = f"Created a new password setup link for {user}" if waiting else f"Reset the password of {user}"
    record(actor, "account.password_reset", user, text, request=request)
